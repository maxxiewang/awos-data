import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from collector.automatic import layout, parse_tsv, setup
from collector.vision import cv2, np


class AutoTest(TestCase):
    def test_header(self):
        for count in [1, 2, 3, 4, 5]:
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
    @patch("collector.automatic.select_airport")
    @patch("collector.automatic.detail", return_value={
        "focus": [50, 200], "menu": [400, 80], "tabs": [[100, 110], [300, 110]]})
    def test_no_manual_input(self, detail, select, sleep):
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
        select.assert_called_once_with(desktop, [400, 80], "ZUUU", 1.2)


@patch("time.sleep")
class LiveSearchTest(TestCase):
    def setUp(self):
        self.d = Mock()
        self.d.bounds.return_value = (0, 0, 400, 600)
        self.d.confirm_keys.return_value = (False, False)
        self.menu = [370, 60]
        self.frame = np.zeros((600, 400), dtype=np.uint8)
        self.target = [("ZBAA", [214, 320])]
        self.other = [("ZUUU", [215, 321])]

    def search(self, frames):
        from collector.automatic import select_airport
        with patch("collector.automatic.stable", return_value=self.frame), \
                patch("collector.automatic.visible_codes", side_effect=frames):
            select_airport(self.d, self.menu, "ZBAA", 1)

    def test_current_screen_needs_no_template(self, sleep):
        self.search([self.target, self.target])
        self.d.shortcut_home.assert_not_called()
        self.d.scroll.assert_not_called()
        self.d.click.assert_called_with([214, 320])

    def test_home_did_not_reset(self, sleep):
        self.search([self.other]*5 + [self.target]*2)
        self.d.shortcut_home.assert_called_once()
        self.d.scroll.assert_called_with(-1)
        self.d.click.assert_called_with([214, 320])

    def test_moved_during_ocr(self, sleep):
        moved = [("ZBAA", [218, 170])]
        self.search([self.target, moved, moved, moved])
        self.assertEqual(self.d.click.call_count, 2)
        self.d.click.assert_called_with([218, 170])

    def test_missing(self, sleep):
        with self.assertRaisesRegex(RuntimeError, "双向搜索"):
            self.search([self.other]*7)
        self.d.click.assert_called_once_with(self.menu)

    def test_duplicate(self, sleep):
        with self.assertRaisesRegex(RuntimeError, "多个候选"):
            self.search([self.target*2])
        self.d.click.assert_called_once_with(self.menu)


class DynamicRunwayTest(TestCase):
    def test_low_contrast_third_tab(self):
        page = np.full((500, 660), 255, np.uint8)
        page[60:190] = 114
        cv2.circle(page, (620, 90), 14, 255, 3)
        cv2.putText(page, "ZBAA", (290, 100), 0, .8, 255, 2)
        for i, text in enumerate(("01/19", "18L/36R", "18R/36L")):
            cv2.putText(page, text, (60+220*i, 170), 0, .7, 145 if i==2 else 240, 2)
        self.assertEqual(len(layout(page)["tabs"]), 2)
        actual = layout(page, expected=3)["tabs"]
        self.assertEqual(len(actual), 3)
        self.assertGreater(actual[-1][0], 490)

    def test_no_invented_coordinates(self):
        from collector.automatic import split_tabs
        self.assertEqual(split_tabs([(10, 36), (60, 81)], 3, 20, 10), [])
        self.assertEqual(split_tabs([(10, 11), (13, 14), (15, 20)], 3, 20, 10), [])

    @patch("time.sleep")
    @patch("collector.automatic.select_airport")
    @patch("collector.automatic.detail")
    def test_retry_layout_then_validate_table(self, detail, select, sleep):
        from collector.scan import cycle
        raw = Path("examples/zuuu.txt").read_text()
        a, b = raw.split("最新")
        second = a+"最新"+b.replace("20R","20L").replace("02L","02R")
        d, store = Mock(), Mock()
        d.copy.side_effect = [raw, second]
        wrong = dict(menu=[500, 40], focus=[50, 150], tabs=[[80, 100]])
        detail.side_effect = [wrong, wrong, dict(wrong, tabs=[[80,100],[310,100]])]
        cycle(d, dict(auto_layout=True, airports={"ZUUU":[]}, settle=1), store)
        detail.assert_called_with(d, expected=2)
        d.click.assert_any_call([310,100])
        self.assertEqual(store.save.call_count, 2)


class ResetDetailTest(TestCase):
    @patch("time.sleep")
    @patch("collector.automatic.select_airport")
    @patch("collector.automatic.detail")
    def test_home_before_layout_and_after_tab_change(self, detail, select, sleep):
        from collector.scan import cycle
        raw = Path("examples/zuuu.txt").read_text()
        a, b = raw.split("最新")
        other = a+"最新"+b.replace("20R", "20L").replace("02L", "02R")
        d = Mock()
        events = []
        d.shortcut_home.side_effect = lambda: events.append("home")
        select.side_effect = lambda *args: events.append("select")
        def header(*args):
            events.append("layout")
            return dict(menu=[400, 60], focus=[20, 140], tabs=[[80, 100], [240, 100]])
        detail.side_effect = header
        samples = iter([raw, other])
        def copy():
            events.append("copy")
            return next(samples)
        d.copy.side_effect = copy
        cycle(d, dict(auto_layout=True, airports={"ZUUU":[]}, settle=1), Mock())
        self.assertEqual(events, ["home", "layout", "select", "home", "layout", "copy", "home", "copy"])

    @patch("time.sleep")
    @patch("collector.automatic.stable")
    @patch("collector.automatic.layout")
    def test_delayed_page_retries_home(self, layout_mock, stable, sleep):
        from collector.automatic import detail
        d = Mock()
        layout_mock.side_effect = [ValueError(), ValueError(), {"tabs": []}]
        self.assertEqual(detail(d), {"tabs": []})
        d.shortcut_home.assert_called_once()
