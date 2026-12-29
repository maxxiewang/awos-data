import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from collector.automatic import layout, parse_tsv, setup
from collector.vision import cv2, np


class AutoTest(TestCase):
    def test_header(self):
        for count in [1, 2, 4]:
            page = np.full((700, 700), 255, np.uint8)
            page[60:190] = 114
            cv2.circle(page, (660, 90), 14, 255, 3)
            cv2.putText(page, "ZUUU", (310, 100), 0, .8, 255, 2)
            for i in range(count):
                x = round(700*(i+.5)/count)
                cv2.putText(page, "02L/20R", (x-48, 170), 0, .7, 230, 2)
            result = layout(page)
            self.assertEqual(len(result["tabs"]), count)
            self.assertEqual(result["menu"], [660, 90])
            self.assertGreater(result["focus"][1], 190)

    def test_reject_blank_page(self):
        with self.assertRaises(ValueError):
            layout(np.full((720, 450), 255, np.uint8))

    def test_tsv_keeps_positions_when_first_code_missing(self):
        tsv = "5\t1\t1\t1\t1\t1\t20\t112\t130\t40\t95\tZUUU"
        items = [([10, 20], None), ([70, 300], None)]
        self.assertEqual(list(parse_tsv(tsv, items)), [("ZUUU", [70, 300])])

    @patch("time.sleep")
    @patch("collector.vision.select")
    @patch("collector.automatic.discover", return_value={"ZUUU": "test"})
    @patch("collector.automatic.detail", return_value={
        "focus": [50, 200], "menu": [400, 80], "tabs": [[100, 110], [300, 110]]})
    def test_no_manual_input(self, detail, discover, select, sleep):
        raw = Path("examples/zuuu.txt").read_text()
        a, b = raw.split("最新")
        other = a+"最新"+b.replace("02L", "02R").replace("20R", "20L")
        desktop = Mock()
        desktop.bounds.return_value = (0, 0, 450, 720)
        desktop.copy.side_effect = [raw, raw, other]
        with TemporaryDirectory() as d:
            path = Path(d)/"config.json"
            setup(desktop, path, ["ZUUU"])
            self.assertTrue(json.loads(path.read_text())["auto_layout"])
        desktop.point.assert_not_called()
        desktop.click.assert_any_call([300, 110])
        self.assertTrue(select.call_args.kwargs["list_open"])
