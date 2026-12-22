import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path

import numpy as np
from PyQt6.QtWidgets import QApplication
from overlay_app import ChartOverlayWindow
from recog_bridge import RecogSnapshot, SpRecognitionBridge
from select_recognizer import title_ink


class Step56(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_fixed_header(self):
        with TemporaryDirectory() as tmp:
            w = ChartOverlayWindow(Path(tmp))
            try:
                w.recog_timer.stop()
                w.fetch_display.stop()
                w.fetch_enabled = True
                w.show()
                w._show_selecting()
                self.app.processEvents()
                geom = w.wait_title.geometry()
                timer = w.countdown.geometry()
                self.assertGreaterEqual(timer.width(), 68)
                self.assertGreater(timer.left(), geom.right())
                for label, sample in ((w.wait_title, "SELECTING..."), (w.countdown, "00.0sec")):
                    self.assertLessEqual(label.fontMetrics().horizontalAdvance(sample), label.width())
                w.selecting = False
                for seconds in (None, 2.9, 0.6, 0.0, None):
                    with patch.object(w.fetcher, "display_state",
                                      return_value=("待機中（滞在待ち）: Sigmund", seconds)):
                        w._sync_fetch_display()
                        self.app.processEvents()
                    self.assertIs(w.title_stack.currentWidget(), w.wait_title)
                    self.assertEqual(w.wait_title.text(), "SELECTING...")
                    self.assertEqual(w.wait_title.geometry(), geom)
                    self.assertEqual(w.countdown.geometry(), timer)
                    self.assertFalse(w.countdown.isHidden())
                    self.assertEqual(w.countdown.text(), "" if not seconds else f"{seconds:.1f}sec")
            finally:
                w.close()

    @patch("recog_bridge.monotonic")
    def test_settle_despite_noise(self, clock):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        bridge = SpRecognitionBridge()
        a = RecogSnapshot("SP", "ANOTHER", 12, "Verflucht", True)
        b = RecogSnapshot("SP", "LEGGENDARIA", 12, "Sigmund", True)
        bridge.poll = Mock(side_effect=[(a, True), (b, True), (b, False)])
        reset = Mock()
        clock.return_value = 0
        frame[530:548, 1330:1410:4] = 200
        bridge.poll_changed(frame, reset)
        frame[530:548, 1330:1410:4] = 0
        frame[530:548, 1332:1412:4] = (180, 104, 225)
        self.assertTrue(bridge.poll_changed(frame, reset)[0].selecting)
        for i in range(1, 16):
            clock.return_value = i / 10
            frame[515:518, 1250:1800] = i * 15
            frame[530:548, 1332:1412:4, 1] = 104 + i
            frame[534, 1430 + i] = 200
            self.assertEqual(bridge.poll_changed(frame, reset)[0], b)
            self.assertEqual(bridge.poll.call_count, 2 if i < 5 else 3)
        reset.assert_called_once()

    @patch("recog_bridge.monotonic")
    def test_noise_preserves_countdown(self, clock):
        from chart_resolver import ChartData
        with TemporaryDirectory() as tmp:
            w = ChartOverlayWindow(Path(tmp))
            try:
                w.recog_timer.stop()
                w.fetch_display.stop()
                w.fetch_enabled = True
                w.fetcher.clock = clock
                w.fetcher.debounce = 0.6
                w.fetcher.fetch_fn = Mock(side_effect=AssertionError("offline"))
                frame = np.zeros((1080, 1920, 3), np.uint8)
                frame[530:548, 1330:1410:4] = 180
                w.frame_provider = lambda: frame
                w.bridge = SpRecognitionBridge()
                song = RecogSnapshot("SP", "ANOTHER", 12, "Verflucht", True)
                w.bridge.poll = Mock(return_value=(song, True))
                w.resolver.resolve = Mock(return_value=ChartData("Verflucht", difficulty="ANOTHER", level=12))
                data = Path(tmp) / "data"
                data.mkdir(exist_ok=True)
                (data / "textage_index.json").write_text('{"verflucht":{"tag":"v","version_dir":"21"}}')
                clock.return_value = 0
                w._refresh_song()
                w.fetcher.worker.join(3)
                target = w.fetcher.pending
                for i in range(1, 6):
                    clock.return_value = i / 10
                    frame[530:548, 1330:1410:4] = 180 + i
                    frame[540, 1600+i] = 200
                    w._refresh_song()
                    self.assertIs(w.fetcher.pending, target)
                    self.assertEqual(w.countdown.text(), f"0.{6-i}sec")
                w.fetcher.fetch_fn.assert_not_called()
                w.bridge.poll.assert_called_once()
            finally:
                w.close()

    def test_tinted_ink(self):
        for bg, fg in [((75, 10, 25), (202, 102, 98)),
                       ((55, 25, 88), (180, 106, 220))]:
            title = np.full((42, 504, 3), bg, np.uint8)
            title[10:32, 20:150:5] = fg
            ink = title_ink(title)
            self.assertTrue(ink[10:32, 20:150:5].all())
            self.assertFalse(ink[:, 160:].any())
