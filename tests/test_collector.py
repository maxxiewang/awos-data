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


class TargetsTest(unittest.TestCase):
    def test_fixed_eight(self):
        from collector.targets import AIRPORTS, require_eight
        expected = {"ZBAA", "ZUUU", "ZUCK", "ZSPD", "ZGSZ", "ZGGG", "ZHHH", "ZSQD"}
        self.assertEqual(AIRPORTS, tuple("ZSPD ZSQD ZBAA ZGGG ZGSZ ZHHH ZUCK ZUUU".split()))
        self.assertEqual(set(AIRPORTS), expected)
        self.assertEqual(len(AIRPORTS), 8)
        config = {"airports": dict.fromkeys(reversed(AIRPORTS), [])}
        require_eight(config)
        self.assertEqual(tuple(config["airports"]), AIRPORTS)
        for codes in ({"ZSPD", "ZUUU"}, expected | {"ZSSS"}):
            with self.assertRaises(ValueError):
                require_eight({"airports": dict.fromkeys(codes, [])})

    def test_foreign_airport_never_clicked(self):
        desktop, store = Mock(), Mock()
        with self.assertRaises(ValueError):
            cycle(desktop, {"airports": {"ZSSS": [[100, 100]]}}, store)
        desktop.click.assert_not_called()
        store.save.assert_not_called()


class TimingTest(unittest.TestCase):
    @patch("collector.scan.time.sleep")
    @patch("collector.scan.time.monotonic", side_effect=[1, 2, 12, 32])
    def test_includes_setup_and_each_station(self, clock, sleep):
        desktop = Mock()
        raw = RAW.replace("02L/20R02R/20L", "02L/20R")
        desktop.copy.side_effect = [raw, raw.replace("ZUUU", "ZUCK")]
        timing = {}
        cycle(desktop, dict(airports={"ZUUU": [], "ZUCK": []}, settle=1), Mock(), timings=timing)
        self.assertEqual(timing, dict(seconds=31, airports={"ZUUU": 10, "ZUCK": 20}))

    @patch("builtins.print")
    @patch("collector.airports.cycle")
    def test_benchmark_excludes_partial_rounds(self, run, output):
        from collector.airports import benchmark
        from collector.targets import AIRPORTS
        seconds = iter([100, 30, 120])
        def measure(desktop, cfg, store, *, timings):
            timings["seconds"] = next(seconds)
            return {"ZGSZ": ["15/33"]} if timings["seconds"] == 30 else {}
        run.side_effect = measure
        benchmark(Mock(), dict(airports=dict.fromkeys(AIRPORTS, []), auto_layout=True), 3)
        self.assertIn("完整 2/3 轮，平均 110.0 秒", output.call_args.args[0])
