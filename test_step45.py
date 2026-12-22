import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np
from overlay_app import QApplication, ChartOverlayWindow
from recog_bridge import RecogSnapshot, SpRecognitionBridge
from select_recognizer import ocr_title
from spout_capture import SpoutCapture
from textage_auto_fetcher import lookup_key, matches_title, normalize


class Step45(unittest.TestCase):
    @patch("select_recognizer.windows_ocr", return_value={"ja": "x", "en-US": "x"})
    @patch("select_recognizer.catalog", return_value={})
    def test_ocr(self, catalog, ocr):
        for best, second, ok in [(0.6897, 0.4375, True), (0.70, 0.65, True),
                                  (0.60, 0.45, True), (0.5999, 0.1, False),
                                  (0.69, 0.541, False), (0.8, 0.751, False)]:
            with self.subTest(best=best, second=second), patch("select_recognizer.rank",
                    return_value=[(best, "A"), (second, "B")]):
                self.assertEqual(ocr_title(None)[0], "A" if ok else None)

    def test_aliases(self):
        index = json.loads((Path(__file__).parent / "data/textage_index.json").read_bytes())
        for game, actual, tag in [("BLOSSOM", "BLO§OM", "blossom"),
                                  ("表裏一体！？怪盗いいんちょの悩み", "表裏一体!?怪盗いいんちょの悩み♥", "_hyouri")]:
            key = normalize(game)
            self.assertEqual(index[key]["tag"], tag)
            self.assertTrue(matches_title(actual, key, index))
            page = {normalize(actual): index[key]}
            self.assertEqual(page[lookup_key(game, page)]["tag"], tag)
        for name in ("ＢＬＯＳＯＭ", "blo ・ §〜 OM♡☆★♪†"):
            self.assertEqual(index[lookup_key(name, index)]["tag"], "blossom")
        self.assertEqual(index[lookup_key("GRID KNIGHT", index)]["tag"], "gknightt")
        dagger_only = {"grid knight†": index["grid knight†"]}
        self.assertNotIn(lookup_key("GRID KNIGHT", dagger_only), dagger_only)

    @patch("recog_bridge.monotonic")
    def test_fast_and_slow(self, clock):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        b = SpRecognitionBridge()
        b.poll = Mock(return_value=(RecogSnapshot("SP", "NORMAL", 3, "A", True), False))
        clock.return_value = 0
        b.poll_changed(frame)
        for i in range(1, 5):
            clock.return_value = i / 10
            frame[530, 1400] = i
            b.poll_changed(frame)
        clock.return_value = 0.5
        b.poll_changed(frame)
        self.assertEqual(b.poll.call_count, 5)
        clock.return_value = 0.6
        b.poll_changed(frame)
        b.poll_changed(frame)
        self.assertEqual(b.poll.call_count, 6)
        for i in (1, 2):
            frame[155, 50] = i
            clock.return_value = i
            b.poll_changed(frame)
            clock.return_value = i + 0.4
            b.poll_changed(frame)
            b.poll_changed(frame)
            self.assertEqual(b.poll.call_count, 6 + 2*i)
        b.invalidate()
        b.poll_changed(frame)
        self.assertEqual(b.poll.call_count, 11)

    @patch.object(ChartOverlayWindow, "_maintain_topmost")
    def test_minimized_spout(self, top):
        app = QApplication.instance() or QApplication([])
        user, windows = Mock(), Mock()
        user.EnumWindows.side_effect = lambda visit, arg: visit(111, arg)
        windows.get_filename.return_value = "bm2dx.exe"
        user.IsIconic.return_value = False
        user.IsWindowVisible.return_value = True
        source = Mock(spec=SpoutCapture, return_value=None)
        source.status = "Spout"
        with TemporaryDirectory() as tmp, patch.dict("sys.modules", windows=windows), \
                patch("ctypes.WinDLL", return_value=user):
            w = ChartOverlayWindow(Path(tmp), source, capture_mode=True)
            try:
                source.return_value = object()
                st = RecogSnapshot("SP", "NORMAL", 3, "A", True)
                w.bridge = Mock()
                w.bridge.poll.return_value = (st, False)
                for flag, hidden in ((user.IsIconic, True), (user.IsWindowVisible, False)):
                    w._refresh_song()
                    self.assertTrue(w.isVisible())
                    w._busy = True
                    flag.return_value = hidden
                    w.window_guard.timeout.emit()
                    self.assertFalse(w.isVisible())
                    w._received((st, True), "Spout")
                    w._refresh_song()
                    self.assertFalse(w.isVisible())
                    flag.return_value = not hidden
                self.assertTrue(w.bridge.invalidate.called)
            finally:
                w.close()
