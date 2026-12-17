import io
import unittest
from unittest.mock import patch

import bose_bridge.preset_sync as preset_sync


class DummyResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


PRESETS_XML = (
    '<presets>'
    '<preset id="1"><ContentItem source="UPNP" location="http://radio/1" /></preset>'
    '<preset id="4"><ContentItem source="SPOTIFY" location="/playback/x" /></preset>'
    '</presets>'
)


class TestEmptyPresets(unittest.TestCase):
    def test_fetch_preset_slots(self):
        with patch("bose_bridge.preset_sync.urllib.request.urlopen",
                   return_value=DummyResponse(PRESETS_XML.encode())):
            self.assertEqual(preset_sync.fetch_preset_slots("h"), {1, 4})

    def test_fetch_preset_slots_unreadable_returns_none(self):
        with patch("bose_bridge.preset_sync.urllib.request.urlopen", side_effect=OSError("down")):
            self.assertIsNone(preset_sync.fetch_preset_slots("h"))

    def test_check_warns_and_does_not_write_by_default(self):
        configured = {2: {"url": "http://radio/2"}}  # 2 is handled by sync_presets
        with patch.object(preset_sync, "fetch_preset_slots", return_value={1, 4}), \
             patch.object(preset_sync, "_store_preset") as store:
            empty = preset_sync.check_empty_presets("h", configured)
        self.assertEqual(empty, [3, 5, 6])
        store.assert_not_called()

    def test_check_fills_only_empty_slots(self):
        with patch.object(preset_sync, "fetch_preset_slots", return_value={1, 4}), \
             patch.object(preset_sync, "_store_preset", return_value=True) as store, \
             patch.object(preset_sync, "_current_preset_url", return_value="http://127.0.0.1/x"), \
             patch.object(preset_sync.time, "sleep"):
            empty = preset_sync.check_empty_presets("h", {}, fill=True)
        self.assertEqual(empty, [])
        written = [c.args[1] for c in store.call_args_list]
        self.assertEqual(written, [2, 3, 5, 6])  # 1 (UPNP) and 4 (Spotify) untouched
        self.assertEqual(store.call_args_list[0].args[2], "http://127.0.0.1/bose-bridge/preset-2")

    def test_check_does_nothing_when_presets_unreadable(self):
        with patch.object(preset_sync, "fetch_preset_slots", return_value=None), \
             patch.object(preset_sync, "_store_preset") as store:
            self.assertEqual(preset_sync.check_empty_presets("h", {}, fill=True), [])
        store.assert_not_called()


if __name__ == "__main__":
    unittest.main()
