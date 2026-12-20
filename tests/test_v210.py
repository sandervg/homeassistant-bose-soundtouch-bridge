"""2.1.0: HLS radio (TuneIn / Apple Music radio, .m3u8) through the relay + ffmpeg."""
import io
import json
import os
import tempfile
import unittest
import urllib.request
from unittest.mock import MagicMock, patch

from bose_bridge import config, hls, relay as relay_mod, stations, web
from bose_bridge.bridge import SpeakerBridge
from bose_bridge.relay import Relay

TUNE = "https://opml.radiotime.com/Tune.ashx?id=s345733&formats=hls"
MASTER_URL = "https://itsliveradio.apple.com/3p-tune-in/tune_in/1740614260-ts/index-ts.m3u8?accessKey=K1"
MASTER = """#EXTM3U
#EXT-X-VERSION:6
#EXT-X-STREAM-INF:CODECS="mp4a.40.5",BANDWIDTH=64000
https://itsliveradio.apple.com/x/usw/64.m3u8?accessKey=a
#EXT-X-STREAM-INF:CODECS="mp4a.40.2",BANDWIDTH=256000
https://itsliveradio.apple.com/x/usw/256.m3u8?accessKey=b
#EXT-X-STREAM-INF:CODECS="mp4a.40.5",BANDWIDTH=64000
https://itsliveradiobackup.apple.com/x/use/64.m3u8?accessKey=c
#EXT-X-STREAM-INF:CODECS="mp4a.40.2",BANDWIDTH=256000
https://itsliveradiobackup.apple.com/x/use/256.m3u8?accessKey=d
"""
TUNEIN_JSON = json.dumps({"head": {"status": "200"}, "body": [
    {"element": "audio", "url": MASTER_URL, "media_type": "hls", "bitrate": 64}]})


class FakeProc:
    def __init__(self, data: bytes):
        self.stdout = io.BytesIO(data)
        self.killed = False

    def poll(self):
        return None if not self.killed else -9

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


class TestDetect(unittest.TestCase):
    def test_tunein_and_m3u8_are_hls(self):
        self.assertTrue(hls.is_tunein(TUNE))
        self.assertTrue(hls.is_tunein("http://opml.radiotime.com/Tune.ashx?id=s1&amp;formats=hls"))
        self.assertTrue(hls.is_hls(MASTER_URL))
        self.assertTrue(hls.is_hls("http://h/live/index.M3U8"))

    def test_normal_stations_are_not_hls(self):
        for url in ("http://icecast.vrtcdn.be/stubru-high.mp3", "https://a/b.aac", "http://a/list.m3u",
                    "https://opml.radiotime.com/Browse.ashx?id=x", ""):
            self.assertFalse(hls.is_hls(url), url)

    def test_by_content(self):
        self.assertTrue(hls.is_hls_playlist("application/vnd.apple.mpegurl", b"#EXTM3U\n#EXT-X-VERSION:3\n"))
        self.assertFalse(hls.is_hls_playlist("audio/x-mpegurl", b"#EXTM3U\nhttp://a/1.mp3\n"))
        self.assertFalse(hls.is_hls_playlist("audio/mpeg", b"#EXT-X-"))


class TestResolve(unittest.TestCase):
    def test_highest_bandwidth_main_host_wins(self):
        self.assertEqual(hls.pick_variant(MASTER, MASTER_URL), "https://itsliveradio.apple.com/x/usw/256.m3u8?accessKey=b")

    def test_relative_variant_and_media_playlist(self):
        self.assertEqual(hls.pick_variant("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nlo/a.m3u8\n", "http://h/s/m.m3u8"),
                         "http://h/s/lo/a.m3u8")
        self.assertIsNone(hls.pick_variant("#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\na.ts\n", "http://h/"))

    def test_tunein_asks_json_and_hls(self):
        calls = []

        def get(url, timeout=8):
            calls.append(url)
            return url, "application/json", TUNEIN_JSON
        with patch.object(hls, "_get", side_effect=get):
            self.assertEqual(hls.resolve_tunein("https://opml.radiotime.com/Tune.ashx?id=s345733&amp;formats=hls"),
                             MASTER_URL)
            hls.resolve_tunein("https://opml.radiotime.com/Tune.ashx?id=s345733")
        for url in calls:
            self.assertIn("formats=hls", url)
            self.assertIn("render=json", url)
            self.assertIn("id=s345733", url)

    def test_tunein_without_stream(self):
        with patch.object(hls, "_get", return_value=("u", "application/json", '{"body": []}')):
            with self.assertRaises(hls.HlsError):
                hls.resolve_tunein(TUNE)

    def test_full_chain_tunein_master_variant(self):
        def get(url, timeout=8):
            if "radiotime" in url:
                return url, "application/json", TUNEIN_JSON
            self.assertEqual(url, MASTER_URL)
            return url, "application/vnd.apple.mpegurl", MASTER
        with patch.object(hls, "_get", side_effect=get):
            self.assertEqual(hls.resolve(TUNE), "https://itsliveradio.apple.com/x/usw/256.m3u8?accessKey=b")

    def test_plain_stream_from_tunein_passes(self):
        def get(url, timeout=8):
            return url, "", json.dumps({"body": [{"url": "http://s/1.mp3", "media_type": "mp3"}]})
        upstream = MagicMock()
        upstream.__enter__.return_value.headers = {"Content-Type": "audio/mpeg"}
        with patch.object(hls, "_get", side_effect=get), patch.object(hls, "open_upstream", return_value=upstream):
            self.assertEqual(hls.resolve_source(TUNE), ("http://s/1.mp3", False))

    def test_tunein_without_hls_asks_other_formats(self):
        calls = []

        def get(url, timeout=8):
            calls.append(url)
            if "formats=hls%2Caac%2Cmp3" in url:
                return url, "", json.dumps({"body": [{"url": "https://stream.radioapple.eu:8000/", "media_type": "mp3"}]})
            return url, "", json.dumps({"body": [{"url": "http://cdn-cms.tunein.com/service/Audio/notcompatible.enUS.mp3"}]})
        with patch.object(hls, "_get", side_effect=get):
            self.assertEqual(hls.resolve_tunein("https://opml.radiotime.com/Tune.ashx?id=s196434&formats=hls"),
                             "https://stream.radioapple.eu:8000/")
        self.assertEqual(len(calls), 2)

    def test_ffmpeg_commands(self):
        aac = hls.ffmpeg_cmd("http://v/256.m3u8", "aac")
        self.assertEqual(aac[aac.index("-i") + 1], "http://v/256.m3u8")
        self.assertEqual(aac[-5:], ["-c:a", "copy", "-f", "adts", "pipe:1"])
        mp3 = hls.ffmpeg_cmd("http://v/256.m3u8", "mp3")
        self.assertIn("libmp3lame", mp3)
        self.assertIn("320k", mp3)
        self.assertEqual(hls.mime_for("aac"), "audio/aac")
        self.assertEqual(hls.mime_for("mp3"), "audio/mpeg")
        self.assertEqual(hls.mime_for("other"), "audio/aac")

    def test_tunein_meta_uses_http_logo(self):
        body = json.dumps({"body": [{"name": "Apple Music Chill",
                                     "logo": "https://cdn-profiles.tunein.com/s345733/images/logoq.png"}]})
        with patch.object(hls, "_get", return_value=("u", "application/json", body)):
            self.assertEqual(hls.tunein_meta(TUNE), {"name": "Apple Music Chill",
                                                     "favicon": "http://cdn-profiles.tunein.com/s345733/images/logoq.png"})
        with patch.object(hls, "_get", side_effect=OSError("down")):
            self.assertEqual(hls.tunein_meta(TUNE), {})


class TestRelay(unittest.TestCase):
    def relay(self, mode="aac"):
        r = Relay(0, hls_mode=mode)
        self.addCleanup(r.stop)
        return r

    def test_hls_station_streams_ffmpeg_output_and_resolves_again_on_restart(self):
        r = self.relay()
        url = r.url_for(TUNE, "127.0.0.1", hls=True)
        resolved = []
        procs = [FakeProc(b"A" * 20000), FakeProc(b"B" * 10)]

        def resolve(u):
            resolved.append(u)
            return f"http://v/256.m3u8?accessKey={len(resolved)}"
        with patch.object(hls, "ffmpeg_available", return_value=True), \
                patch.object(hls, "resolve_source", side_effect=lambda u: (resolve(u), True)), \
                patch.object(hls, "start_ffmpeg", side_effect=lambda src, mode: procs.pop(0) if procs else FakeProc(b"")) as start, \
                patch.object(relay_mod.time, "sleep"):
            with urllib.request.urlopen(url, timeout=5) as resp:
                self.assertEqual(resp.headers["Content-Type"], "audio/aac")
                body = resp.read()
        self.assertEqual(body, b"A" * 20000 + b"B" * 10)
        self.assertGreaterEqual(len(resolved), 3)  # first play + every restart: fresh accessKey
        self.assertEqual(start.call_args_list[0].args, ("http://v/256.m3u8?accessKey=1", "aac"))
        self.assertEqual(start.call_args_list[1].args[0], "http://v/256.m3u8?accessKey=2")

    def test_mp3_mode_header(self):
        r = self.relay("mp3")
        url = r.url_for(TUNE, "127.0.0.1", hls=True)
        with patch.object(hls, "ffmpeg_available", return_value=True), \
                patch.object(hls, "resolve_source", return_value=("http://v/a.m3u8", True)), \
                patch.object(hls, "start_ffmpeg", return_value=FakeProc(b"")), \
                patch.object(relay_mod.time, "sleep"):
            with urllib.request.urlopen(url, timeout=5) as resp:
                self.assertEqual(resp.headers["Content-Type"], "audio/mpeg")
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.headers["Content-Type"], "audio/mpeg")

    def test_unresolvable_station_is_502(self):
        r = self.relay()
        url = r.url_for(TUNE, "127.0.0.1", hls=True)
        with patch.object(hls, "ffmpeg_available", return_value=True), \
                patch.object(hls, "resolve_source", side_effect=hls.HlsError("gone")):
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(url, timeout=5)
        self.assertEqual(e.exception.code, 502)

    def test_https_address_that_turns_out_hls_is_switched_to_ffmpeg(self):
        r = self.relay()
        url = r.url_for("https://h/live", "127.0.0.1")
        upstream = MagicMock()
        upstream.headers = {"Content-Type": "application/vnd.apple.mpegurl"}
        upstream.read.return_value = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-STREAM-INF:BANDWIDTH=1\na.m3u8\n"
        with patch.object(relay_mod, "open_upstream", return_value=upstream), \
                patch.object(hls, "ffmpeg_available", return_value=True), \
                patch.object(hls, "resolve_source", return_value=("https://h/a.m3u8", True)), \
                patch.object(hls, "start_ffmpeg", side_effect=[FakeProc(b"adts"), FakeProc(b"")] + [FakeProc(b"")] * 10), \
                patch.object(relay_mod.time, "sleep"):
            with urllib.request.urlopen(url, timeout=5) as resp:
                self.assertEqual(resp.read(), b"adts")
        self.assertTrue(r.is_hls(Relay.token("https://h/live")))

    def test_plain_https_station_unchanged(self):
        r = self.relay()
        url = r.url_for("https://h/a.mp3", "127.0.0.1")
        self.assertFalse(r.is_hls(Relay.token("https://h/a.mp3")))
        upstream = MagicMock()
        upstream.headers = {"Content-Type": "audio/mpeg", "Content-Length": "3"}
        upstream.read1.side_effect = [b"mp3", b""]
        with patch.object(relay_mod, "open_upstream", return_value=upstream), \
                patch.object(hls, "start_ffmpeg") as start:
            with urllib.request.urlopen(url, timeout=5) as resp:
                self.assertEqual(resp.read(), b"mp3")
                self.assertEqual(resp.headers["Content-Type"], "audio/mpeg")
        start.assert_not_called()


class TestBridge(unittest.TestCase):
    def bridge(self, relay):
        sb = SpeakerBridge("192.0.2.9", {}, MagicMock(), relay=relay)
        sb.device_id, sb.av = "DEV", MagicMock()
        return sb

    def test_tunein_preset_goes_through_relay_as_aac(self):
        relay = MagicMock(enabled=True, hls_mode="aac")
        relay.url_for.return_value = "http://10.0.0.2:8767/relay/abc"
        sb = self.bridge(relay)
        with patch.object(hls, "ffmpeg_available", return_value=True), \
                patch.object(hls, "tunein_meta", return_value={"name": "Apple Music Chill",
                                                               "favicon": "http://cdn/logo.png"}), \
                patch("bose_bridge.bridge.lookup_station", return_value={}), \
                patch("bose_bridge.bridge.redirects_to_https") as redir:
            self.assertIsNone(sb.play_url(TUNE, {}))
        relay.url_for.assert_called_once_with(TUNE, "192.0.2.9", hls=True)
        redir.assert_not_called()
        kw = sb.av.SetAVTransportURI.call_args.kwargs
        self.assertEqual(kw["CurrentURI"], "http://10.0.0.2:8767/relay/abc")
        self.assertIn('protocolInfo="http-get:*:audio/aac:*"', kw["CurrentURIMetaData"])
        self.assertIn("<dc:title>Apple Music Chill</dc:title>", kw["CurrentURIMetaData"])
        self.assertIn("http://cdn/logo.png", kw["CurrentURIMetaData"])

    def test_own_name_wins_over_tunein(self):
        relay = MagicMock(enabled=True, hls_mode="mp3")
        relay.url_for.return_value = "http://10.0.0.2:8767/relay/abc"
        sb = self.bridge(relay)
        with patch.object(hls, "ffmpeg_available", return_value=True), \
                patch.object(hls, "tunein_meta") as meta:
            sb.play_url(TUNE, {"name": "Chill", "favicon": "http://r/i.png"})
        meta.assert_not_called()
        didl = sb.av.SetAVTransportURI.call_args.kwargs["CurrentURIMetaData"]
        self.assertIn("<dc:title>Chill</dc:title>", didl)
        self.assertIn("audio/mpeg", didl)

    def test_hls_without_relay_is_a_clear_error(self):
        sb = self.bridge(MagicMock(enabled=False))
        err = sb.play_url(TUNE, {"name": "x", "favicon": "y"})
        self.assertIn("relay_https", err)
        sb.av.SetAVTransportURI.assert_not_called()

    def test_hls_without_ffmpeg_is_a_clear_error(self):
        sb = self.bridge(MagicMock(enabled=True))
        with patch.object(hls, "ffmpeg_available", return_value=False):
            err = sb.play_url(TUNE, {"name": "x", "favicon": "y"})
        self.assertIn("ffmpeg", err)

    def test_plain_http_station_unchanged(self):
        relay = MagicMock(enabled=True)
        sb = self.bridge(relay)
        with patch("bose_bridge.bridge.redirects_to_https", return_value=False):
            sb.play_url("http://r/1.mp3", {"name": "One", "favicon": "http://r/i.png"})
        relay.url_for.assert_not_called()
        self.assertEqual(sb.av.SetAVTransportURI.call_args.kwargs["CurrentURI"], "http://r/1.mp3")


class TestRelayPlainFromTunein(unittest.TestCase):
    def test_tunein_mp3_station_is_relayed_unchanged(self):
        r = Relay(0)
        self.addCleanup(r.stop)
        url = r.url_for("https://opml.radiotime.com/Tune.ashx?id=s196434&formats=hls", "127.0.0.1", hls=True)
        upstream = MagicMock()
        upstream.headers = {"Content-Type": "audio/mpeg"}
        upstream.read1.side_effect = [b"mp3"] + [b""] * 20
        with patch.object(hls, "ffmpeg_available", return_value=True), \
                patch.object(hls, "resolve_source", return_value=("https://s/1.mp3", False)), \
                patch.object(relay_mod, "open_upstream", return_value=upstream), \
                patch.object(hls, "start_ffmpeg") as start, patch.object(relay_mod.time, "sleep"):
            with urllib.request.urlopen(url, timeout=5) as resp:
                self.assertEqual(resp.headers["Content-Type"], "audio/mpeg")
                self.assertTrue(resp.read().startswith(b"mp3"))
        start.assert_not_called()


SEARCH = {"body": [
    {"element": "outline", "type": "link", "text": "A show", "guide_id": "p1743083", "item": "show",
     "image": "http://cdn/p.png"},
    {"element": "outline", "type": "audio", "text": "Apple Music Chill", "guide_id": "s345733", "item": "station",
     "image": "http://cdn-profiles.tunein.com/s345733/images/logoq.png", "bitrate": "64", "formats": "hls"},
    {"element": "outline", "type": "audio", "text": "Odd", "guide_id": "t1", "item": "station"}]}


class TestTuneInSearch(unittest.TestCase):
    def test_only_stations_with_hls_tune_url(self):
        with patch("bose_bridge.stations.urllib.request.urlopen",
                   return_value=io.BytesIO(json.dumps(SEARCH).encode())) as op:
            found = stations.search_tunein("apple chill")
        self.assertEqual(op.call_args.kwargs["timeout"], 2)
        self.assertEqual(found, [{"name": "Apple Music Chill", "source": "tunein", "url": TUNE,
                                  "favicon": "http://cdn-profiles.tunein.com/s345733/images/logoq.png",
                                  "country": "", "codec": "HLS", "bitrate": 64}])

    def test_tunein_failure_is_silent(self):
        with patch("bose_bridge.stations.urllib.request.urlopen", side_effect=TimeoutError()):
            self.assertEqual(stations.search_tunein("x"), [])
        self.assertEqual(stations.search_tunein(""), [])

    def test_api_merges_after_radio_browser(self):
        rb = [{"name": "RB", "url": "http://a/1.mp3"}]
        ti = [{"name": "TI", "url": TUNE, "source": "tunein"}]
        api = web.Api({})
        with patch.object(stations, "search", return_value=rb), patch.object(stations, "search_tunein", return_value=ti):
            self.assertEqual(api.search({"q": "x"})["stations"], rb + ti)
        with patch.object(stations, "search", side_effect=ConnectionError("rb down")), \
                patch.object(stations, "search_tunein", return_value=ti):
            self.assertEqual(api.search({"q": "x"})["stations"], ti)
        with patch.object(stations, "search", return_value=rb), patch.object(stations, "search_tunein") as t:
            self.assertEqual(api.search({"q": ""})["stations"], rb)
        t.assert_not_called()
        with patch.object(stations, "search", side_effect=ConnectionError("rb down")), \
                patch.object(stations, "search_tunein", return_value=[]):
            with self.assertRaises(web.UserError):
                api.search({"q": "x"})


class TestCustomUrl(unittest.TestCase):
    def api(self):
        sb = MagicMock(device_id="DEV", host="h", friendly="Kitchen")
        sb.assign.return_value = True
        return web.Api({"h": sb}), sb

    def test_custom_url_with_name_and_logo_uses_store_path(self):
        api, sb = self.api()
        with patch.object(stations, "resolve", side_effect=lambda u: u):
            api.assign({"speaker": "DEV", "slot": 13, "url": "https://h/live.m3u8", "name": "Live", "favicon": "http://h/l.png"})
        sb.assign.assert_called_once_with(13, "https://h/live.m3u8", "Live", "http://h/l.png")

    def test_tunein_link_without_name_gets_tunein_name(self):
        api, sb = self.api()
        with patch.object(stations, "resolve", side_effect=lambda u: u), \
                patch.object(hls, "tunein_meta", return_value={"name": "Apple Music Chill", "favicon": "http://c/l.png"}):
            api.assign({"speaker": "DEV", "slot": 2, "url": TUNE})
        sb.assign.assert_called_once_with(2, TUNE, "Apple Music Chill", "http://c/l.png")

    def test_validation(self):
        api, sb = self.api()
        for url in ("ftp://x/a.mp3", "radio", ""):
            with self.assertRaises(web.UserError):
                api.assign({"speaker": "DEV", "slot": 1, "url": url})
        with patch.object(stations, "resolve", side_effect=lambda u: u):
            with self.assertRaises(web.UserError):
                api.assign({"speaker": "DEV", "slot": 1, "url": "http://a/1.mp3", "favicon": "javascript:x"})
        sb.assign.assert_not_called()

    def test_page_has_custom_name_and_logo(self):
        with open(os.path.join(os.path.dirname(web.__file__), "page", "index.html"), encoding="utf-8") as f:
            page = f.read()
        for needle in ('id="cname"', 'id="clogo"', 'pattern="https?://.+"', '"TuneIn"'):
            self.assertIn(needle, page)


class TestConfigAndPage(unittest.TestCase):
    def test_hls_mode_option(self):
        path = os.path.join(os.path.dirname(web.__file__), "config.yaml")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("\n  hls_mode: list(aac|mp3)?\n", text)
        self.assertIn('version: "2.1.0"', text)
        with tempfile.TemporaryDirectory() as d, patch.object(config, "OPTIONS_PATH", os.path.join(d, "none.json")):
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(config.load_options()["hls_mode"], "aac")
            with patch.dict(os.environ, {"HLS_MODE": "MP3"}, clear=True):
                self.assertEqual(config.load_options()["hls_mode"], "mp3")
        self.assertEqual(Relay(0, hls_mode="flac").hls_mode, "aac")

    def test_page_accepts_tunein_link_as_given(self):
        with patch.object(hls, "resolve", return_value="http://v/256.m3u8") as res:
            self.assertEqual(stations.resolve("https://opml.radiotime.com/Tune.ashx?id=s345733&amp;formats=hls"),
                             TUNE)
        res.assert_called_once()
        with patch.object(hls, "resolve", side_effect=hls.HlsError("TuneIn does not answer")):
            with self.assertRaises(stations.StreamError):
                stations.resolve(TUNE)


if __name__ == "__main__":
    unittest.main()
