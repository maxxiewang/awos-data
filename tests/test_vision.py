from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from collector.vision import crop_label, learn, locate, select


def screen(rows):
    gray = np.full((500, 640), 255, np.uint8)
    for y, code in rows:
        cv2.putText(gray, f"Airport ({code})", (20, y), cv2.FONT_HERSHEY_SIMPLEX,
                    .8, 10, 2, cv2.LINE_AA)
    return gray


class VisionTest(TestCase):
    def setUp(self):
        self.initial = screen([(120, "ZSPD"), (350, "ZUUU")])
        self.label = crop_label(self.initial, [160, 342])
        self.desktop = Mock()
        self.desktop.confirm_keys.return_value = (False, False)
        self.desktop.bounds.return_value = (0, 0, 640, 500)
        with patch("collector.vision.stable", return_value=self.initial), patch("time.sleep"):
            encoded, _ = learn(self.desktop, self.desktop.bounds(), [160, 342])
        self.config = dict(airport_button=[580, 50], settle=1,
                           airport_templates={"ZUUU": encoded})

    def test_reordered(self):
        moved = screen([(100, "ZUUU"), (200, "ZSPD")])
        self.assertLess(abs(locate(moved, self.label)[1]-92), 5)
        self.assertIsNone(locate(screen([(100, "ZSPD")]), self.label))

    def test_ambiguous(self):
        with self.assertRaises(RuntimeError):
            locate(screen([(80,"ZUUU"), (310,"ZUUU")]), self.label)

    def test_empty(self):
        with self.assertRaises(ValueError):
            crop_label(screen([]), [100, 100])

    @patch("collector.vision.time.sleep")
    @patch("collector.vision.stable")
    def test_scroll_and_confirm(self, stable, sleep):
        visible = screen([(215, "ZUUU")])
        stable.side_effect = [screen([(100, "ZSPD")]), self.initial, visible, visible, visible]
        select(self.desktop, self.config, "ZUUU")
        self.desktop.scroll.assert_called_once_with(1)
        self.assertEqual(self.desktop.click.call_count, 2)
        self.assertLess(abs(self.desktop.click.call_args.args[0][1]-207), 5)

    @patch("collector.vision.time.sleep")
    @patch("collector.vision.stable")
    def test_bottom_no_click(self, stable, sleep):
        stable.return_value = screen([(220, "ZSPD")])
        with self.assertRaisesRegex(RuntimeError, "未找到"):
            select(self.desktop, self.config, "ZUUU")
        self.desktop.click.assert_called_once_with(self.config["airport_button"])


class WindowEdgeTest(TestCase):
    def setUp(self):
        self.d = Mock()
        self.d.tk.winfo_screenwidth.return_value = 1366
        self.d.tk.winfo_screenheight.return_value = 768

    @patch("collector.vision.ImageGrab.grab")
    def test_clip_preserves_client_coordinates(self, grab):
        from collector.vision import frame
        from PIL import Image
        for geometry, bbox in [((-6, -4, 650, 780), (0, 0, 644, 768)),
                               ((720, 15, 650, 760), (720, 15, 1366, 768))]:
            self.d.bounds.return_value = geometry
            l, t, r, b = bbox
            image = Image.new("L", (r-l, b-t), 90)
            image.putpixel((100, 70), 240)
            grab.return_value = image
            gray = frame(self.d, geometry)
            grab.assert_called_with(bbox=bbox, xdisplay="")
            self.assertEqual(gray.shape, (geometry[3], geometry[2]))
            self.assertEqual(gray[70+t-geometry[1], 100+l-geometry[0]], 240)
            self.assertEqual(gray[70, 0], 90)

    @patch("collector.vision.ImageGrab.grab")
    def test_large_overflow_pauses(self, grab):
        from collector.vision import frame
        self.d.bounds.return_value = (-100, 0, 650, 768)
        with self.assertRaisesRegex(RuntimeError, "1366×768"):
            frame(self.d, self.d.bounds())
        grab.assert_not_called()

    def test_reject_invisible_pointer(self):
        from collector.desktop import Desktop
        self.d.bounds.return_value = (-6, 0, 650, 768)
        with self.assertRaisesRegex(RuntimeError, "超出屏幕"):
            Desktop.move(self.d, [2, 100])
        self.d.motion.assert_not_called()
