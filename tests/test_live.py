import json
import logging
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from collector import live
from collector.outbox import Outbox
from collector.parser import parse
from collector.targets import AIRPORTS
from server.api import create_server
from shared.protocol import capture
from shared.store import Store


class LiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "collector.db"
        self.sample = parse(Path("examples/zuuu.txt").read_text())
        self.box = Outbox(self.path)

    def test_duplicate_revision_restart(self):
        self.assertTrue(self.box.save(capture(self.sample)))
        again = Outbox(self.path)
        self.assertFalse(again.save(capture(self.sample)))
        self.assertTrue(again.save(capture(dict(self.sample, raw="revision"))))
        self.assertTrue(again.save(capture(self.sample)))  # revision reverted
        self.assertTrue(again.save(capture(dict(self.sample, icao="ZSPD"))))
        self.assertEqual(again.backlog(), 4)
        self.assertEqual(again.duplicates, 1)

    def test_prune_only_confirmed(self):
        a, b, c = [capture(self.sample) for _ in range(3)]
        for event in (a, b, c):
            Store(self.path).save(event)
        self.box.mark(a["id"])
        with closing(self.box.connect()) as db, db:
            db.execute("UPDATE events SET received_at='2020-01-01T00:00:00Z'")
            db.execute("UPDATE events SET sent_at=received_at WHERE id=?", (b["id"],))
        self.assertEqual(self.box.prune(), 1)
        self.assertEqual(self.box.pending(0)[0], c["id"])
        self.assertEqual([row["event"] for row in self.box.export(0)], [a, c])

    def test_sender_offline_restart_and_wakeup(self):
        nas = Store(self.path.parent/"nas.db")
        server = create_server(("127.0.0.1", 0), nas, None)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/v1/events"
        demo = capture(json.loads(Path("examples/sample.json").read_text()))
        Store(self.path).save(demo)
        first = capture(self.sample)
        Store(self.path).save(first)
        self.assertFalse(self.box.save(capture(self.sample)))
        with patch("shared.delivery.build_opener") as opener:
            opener.return_value.open.side_effect = OSError("offline")
            live.deliver(self.box, url, None)
        self.assertIsNone(self.box.pending(0))
        self.assertEqual(self.box.backlog(), 1)
        with closing(self.box.connect()) as db, db:
            db.execute("UPDATE events SET retry_at=0")
        box = Outbox(self.path)
        confirmed = threading.Event()
        def mark(key, retry_at=None):
            Outbox.mark(box, key, retry_at)
            confirmed.set()
        box.mark = mark
        stop = threading.Event()
        thread = threading.Thread(target=live.sender, args=(box, url, None, stop))
        thread.start()
        try:
            self.assertTrue(confirmed.wait(3))
            confirmed.clear()
            second = capture(dict(self.sample, raw="revision"))
            box.save(second)
            self.assertTrue(confirmed.wait(3))
            self.assertEqual(box.backlog(), 0)
            self.assertEqual(box.confirmed, 2)
            self.assertEqual([r["event"] for r in nas.export(0)], [first, second])
        finally:
            stop.set()
            box.wake.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())

    @patch("collector.live.time.sleep")
    @patch("collector.live.ready_page", return_value=False)
    @patch("collector.live.scan_airport")
    def test_retry_skip_keep_order(self, scan, ready, sleep):
        scan.side_effect = [RuntimeError(), RuntimeError()] + [[]]*7
        with self.assertLogs(level="INFO") as logs:
            live.collect_round(Mock(), {}, self.box, 1)
        self.assertEqual([c.args[3] for c in scan.call_args_list], [AIRPORTS[0], *AIRPORTS])
        self.assertIn("未完成", logs.output[-1])

    @patch("collector.live.time.sleep")
    @patch("collector.live.stable")
    @patch("collector.live.layout", side_effect=ValueError())
    @patch("collector.live.visible_codes", return_value=[("ZSPD", []), ("ZSSS", [])])
    def test_wait_focus_then_recognize_list(self, codes, layout, stable, sleep):
        d = Mock()
        d.begin_scan.side_effect = [RuntimeError("focus"), (0, 0, 500, 700)]
        self.assertTrue(live.ready_page(d))
        sleep.assert_called_once_with(5)
        d.click.assert_not_called()

    def test_run_starts_sender_and_delivers_first_round(self):
        nas = Store(self.path.parent / "nas.db")
        server = create_server(("127.0.0.1", 0), nas, None)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/v1/events"
        event = capture(self.sample)
        sent = threading.Event()
        worker = []
        def acknowledge(key, retry_at=None):
            Outbox.mark(self.box, key, retry_at)
            worker.append(threading.current_thread())
            sent.set()
        self.box.mark = acknowledge

        def collect(desktop, config, box, number):
            self.assertEqual(number, 1)
            box.save(event)
            self.assertTrue(sent.wait(3), "live.run did not start a working sender")
            raise KeyboardInterrupt

        with patch("collector.live.time.sleep"), patch("collector.live.collect_round", collect):
            with self.assertRaises(KeyboardInterrupt):
                live.run(Mock(), {}, self.box, url, None)
        self.assertFalse(worker[0].is_alive())
        self.assertEqual(self.box.backlog(), 0)
        self.assertEqual([r["event"] for r in nas.export(0)], [event])

    @patch("collector.live.time.sleep")
    @patch("collector.live.collect_round", side_effect=[None, KeyboardInterrupt()])
    def test_next_round_starts_without_sleep(self, collect, sleep):
        with self.assertRaises(KeyboardInterrupt):
            live.run(Mock(), {}, self.box, "http://127.0.0.1", None)
        sleep.assert_called_once_with(10)
        self.assertEqual([c.args[3] for c in collect.call_args_list], [1, 2])

    @patch("collector.live.time.sleep")
    @patch("collector.live.ready_page", return_value=False)
    @patch("collector.automatic.select_airport")
    @patch("collector.automatic.detail")
    def test_two_rounds_23_groups(self, detail, select, ready, sleep):
        # Synthetic UI data. Exercise real parsing, route selection and SQLite writes.
        labels = ["02L/20R", "02R/20L", "15/33", "16R/34L"]
        counts = dict(zip(AIRPORTS, (4, 2, 3, 2, 3, 3, 4, 2)))
        pages = []
        body = self.sample["raw"].split("最新", 1)[1]
        for code, count in counts.items():
            for label in labels[:count]:
                left, right = label.split("/")
                pages.append(code + "\n" + "".join(labels[:count]) + "\n最新" +
                             body.replace("02L", left).replace("20R", right))
        d = Mock()
        d.copy.side_effect = pages * 2
        def header(*args, **kwargs):
            n = counts[select.call_args.args[2]] if select.called else 2
            return dict(menu=[400, 60], focus=[20, 140], tabs=[[50+100*i, 90] for i in range(n)])
        detail.side_effect = header
        previous = live.log.level
        self.addCleanup(live.log.setLevel, previous)
        live.log.setLevel(logging.INFO)
        with self.assertLogs(level="INFO") as logs, patch("builtins.print") as output, \
                patch("collector.vision.cv2.imwrite") as write_image:
            # Match live.main: the root filters routine OCR, but the handler
            # must accept INFO propagated from the live logger on Python 3.14.
            logging.getLogger().setLevel(logging.WARNING)
            for i in (1, 2):
                live.collect_round(d, dict(auto_layout=True, settle=1), self.box, i)
        output.assert_not_called()
        write_image.assert_not_called()
        self.assertEqual([(r.name, r.levelno) for r in logs.records], [(live.log.name, logging.INFO)] * 2)
        self.assertIn("第 2 轮", logs.output[-1])
        self.assertEqual([c.args[2] for c in select.call_args_list], list(AIRPORTS)*2)
        self.assertEqual((self.box.added, self.box.duplicates, self.box.backlog()), (23, 23, 23))

    @patch("collector.live.time.sleep")
    @patch("collector.live.stable")
    @patch("collector.live.layout")
    def test_reopen_window_after_resize(self, layout, stable, sleep):
        from collector.desktop import Desktop
        d = Desktop.__new__(Desktop)
        d.title, d.window, d.root = "微信", 100, 1
        d.scan_size = (500, 700)
        props = {b"_NET_ACTIVE_WINDOW": 200, b"_NET_WM_NAME": "微信",
                 b"WM_CLASS": "WeChatAppEx"}
        d.property = lambda win, key: props[key]
        d.display = None
        def geometry(display, win, root, x, y, width, height, *args):
            width._obj.value, height._obj.value = 680, 640
            return True
        d.geometry, d.translate = geometry, Mock(return_value=True)
        with self.assertRaisesRegex(RuntimeError, "失去焦点"):
            d.bounds()
        self.assertFalse(live.ready_page(d))
        self.assertEqual((d.window, d.scan_size), (200, (680, 640)))
        stable.assert_called_once_with(d, (0, 0, 680, 640))
        layout.assert_called_once()
        d.scan_size = (680, 630)
        with self.assertRaisesRegex(RuntimeError, "尺寸改变"):
            d.move([10, 10])

    def test_fixed_coordinates_still_require_original_size(self):
        from collector.scan import cycle
        d = Mock()
        d.bounds.return_value = (0, 0, 680, 640)
        cfg = dict(window_size=[500, 700], airports={})
        with self.assertRaisesRegex(RuntimeError, "窗口尺寸"):
            cycle(d, cfg, self.box)
        with patch("collector.scan.reset_detail"):
            self.assertEqual(cycle(d, dict(cfg, auto_layout=True), self.box), {})

    @patch("collector.live.time.monotonic", side_effect=[10, 14, 70])
    def test_delivery_warning_rate_limit(self, clock):
        throttle = live.DeliveryWarnings()
        warning = Mock(module="delivery", levelno=logging.WARNING)
        self.assertTrue(throttle.filter(warning))
        self.assertFalse(throttle.filter(warning))
        self.assertTrue(throttle.filter(Mock(module="scan", levelno=logging.WARNING)))
        self.assertTrue(throttle.filter(warning))
