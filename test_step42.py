import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic
import unittest
from unittest.mock import Mock, patch

import numpy as np
from overlay_app import QApplication, ChartOverlayWindow, QTimer
from recog_bridge import RecogSnapshot, SpRecognitionBridge
from spout_capture import SpoutCapture
from import_textage_html import decode_measures, count_bar


class RecognitionTests(unittest.TestCase):
    def test_region_cache(self):
        b = SpRecognitionBridge()
        frame = np.zeros((1080, 1920, 3), np.uint8)
        st = RecogSnapshot("SP", "ANOTHER", 12, "Example", True)
        b.poll = Mock(return_value=(st, True))
        self.assertEqual(b.poll_changed(frame), (st, True))
        frame[0, 0] = 255
        self.assertEqual(b.poll_changed(frame), (st, False))
        b.poll.assert_called_once()
        frame[170, 60] = 1
        b.poll_changed(frame)
        frame[520, 1300] = 2
        b.poll_changed(frame)
        self.assertEqual(b.poll.call_count, 3)

    def test_retry_after_error(self):
        b = SpRecognitionBridge()
        frame = np.zeros((1080, 1920, 3), np.uint8)
        b.poll = Mock(side_effect=[(RecogSnapshot(error="ocr"), False), (RecogSnapshot(), False)])
        b.poll_changed(frame)
        self.assertIsNone(b.poll_changed(frame)[0].error)
        self.assertEqual(b.poll.call_count, 2)

    @patch("overlay_app.game_window_visible", return_value=False)
    def test_async_capture_and_shutdown(self, visible):
        app = QApplication.instance() or QApplication([])
        entered, release, ping = Event(), Event(), Event()
        ids = []
        class Synthetic(SpoutCapture):
            def __call__(self):
                ids.append(get_ident())
                return np.zeros((1080, 1920, 3), np.uint8)

            def close(self):
                ids.append(get_ident())

        def recognize(frame):
            ids.append(get_ident())
            entered.set()
            release.wait(5)
            return RecogSnapshot(playmode="DP"), False

        with TemporaryDirectory() as tmp, patch.object(SpRecognitionBridge, "poll", side_effect=recognize):
            w = ChartOverlayWindow(Path(tmp), Synthetic(), capture_mode=True)
            try:
                w.recog_timer.stop()
                self.assertTrue(entered.wait(4))
                QTimer.singleShot(0, ping.set)
                w._refresh_song()
                app.processEvents()
                self.assertTrue(ping.is_set())
                self.assertEqual(len(ids), 2)
                self.assertNotEqual(ids[0], get_ident())
                release.set()
                deadline = monotonic() + 3
                while w._busy and monotonic() < deadline:
                    app.processEvents()
                self.assertIn("DP", w.capture_status[0])
            finally:
                release.set()
                w.close()
            self.assertFalse(w._worker.is_alive())
            self.assertEqual(ids, [ids[0]] * 3)


class ChartSyntaxTests(unittest.TestCase):
    def test_sparse(self):
        _, rows = decode_measures('sp=[];sp[2]="01";', [], 3)
        self.assertEqual(list(map(sum, rows)), [0, 1, 0])
        _, rows = decode_measures('sp=[,"01"];', [], 3)
        self.assertEqual(list(map(sum, rows)), [1, 0, 0])
        _, rows = decode_measures('sp=[,"01","01"];', [], 1)
        self.assertEqual(list(map(sum, rows)), [1, 1])

    def test_paired_hold(self):
        _, rows = decode_measures("c1[1]=[[17,0,94]];", [], 1)
        self.assertEqual(rows[0], [0, 2, 0, 0, 0, 0, 0, 2])
        self.assertEqual(count_bar("#tHAAAQC"), count_bar("#THAAAQC"))
