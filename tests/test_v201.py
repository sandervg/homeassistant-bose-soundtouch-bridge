import json
import os
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import MagicMock, patch

from bose_bridge import config, web
from bose_bridge.bridge import SpeakerBridge
from bose_bridge.helpers import build_didl
from bose_bridge.mqtt import publish_discovery
from bose_bridge.relay import Relay
from bose_bridge.store import PresetStore


def load(options: dict, env: dict | None = None) -> dict:
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "options.json")
        with open(path, "w") as f:
            json.dump(options, f)
        with patch.object(config, "OPTIONS_PATH", path), patch.dict(os.environ, env or {}, clear=True):
            return config.load_options()


class TestDoublePresetsInConfiguration(unittest.TestCase):
    def bridge(self, cfg, store=None):
        sb = SpeakerBridge("192.0.2.1", cfg, MagicMock(), store or PresetStore(None))
        sb.device_id = "DEV"
        sb.refresh_presets()
        return sb

    def test_schema_has_double_options_at_root_and_per_speaker(self):
        path = os.path.join(os.path.dirname(web.__file__), "config.yaml")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for n in range(1, 7):
            for k in ("url", "name", "favicon"):
                self.assertIn(f"\n  preset_{n}_double_{k}: str?\n", text)
                self.assertIn(f"\n      preset_{n}_double_{k}: str?\n", text)

    def test_double_option_fills_slot_n_plus_10(self):
        cfg = load({"preset_2_url": "http://a/2.mp3", "preset_2_double_url": " `http://a/12.mp3` ",
                    "preset_2_double_name": "Twelve", "speakers": []})
        sb = self.bridge(cfg)
        self.assertEqual(sb.presets[12]["url"], "http://a/12.mp3")
        self.assertEqual(sb.presets[12]["name"], "Twelve")
        self.assertEqual(sb.presets[12]["origin"], "config")
        self.assertEqual(set(sb.presets), {2, 12})

    def test_no_double_options_is_2_0_0_behaviour(self):
        sb = self.bridge(load({"preset_1_url": "http://a/1.mp3", "speakers": []}))
        self.assertEqual(set(sb.presets), {1})

    def test_env_for_standalone(self):
        cfg = load({}, {"PRESET_6_DOUBLE_URL": "http://a/16.mp3"})
        self.assertEqual(self.bridge(cfg).presets[16]["url"], "http://a/16.mp3")

    def test_per_speaker_double_url(self):
        cfg = load({"speakers": [{"host": "192.0.2.1", "preset_1_double_url": "http://s/11.mp3"}]})
        speaker_cfg = {**cfg, **cfg["speakers"][0]}
        self.assertEqual(self.bridge(speaker_cfg).presets[11]["url"], "http://s/11.mp3")

    def test_page_and_config_precedence_like_normal_presets(self):
        with tempfile.TemporaryDirectory() as d:
            store = PresetStore(os.path.join(d, "ui.json"))
            sb = self.bridge({"preset_3_double_url": "http://cfg/13"}, store)
            with patch("bose_bridge.bridge._store_preset"):
                sb.assign(13, "http://ui/13", "Ui", "")
            self.assertEqual(sb.presets[13]["url"], "http://ui/13")  # page wins
            sb.config["preset_3_double_url"] = "http://cfg/new"
            sb.refresh_presets()
            self.assertEqual(sb.presets[13]["url"], "http://cfg/new")  # later config edit wins


class TestDefaultNote(unittest.TestCase):
    def test_relay_serves_the_note(self):
        relay = Relay(0)
        self.addCleanup(relay.stop)
        with patch("bose_bridge.relay.local_ip_for", return_value="127.0.0.1"):
            url = relay.note_url("192.0.2.9")
        self.assertTrue(url.startswith("http://127.0.0.1:") and url.endswith("/note.png"))
        with urllib.request.urlopen(url, timeout=5) as r:
            self.assertEqual(r.headers["Content-Type"], "image/png")
            self.assertTrue(r.read().startswith(b"\x89PNG"))

    def test_no_note_when_relay_is_off(self):
        self.assertIsNone(Relay(0, enabled=False).note_url("192.0.2.9"))

    def test_station_without_logo_gets_the_note(self):
        relay = MagicMock()
        relay.note_url.return_value = "http://10.0.0.2:8767/note.png"
        sb = SpeakerBridge("192.0.2.9", {}, MagicMock(), relay=relay)
        sb.device_id, sb.av = "DEV", MagicMock()
        with patch("bose_bridge.bridge.lookup_station", return_value={}), \
                patch("bose_bridge.bridge.redirects_to_https", return_value=False):
            sb.play_url("http://r/1.mp3", {"name": "One"})
        didl = sb.av.SetAVTransportURI.call_args.kwargs["CurrentURIMetaData"]
        self.assertIn("<upnp:albumArtURI>http://10.0.0.2:8767/note.png</upnp:albumArtURI>", didl)

    def test_own_logo_is_kept(self):
        relay = MagicMock()
        sb = SpeakerBridge("192.0.2.9", {}, MagicMock(), relay=relay)
        sb.device_id, sb.av = "DEV", MagicMock()
        with patch("bose_bridge.bridge.redirects_to_https", return_value=False):
            sb.play_url("http://r/1.mp3", {"name": "One", "favicon": "http://r/i.png"})
        relay.note_url.assert_not_called()
        self.assertIn("http://r/i.png", sb.av.SetAVTransportURI.call_args.kwargs["CurrentURIMetaData"])

    def test_page_serves_the_note(self):
        server = web.make_server(web.Api({}), 0, None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/note.png", timeout=5) as r:
            self.assertTrue(r.read().startswith(b"\x89PNG"))

    def test_mqtt_buttons_use_logo_or_music_note(self):
        client = MagicMock()
        publish_discovery(client, "DEV", "Kitchen", "ST10",
                          {1: {"url": "http://a/1", "name": "One", "favicon": "https://a/1.png"},
                           2: {"url": "http://a/2", "name": "Two", "favicon": ""}}, "avail")
        cfgs = {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}
        one = cfgs["homeassistant/button/bose_DEV_preset_1/config"]
        two = cfgs["homeassistant/button/bose_DEV_preset_2/config"]
        self.assertEqual(one["entity_picture"], "https://a/1.png")
        self.assertNotIn("entity_picture", two)
        self.assertEqual(two["icon"], "mdi:music-note")


if __name__ == "__main__":
    unittest.main()
