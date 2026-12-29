import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch, call

from collector.airports import calibrate, choose

RAW = Path("examples/zuuu.txt").read_text()
UP = (False, False, False, False)
SHIFT = (True, False, False, False)
CTRL = (False, True, False, False)
HOME = (False, False, True, False)


class AirportTest(TestCase):
    def setUp(self):
        self.d = Mock()
        self.d.bounds.return_value = (0, 0, 640, 640)
        self.d.confirm_keys.side_effect = [(True, False), (False, False)] * 2
        self.d.point.return_value = [80, 250]
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "config.json"
        self.cfg = dict(settle=1, window_size=[640, 640], airport_button=[580, 50],
                        tabs={"2": [[80, 100], [240, 100]]}, airports={"ZUUU": []})
        self.path.write_text(json.dumps(self.cfg))

    @patch("collector.airports.time.sleep")
    def test_reset(self, sleep):
        self.d.keys.side_effect = [CTRL, UP, CTRL, UP, HOME, UP, CTRL, UP, SHIFT, UP]
        self.assertEqual(choose(self.d, "ZUUU", self.d.bounds()), [3, [80, 250]])
        self.d.shortcut_home.assert_called_once()

    @patch("collector.airports.time.sleep")
    def test_mismatch_preserves_settings(self, sleep):
        self.d.copy.return_value = RAW
        self.d.keys.side_effect = [SHIFT, UP]
        with self.assertRaisesRegex(RuntimeError, "ZSPD"):
            calibrate(self.d, Mock(), self.path, ["ZSPD"])
        self.assertEqual(json.loads(self.path.read_text()), self.cfg)

    @patch("collector.airports.time.sleep")
    def test_replay(self, sleep):
        tabs, detail = RAW.split("最新")
        other = tabs + "最新" + detail.replace("20R", "20L").replace("02L", "02R")
        second = RAW.replace("ZUUU", "ZSPD")
        self.d.copy.side_effect = [RAW, second, RAW, second, other.replace("ZUUU","ZSPD"), RAW, other]
        self.d.keys.side_effect = [SHIFT, UP, CTRL, UP, SHIFT, UP]
        self.d.point.side_effect = [[90, 180], [300, 320], [80, 250], [310, 330]]
        calibrate(self.d, Mock(), self.path, ["ZSPD", "ZUUU"])
        self.assertEqual(self.d.shortcut_home.call_count, 4)
        self.assertEqual(self.d.scroll.call_args_list, [call(3), call(3)])
        config = json.loads(self.path.read_text())
        self.assertEqual(config["airports"]["ZUUU"], [[580, 50], "home", 3, [80, 250]])
        self.assertEqual(config["body_focus"], {"ZSPD": [300, 320], "ZUUU": [310, 330]})
        self.assertEqual(self.d.click.call_args_list.count(call([310, 330])), 3)
        backup, = (self.path.parent / "data").glob("config-before-*.json")
        self.assertEqual(json.loads(backup.read_text()), self.cfg)

    @patch("collector.scan.time.sleep")
    def test_delayed_clipboard(self, sleep):
        from collector.desktop import ClipboardTimeout
        from collector.scan import read_page
        self.d.copy.side_effect = [ClipboardTimeout(), RAW]
        self.assertEqual(read_page(self.d, "ZUUU")["icao"], "ZUUU")
        self.d.click.assert_not_called()

    @patch("collector.scan.time.sleep")
    def test_refocus_after_timeout(self, sleep):
        from collector.desktop import ClipboardTimeout
        from collector.scan import read_page
        self.d.copy.side_effect = [ClipboardTimeout(), ClipboardTimeout(), RAW]
        sample = read_page(self.d, "ZUUU", focus=[150, 300])
        self.assertEqual(sample["icao"], "ZUUU")
        self.assertEqual(self.d.click.call_args_list, [call([150, 300])] * 2)

    @patch("collector.scan.time.sleep")
    def test_new_focus_point(self, sleep):
        from collector.airports import confirm_selection
        self.d.copy.return_value = RAW
        confirm_selection(self.d, Mock(), self.cfg, "ZUUU", [15, 40], self.d.bounds())
        self.assertEqual(self.cfg["body_focus"]["ZUUU"], [80, 250])
        self.assertEqual(self.d.click.call_args_list, [call([15, 40]), call([80, 250])])
        actions = [x for x in self.d.method_calls if x[0] in ("click", "copy")]
        self.assertEqual(actions, [call.click([15, 40]), call.click([80, 250]), call.copy()])

    def test_focus_loss_stops_immediately(self):
        from collector.scan import read_page
        self.d.copy.side_effect = RuntimeError("目标窗口失去焦点")
        with self.assertRaisesRegex(RuntimeError, "失去焦点"):
            read_page(self.d, "ZUUU")
        self.d.copy.assert_called_once()
        self.d.click.assert_not_called()
