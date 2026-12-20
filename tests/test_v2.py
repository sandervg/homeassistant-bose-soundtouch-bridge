import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch

from bose_bridge import config, relay as relay_module, stations, web
from bose_bridge.bridge import SpeakerBridge
from bose_bridge.relay import Relay
from bose_bridge.store import PresetStore

# Every option of 1.8.6. People have these in their configuration: they may
# never disappear or change type.
OPTIONS_1_8_6 = {
    "bose_host": "str?", "sync_presets_on_startup": "bool?", "fill_empty_presets": "bool?",
    "mqtt_host": "str?", "mqtt_port": "int?", "mqtt_username": "str?", "mqtt_password": "password?",
    **{f"preset_{n}_{k}": "str?" for n in range(1, 7) for k in ("url", "name", "favicon")},
}


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class TestExistingConfigurations(unittest.TestCase):
    def test_every_1_8_6_option_is_still_accepted(self):
        path = os.path.join(os.path.dirname(web.__file__), "config.yaml")
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("schema:\n")[1].splitlines()
        root = dict(l.strip().split(": ") for l in lines if l.startswith("  ") and l[2] not in " " and ": " in l)
        for key, kind in OPTIONS_1_8_6.items():
            self.assertEqual(root.get(key), kind, key)
        per_speaker = {l.strip(" -") for l in lines if l.startswith("    ")}
        self.assertIn("host: str", per_speaker)
        for key in OPTIONS_1_8_6:
            if key.startswith(("preset_", "sync_", "fill_")):
                self.assertIn(f"{key}: {OPTIONS_1_8_6[key]}", per_speaker)

    def test_1_8_6_options_give_the_same_presets(self):
        options = {"bose_host": "192.0.2.1", "preset_1_url": "http://a/1.mp3", "preset_1_name": "One",
                   "preset_4_url": "http://a/4.mp3", "speakers": []}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "options.json")
            with open(path, "w") as f:
                json.dump(options, f)
            with patch.object(config, "OPTIONS_PATH", path), patch.dict(os.environ, {}, clear=True):
                cfg = config.load_options()
            sb = SpeakerBridge("192.0.2.1", cfg, MagicMock(), PresetStore(os.path.join(d, "ui.json")))
            sb.device_id = "DEV"
            sb.refresh_presets()
        self.assertEqual({n: p["url"] for n, p in sb.presets.items()}, {1: "http://a/1.mp3", 4: "http://a/4.mp3"})
        self.assertEqual(sb.presets[1]["name"], "One")


class TestStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "ui.json")
        self.cfg = {1: {"url": "http://cfg/1", "name": "Cfg", "favicon": ""}}

    def test_page_choice_survives_restart_and_can_be_reset(self):
        PresetStore(self.path).assign("D", 1, "http://ui/1", "Ui", "", "http://cfg/1")
        store = PresetStore(self.path)
        self.assertEqual(store.merge("D", self.cfg)[1]["url"], "http://ui/1")
        self.assertEqual(store.merge("OTHER", self.cfg)[1]["url"], "http://cfg/1")
        store.remove("D", 1)
        self.assertEqual(PresetStore(self.path).merge("D", self.cfg)[1]["url"], "http://cfg/1")

    def test_later_edit_of_the_configuration_wins(self):
        store = PresetStore(self.path)
        store.assign("D", 1, "http://ui/1", "Ui", "", "http://cfg/1")
        merged = store.merge("D", {1: {"url": "http://cfg/new", "name": "", "favicon": ""}})
        self.assertEqual(merged[1]["url"], "http://cfg/new")

    def test_damaged_file_falls_back_to_configuration(self):
        with open(self.path, "w") as f:
            f.write("{broken")
        self.assertEqual(PresetStore(self.path).merge("D", self.cfg)[1]["url"], "http://cfg/1")


class TestRelay(unittest.TestCase):
    def test_relays_registered_station_only(self):
        relay = Relay(port=0)
        self.addCleanup(relay.stop)
        body = io.BytesIO(b"x" * 20000)
        body.headers = {"Content-Type": "audio/aac", "Content-Length": "20000"}
        with patch.object(relay_module, "local_ip_for", return_value="127.0.0.1"), \
             patch.object(relay_module, "open_upstream", return_value=body) as up:
            url = relay.url_for("https://radio/live", "192.0.2.1")
            self.assertTrue(url.startswith("http://127.0.0.1:"))
            with urllib.request.urlopen(url, timeout=5) as r:
                self.assertEqual(r.headers["Content-Type"], "audio/aac")
                self.assertEqual(len(r.read()), 20000)
            up.assert_called_once_with("https://radio/live")
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(url.rsplit("/", 1)[0] + "/https%3A%2F%2Fevil", timeout=5)
            self.assertEqual(e.exception.code, 404)

    def test_live_station_that_drops_is_reconnected(self):
        relay = Relay(port=0)
        self.addCleanup(relay.stop)

        def upstream(data):
            b = io.BytesIO(data)
            b.headers = {"Content-Type": "audio/mpeg"}
            return b
        with patch.object(relay_module, "local_ip_for", return_value="127.0.0.1"), \
             patch.object(relay_module.time, "sleep"), \
             patch.object(relay_module, "open_upstream",
                          side_effect=[upstream(b"aaa"), upstream(b"bbb")] + [OSError("down")] * 9):
            with urllib.request.urlopen(relay.url_for("https://radio/live", "h"), timeout=5) as r:
                self.assertEqual(r.read(), b"aaabbb")

    def test_busy_port_or_switched_off_gives_none(self):
        taken = serve(BaseHTTPRequestHandler)
        self.addCleanup(taken.server_close)
        self.addCleanup(taken.shutdown)
        with patch.object(relay_module, "ThreadingHTTPServer", side_effect=OSError("in use")):
            self.assertIsNone(Relay(port=1).url_for("https://x/y", "h"))
        self.assertIsNone(Relay(enabled=False).url_for("https://x/y", "h"))


class TestPlaying(unittest.TestCase):
    def bridge(self, relay=None):
        sb = SpeakerBridge("192.0.2.9", {}, MagicMock(), relay=relay)
        sb.device_id, sb.av = "DEV", MagicMock()
        sb.presets = {n: {"url": f"http://r/{n}.mp3", "name": f"S{n}", "favicon": "http://r/i.png"} for n in (3, 13, 5)}
        return sb

    def events(self, sb):
        return [json.loads(c.args[1])["event_type"] for c in sb.mqtt_pub.publish.call_args_list
                if c.args[0].endswith("/preset_event")]

    def press(self, sb, *presses):
        slots = []
        with patch("bose_bridge.bridge.threading.Thread") as thread:
            for n, t in presses:
                sb._on_button(n, t)
            slots = [c.kwargs["args"][0] for c in thread.call_args_list if "args" in c.kwargs]
        return slots

    def test_double_press_plays_second_row(self):
        sb = self.bridge()
        self.assertEqual(self.press(sb, (3, 10.0), (3, 10.6)), [3, 13])
        self.assertEqual(self.events(sb), ["preset_3", "preset_3_double"])

    def test_not_a_double_press(self):
        for presses in ([(3, 10.0), (3, 10.05)], [(3, 10.0), (3, 13.0)], [(3, 10.0), (5, 10.5)],
                        [(5, 10.0), (5, 10.6)]):  # 5 has no second station: as before 2.0
            sb = self.bridge()
            self.assertEqual(self.press(sb, *presses), [n for n, _ in presses])

    def test_only_the_newest_press_plays(self):
        sb = self.bridge()
        sb._wanted = 2
        sb._play_if_newest(3, 1)
        sb.av.Play.assert_not_called()
        sb._play_if_newest(5, 2)
        sb.av.Play.assert_called_once()

    def test_refused_stop_does_not_cancel_the_station(self):
        sb = self.bridge()
        sb.av.Stop.side_effect = Exception("701 transition not available")
        self.assertIsNone(sb._play_slot(3))
        sb.av.Play.assert_called_once()

    def test_http_goes_direct_https_through_relay(self):
        relay = MagicMock()
        relay.url_for.return_value = "http://10.0.0.2:8767/relay/abc"
        sb = self.bridge(relay)
        with patch("bose_bridge.bridge.redirects_to_https", return_value=False):
            sb._play_slot(3)
        self.assertEqual(sb.av.SetAVTransportURI.call_args.kwargs["CurrentURI"], "http://r/3.mp3")
        relay.url_for.assert_not_called()
        sb.presets[3]["url"] = "https://r/3.mp3"
        sb._play_slot(3)
        call = sb.av.SetAVTransportURI.call_args.kwargs
        self.assertEqual(call["CurrentURI"], "http://10.0.0.2:8767/relay/abc")
        self.assertIn(">http://10.0.0.2:8767/relay/abc</res>", call["CurrentURIMetaData"])


    def test_http_station_that_redirects(self):
        relay = MagicMock()
        relay.url_for.return_value = "http://10.0.0.2:8767/relay/abc"
        sb = self.bridge(relay)
        with patch("bose_bridge.bridge.redirects_to_https", return_value=True):
            sb._play_slot(3)
        self.assertEqual(sb.av.SetAVTransportURI.call_args.kwargs["CurrentURI"], "http://10.0.0.2:8767/relay/abc")
        relay.url_for.assert_called_once_with("http://r/3.mp3", "192.0.2.9")

    def test_redirect_to_https_is_seen_and_remembered(self):
        hits = []

        class Sometimes(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                hits.append(self.path)
                https = self.path == "/mixed" and len(hits) == 2
                if self.path == "/ok":
                    self.send_response(200)
                else:
                    self.send_response(302)
                    self.send_header("Location", "https://127.0.0.1:1/x" if https else "/ok")
                self.end_headers()
        server = serve(Sometimes)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        self.assertFalse(relay_module.redirects_to_https(base + "/plain", tries=3))
        hits[:] = ["start"]
        self.assertTrue(relay_module.redirects_to_https(base + "/mixed", tries=4))
        hits.clear()
        self.assertTrue(relay_module.redirects_to_https(base + "/mixed"))
        self.assertEqual(hits, [])
        self.assertFalse(relay_module.redirects_to_https("http://127.0.0.1:1/gone"))


class Stream(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        kinds = {"/a.mp3": ("audio/mpeg", b"mp3"), "/page": ("text/html", b"<html>"),
                 "/list.m3u": ("audio/x-mpegurl", f"#EXTM3U\nhttp://{self.headers['Host']}/a.mp3\n".encode()),
                 "/hls.m3u8": ("application/vnd.apple.mpegurl", b"#EXTM3U\n#EXT-X-VERSION:3\nx.ts")}
        if self.path not in kinds:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kinds[self.path][0])
        self.end_headers()
        self.wfile.write(kinds[self.path][1])


class TestStations(unittest.TestCase):
    def test_resolve(self):
        server = serve(Stream)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(stations.resolve(base + "/a.mp3"), base + "/a.mp3")
        self.assertEqual(stations.resolve(base + "/list.m3u"), base + "/a.mp3")
        # 2.1.0: HLS plays through the relay (ffmpeg), kept as given
        self.assertEqual(stations.resolve(base + "/hls.m3u8"), base + "/hls.m3u8")
        for bad in ("/page", "/gone"):
            with self.assertRaises(stations.StreamError):
                stations.resolve(base + bad)
        for bad in ("", "file:///etc/passwd", "radio"):
            with self.assertRaises(stations.StreamError):
                stations.resolve(bad)

    def test_search_keeps_only_what_the_speaker_plays(self):
        found = [{"name": "ok", "url_resolved": "https://a/1", "codec": "MP3", "hls": 0},
                 {"name": "hls", "url_resolved": "https://a/2", "codec": "AAC", "hls": 1},
                 {"name": "ogg", "url_resolved": "https://a/3", "codec": "OGG", "hls": 0},
                 {"name": "double", "url_resolved": "https://a/1", "codec": "MP3", "hls": 0}]
        with patch("bose_bridge.stations.urllib.request.urlopen", return_value=io.BytesIO(json.dumps(found).encode())):
            self.assertEqual([s["name"] for s in stations.search("x", "be")], ["ok"])


class TestWeb(unittest.TestCase):
    def start(self, clients):
        self.sb = MagicMock(device_id="DEV", host="h", friendly="Kitchen", model="SoundTouch 10", presets={})
        server = web.make_server(web.Api({"h": self.sb}), 0, clients)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def call(self, port, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request(method, path, json.dumps(body) if body is not None else None, headers or {})
        r = c.getresponse()
        return r.status, r.read()

    def test_only_home_assistant_may_connect(self):
        port = self.start({"172.30.32.2"})
        self.assertEqual(self.call(port, "GET", "/")[0], 403)
        self.assertEqual(self.call(port, "POST", "/api/play", {"speaker": "DEV", "slot": 1}, {"X-Bose-Bridge": "1"})[0], 403)

    def test_page_and_actions(self):
        port = self.start(None)
        self.assertEqual(self.call(port, "GET", "/")[0], 200)
        ok = {"X-Bose-Bridge": "1"}
        self.assertEqual(self.call(port, "POST", "/api/volume", {"speaker": "DEV", "value": 5})[0], 404)  # no header
        with patch("bose_bridge.web.speaker_api.set_volume") as vol:
            self.assertEqual(self.call(port, "POST", "/api/volume", {"speaker": "DEV", "value": 5}, ok)[0], 200)
            vol.assert_called_once_with("h", 5)
        with patch("bose_bridge.web.stations.resolve", return_value="https://r/x"):
            self.sb.assign.return_value = True
            self.assertEqual(self.call(port, "POST", "/api/assign",
                                       {"speaker": "DEV", "slot": 12, "url": "http://r/x", "name": "X"}, ok)[0], 200)
            self.sb.assign.assert_called_once_with(12, "https://r/x", "X", "")
        for bad in ({"speaker": "DEV", "slot": 7}, {"speaker": "NOPE", "slot": 1}):
            self.assertEqual(self.call(port, "POST", "/api/play", bad, ok)[0], 400)

    def test_page_stays_off_standalone_without_port(self):
        with patch.dict(os.environ, {"WEB_PORT": ""}), patch.object(web, "SUPERVISOR_TOKEN", None):
            self.assertIsNone(web.start({}))


if __name__ == "__main__":
    unittest.main()
