import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from collector.scan import cycle
from collector.parser import parse
from shared.protocol import capture

RAW = Path("examples/zuuu.txt").read_text(encoding="utf8")


class CollectorTest(unittest.TestCase):
    def test_order_and_missing(self):
        event = capture(parse(RAW))
        self.assertEqual(event["raw"], RAW)
        self.assertEqual(event["runway"], "02L/20R")
        self.assertEqual(event["runway_tabs"], ["02L/20R", "02R/20L"])
        self.assertEqual(event["observed_at"], "2026-12-29T09:23:00Z")
        right, mid, left = [event["stations"][k] for k in ("20R", "MID", "02L")]
        self.assertEqual(right["temperature_c"], 11.25)
        self.assertEqual(left["temperature_c"], 11.45)
        self.assertIsNone(mid["temperature_c"])
        self.assertEqual(mid["optical_range_m"], 4700)
        self.assertEqual(left["rain_1min"], 0)
        self.assertEqual(right["wind_m10"]["direction_deg"], 120)
        self.assertEqual(right["wind_2min"]["speed_mps"], 4)
        self.assertEqual(left["runway_visual_range_m"], "P2000")
        self.assertEqual(len(mid), 10)

    def test_negative_and_incomplete(self):
        sample = parse(RAW.replace("11.45", "−1.05").replace("\n", "\r\n"))
        self.assertEqual(sample["stations"]["02L"]["temperature_c"], -1.05)
        for broken in [RAW.replace("MID", ""), RAW.replace("11.25", ""),
                       RAW.replace("UTC", "CST"), RAW.split("24小时")[0]]:
            with self.assertRaises(ValueError):
                parse(broken)

    @patch("collector.scan.time.sleep")
    def test_switch_and_reject_previous(self, sleep):
        desktop, store = Mock(), Mock()
        second = RAW[:RAW.index("最新")] + RAW[RAW.index("最新"):].replace("20R", "20L").replace("02L", "02R")
        desktop.copy.side_effect = [RAW, RAW, second]
        config = dict(airports={"ZUUU": []}, tabs={"2": [[10, 20], [30, 20]]}, settle=1)
        cycle(desktop, config, store)
        desktop.click.assert_called_once_with([30, 20])
        self.assertEqual([c.args[0]["runway"] for c in store.save.call_args_list], ["02L/20R", "02R/20L"])
        desktop.copy.side_effect = None
        desktop.copy.return_value = RAW
        config["airports"] = {"ZUCK": []}
        with self.assertRaises(RuntimeError):
            cycle(desktop, config, store)
        self.assertEqual(store.save.call_count, 2)
