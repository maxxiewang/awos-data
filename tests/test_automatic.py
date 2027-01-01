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
        desktop.click.assert_any_call([300, 110], deliberate=True)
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

    def search(self, frames, airport="ZBAA"):
        from collector.automatic import select_airport
        with patch("collector.automatic.stable", return_value=self.frame), \
                patch("collector.automatic.visible_codes", side_effect=frames):
            select_airport(self.d, self.menu, airport, 1)

    def test_current_screen_needs_no_template(self, sleep):
        self.search([self.target, self.target])
        self.d.shortcut_home.assert_not_called()
        self.d.scroll.assert_not_called()
        self.d.click.assert_called_with([214, 320])

    def test_shanghai_already_visible(self, sleep):
        target = [("ZSPD", [200, 120])]
        self.search([target, target], "ZSPD")
        self.d.shortcut.assert_not_called()
        self.d.scroll.assert_not_called()

    def test_fast_home_rechecks_shanghai_before_click(self, sleep):
        target = [("ZSPD", [200, 120])]
        moved = [("ZSPD", [201, 160])]
        self.search([self.other, target, moved, moved], "ZSPD")
        self.d.shortcut.assert_called_once_with("Home")
        self.d.scroll.assert_not_called()
        self.d.click.assert_called_with([201, 160])
        self.assertEqual(self.d.click.call_count, 2)

    def test_fast_scroll_when_ctrl_home_ignored(self, sleep):
        from collector.automatic import select_airport
        target = [("ZSPD", [200, 120])]
        screens = [self.frame, self.frame, self.frame+10] + [self.frame+20]*4
        with patch("collector.automatic.stable", side_effect=screens), \
                patch("collector.automatic.visible_codes", side_effect=[self.other]*3+[target]*3):
            select_airport(self.d, self.menu, "ZSPD", 1)
        self.assertEqual([c.args[0] for c in self.d.scroll.call_args_list], [-10, -10])
        self.d.click.assert_called_with([200, 120])

    def test_stalled_fast_scroll_falls_back_to_normal_search(self, sleep):
        target = [("ZSPD", [200, 120])]
        self.search([self.other]*3 + [target]*2, "ZSPD")
        self.assertEqual([c.args[0] for c in self.d.scroll.call_args_list], [-10, 1])
        self.d.click.assert_called_with([200, 120])

    def test_cancel_during_fast_return(self, sleep):
        from collector.automatic import SearchCancelled
        self.d.confirm_keys.side_effect = [(False, False), (False, True)]
        with self.assertRaises(SearchCancelled):
            self.search([self.other], "ZSPD")
        self.d.scroll.assert_not_called()
        self.d.click.assert_called_once_with(self.menu)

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
    def test_shenzhen_centers_each_label_independently(self):
        page = np.full((500, 660), 255, np.uint8)
        page[60:190] = 114
        cv2.circle(page, (620, 90), 14, 255, 3)
        cv2.putText(page, "ZGSZ", (290, 100), 0, .8, 255, 2)
        centers = []
        for label, x, y in [("16R/34L", 50, 170), ("16L/34R", 270, 168), ("15/33", 520, 176)]:
            ink = np.zeros_like(page)
            cv2.putText(ink, label, (x, y), 0, .7, 255, 2)
            page[ink > 0] = 240
            l, t, w, h = cv2.boundingRect(ink)
            centers.append([l+w//2, t+h//2])
        self.assertEqual(layout(page, expected=3)["tabs"], centers)

    def test_mint_borders_do_not_merge_pin_with_short_third_tab(self):
        page = np.full((520, 689), 255, np.uint8)
        page[40:126] = 88
        cv2.putText(page, "ZGSZ", (320, 66), 0, .5, 255, 1)
        cv2.ellipse(page, (660, 81), (10, 5), 0, 0, 360, 255, 1)
        page[124:126, 236:452] = 255
        for l, r in [(100, 159), (314, 374), (541, 579)]:
            page[99:111, l:r] = 210
        for width in (1, 2):
            page[:, :width] = page[:, -width:] = 225
            for contrast in (122, 30):
                with self.subTest(width=width, contrast=contrast):
                    page[99:111, 541:579] = 88 + contrast
                    expected = [[129, 105], [344, 105], [560, 105]]
                    self.assertEqual(layout(page, expected=3)["tabs"], expected)
                    if contrast == 122:
                        self.assertEqual(layout(page)["tabs"], expected)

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
        self.assertEqual(split_tabs([(10, 36), (60, 81)], 3, 10), [])
        self.assertEqual(split_tabs([(10, 11), (13, 14), (15, 20)], 3, 10), [])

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
        detail.side_effect = [wrong, wrong] + [dict(wrong, tabs=[[80,100],[310,100]])]*2
        cycle(d, dict(auto_layout=True, airports={"ZUUU":[]}, settle=1), store)
        detail.assert_called_with(d, expected=2)
        d.click.assert_any_call([310,100], deliberate=True)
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
        def header(*args, **kwargs):
            events.append("layout")
            return dict(menu=[400, 60], focus=[20, 140], tabs=[[80, 100], [240, 100]])
        detail.side_effect = header
        samples = iter([raw, other])
        def copy():
            events.append("copy")
            return next(samples)
        d.copy.side_effect = copy
        cycle(d, dict(auto_layout=True, airports={"ZUUU":[]}, settle=1), Mock())
        self.assertEqual(events, ["home", "layout", "select", "home", "layout", "copy", "layout", "home", "copy"])

    @patch("time.sleep")
    @patch("collector.automatic.stable")
    @patch("collector.automatic.layout")
    def test_delayed_page_retries_home(self, layout_mock, stable, sleep):
        from collector.automatic import detail
        d = Mock()
        layout_mock.side_effect = [ValueError(), ValueError(), {"tabs": []}]
        self.assertEqual(detail(d), {"tabs": []})
        d.shortcut_home.assert_called_once()


class HiddenRunwayTest(TestCase):
    labels = ["02L/20R", "02R/20L", "01R/19L", "01L/19R", "03/21"]
    header = dict(tabs=[[100, 100], [300, 100]], focus=[30, 150], menu=[410, 70])

    def sample(self, i):
        return dict(icao="ZBAA", runway_tabs=self.labels, runway=self.labels[i],
                    raw="fixture", observed_at="2026-12-29T15:02:00Z",
                    stations={k: {"temperature_c": 15} for k in self.labels[i].split("/")})

    @patch("time.sleep")
    @patch("collector.automatic.detail")
    @patch("collector.automatic.advance_strip")
    @patch("collector.scan.read_page")
    def test_five_tabs_two_at_a_time(self, read, move, detail, sleep):
        detail.return_value = self.header
        from collector.scan import visible_runways
        move.side_effect = [self.header, self.header]
        read.side_effect = [self.sample(i) for i in (0, 1, 2, 3, 3, 4)]
        store = Mock()
        gaps = visible_runways(Mock(), self.header, self.sample(0), 1, store)
        self.assertFalse(gaps)
        self.assertEqual([c.args[0]["runway"] for c in store.save.call_args_list], self.labels)

    @patch("time.sleep")
    @patch("collector.automatic.select_airport")
    @patch("collector.automatic.detail")
    @patch("collector.automatic.advance_strip", return_value=None)
    @patch("collector.scan.read_page")
    def test_missing_reported_and_next_airport_runs(self, read, move, detail, select, sleep):
        from collector.scan import cycle
        detail.return_value = self.header
        other = dict(self.sample(0), icao="ZGSZ", runway_tabs=self.labels[:1])
        read.side_effect = [self.sample(0), self.sample(0), self.sample(1), other]
        store = Mock()
        cfg = dict(auto_layout=True, airports={"ZBAA": [], "ZGSZ": []}, settle=1)
        self.assertEqual(cycle(Mock(), cfg, store), {"ZBAA": self.labels[2:]})
        self.assertEqual(store.save.call_count, 3)
        self.assertEqual(store.save.call_args.args[0]["icao"], "ZGSZ")

    @patch("time.sleep")
    @patch("collector.automatic.select_airport")
    @patch("collector.automatic.detail")
    @patch("collector.automatic.advance_strip", return_value=None)
    @patch("collector.scan.read_page")
    def test_partial_verification_backup_then_keep_existing(self, read, move, detail, select, sleep):
        d = Mock()
        d.bounds.return_value = (0, 0, 450, 720)
        d.copy.return_value = Path("examples/zuuu.txt").read_text()
        detail.return_value = self.header
        read.side_effect = [self.sample(i) for i in (0, 0, 1, 0, 0, 1)]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"airports":{"ZSPD":[]}}')
            setup(d, path, ["ZBAA"])
            self.assertIn("ZBAA", json.loads(path.read_text())["airports"])
            backup, = (path.parent / "data").glob("config-before-*.json")
            self.assertIn("ZSPD", backup.read_text())
            old = path.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "未采到"):
                setup(d, path, ["ZBAA"])
            self.assertEqual(old, path.read_bytes())

    @patch("time.sleep")
    @patch("collector.automatic.select_airport")
    @patch("collector.automatic.detail")
    @patch("collector.automatic.advance_strip")
    @patch("collector.scan.read_page")
    def test_guangzhou_scope(self, read, move, detail, select, sleep):
        from collector.scan import cycle
        detail.return_value = dict(self.header, tabs=[[182,102], [506,102], [669,102]])
        cfg = dict(auto_layout=True, airports={"ZGGG":[]}, settle=1)
        for indices, expected in [([0,1], {}), ([1,0], {}), ([3,0,1], {}),
                                  ([0,2], {"ZGGG": ["02R/20L"]})]:
            with self.subTest(indices=indices):
                read.side_effect = [dict(self.sample(i), icao="ZGGG") for i in indices]
                store, desktop = Mock(), Mock()
                self.assertEqual(cycle(desktop, cfg, store), expected)
                saved = [c.args[0] for c in store.save.call_args_list]
                self.assertEqual(sorted(e["runway"] for e in saved),
                                 self.labels[:1] if expected else self.labels[:2])
                self.assertEqual(saved[0]["runway_tabs"], self.labels)
                self.assertNotIn([669,102], [c.args[0] for c in desktop.click.call_args_list])
        move.assert_not_called()


@patch("time.sleep")
@patch("collector.automatic.select_airport")
@patch("collector.automatic.detail")
class ShenzhenTest(TestCase):
    def setUp(self):
        self.desktop, self.store = Mock(), Mock()
        self.cfg = dict(auto_layout=True, airports={"ZGSZ": []}, settle=1)
        self.header = dict(menu=[420, 70], focus=[30, 160],
                           tabs=[[87, 110], [220, 110], [354, 110]])
        body = Path("examples/zuuu.txt").read_text().split("最新", 1)[1]
        self.pages = ["ZGSZ\n16R/34L16L/34R15/33\n最新" +
                      body.replace("02L", left).replace("20R", right)
                      for left, right in [("16R", "34L"), ("16L", "34R"), ("15", "33")]]

    def test_relocate_after_stale_table(self, detail, select, sleep):
        from collector.scan import cycle
        detail.side_effect = [self.header]*5 + [
                              dict(self.header, tabs=[[90, 110], [230, 110], [365, 110]])]
        a, b, c = self.pages
        self.desktop.copy.side_effect = [a, b, b, b, a, c]
        self.assertEqual(cycle(self.desktop, self.cfg, self.store), {})
        clicks = [c.args[0] for c in self.desktop.click.call_args_list if c.kwargs.get("deliberate")]
        self.assertEqual(clicks, [[220, 110], [354, 110], [87, 110], [365, 110]])
        self.assertEqual([x.args[0]["runway"] for x in self.store.save.call_args_list],
                         ["16R/34L", "16L/34R", "15/33"])

    def test_persistent_mismatch(self, detail, select, sleep):
        from collector.scan import cycle
        detail.return_value = self.header
        self.cfg["airports"]["ZHHH"] = []
        a, b, _ = self.pages
        other = a.replace("ZGSZ", "ZHHH").replace("16L/34R15/33", "")
        self.desktop.copy.side_effect = [a, b, b, b, a] + [b]*4 + [other]
        self.assertEqual(cycle(self.desktop, self.cfg, self.store), {"ZGSZ": ["15/33"]})
        self.assertEqual(self.store.save.call_count, 3)
        self.assertEqual(self.store.save.call_args.args[0]["icao"], "ZHHH")

    def test_wrong_airport_stops(self, detail, select, sleep):
        from collector.scan import cycle
        detail.return_value = self.header
        a, b, c = self.pages
        self.desktop.copy.side_effect = [a, b] + [c.replace("ZGSZ", "ZHHH")]*5
        with self.assertRaisesRegex(RuntimeError, "实际 ZHHH"):
            cycle(self.desktop, self.cfg, self.store)
        self.assertEqual(detail.call_count, 4)

    def test_diagnose_preserves_config_and_crops_strip(self, detail, select, sleep):
        detail.return_value = self.header
        self.desktop.bounds.return_value = (0, 0, 450, 720)
        self.desktop.copy.side_effect = [self.pages[0], *self.pages]
        gray = np.full((720, 450), 115, np.uint8)
        with TemporaryDirectory() as tmp, patch("collector.vision.frame", return_value=gray):
            path = Path(tmp) / "config.json"
            original = '{"airports":{"ZSPD":[]}}'
            path.write_text(original)
            setup(self.desktop, path, ("ZGSZ",), diagnose=True)
            self.assertEqual(path.read_text(), original)
            image, = path.parent.glob("data/tabs-ZGSZ-*/*-15-33.png")
            strip = cv2.imread(str(image), 0)
            self.assertEqual(strip.shape, (114, 450))
            self.assertEqual(strip[28, 354+8], 0)
            self.assertEqual(strip[85, 354+8], 115)
