import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock

from bose_bridge.bridge import SpeakerBridge
from bose_bridge.helpers import now_timestamp


class TestPresetReporting(unittest.TestCase):
    def test_now_timestamp_has_timezone(self):
        # Home Assistant rejects naive datetimes for device_class timestamp (#10).
        parsed = datetime.fromisoformat(now_timestamp())
        self.assertIsNotNone(parsed.tzinfo)
        self.assertIsNotNone(parsed.utcoffset())

    def _bridge(self):
        pub = MagicMock()
        sb = SpeakerBridge("192.0.2.10", {}, pub)
        sb.device_id = "DEV1"
        return sb, pub

    def test_play_preset_publishes_timezone_aware_time(self):
        sb, pub = self._bridge()
        sb._play_preset(3)  # no URL configured: report only, no UPnP
        calls = {c.args[0]: c for c in pub.publish.call_args_list}
        ts = calls["bose_bridge/DEV1/last_preset_time"].args[1]
        self.assertIsNotNone(datetime.fromisoformat(ts).tzinfo)
        self.assertEqual(calls["bose_bridge/DEV1/last_preset"].args[1], "3")

    def test_play_preset_publishes_non_retained_event(self):
        sb, pub = self._bridge()
        sb._play_preset(5)
        calls = {c.args[0]: c for c in pub.publish.call_args_list}
        ev = calls["bose_bridge/DEV1/preset_event"]
        self.assertEqual(json.loads(ev.args[1]), {"event_type": "preset_5"})
        # A retained event would replay as a new press whenever HA resubscribes.
        self.assertFalse(ev.kwargs["retain"])


if __name__ == "__main__":
    unittest.main()
