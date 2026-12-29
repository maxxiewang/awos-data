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
        self.d.point.side_effect = [[90, 180], [80, 250]]
        calibrate(self.d, Mock(), self.path, ["ZSPD", "ZUUU"])
        self.assertEqual(self.d.shortcut_home.call_count, 4)
        self.assertEqual(self.d.scroll.call_args_list, [call(3), call(3)])
        config = json.loads(self.path.read_text())
        self.assertEqual(config["airports"]["ZUUU"], [[580, 50], "home", 3, [80, 250]])
        backup, = (self.path.parent / "data").glob("config-before-*.json")
        self.assertEqual(json.loads(backup.read_text()), self.cfg)
