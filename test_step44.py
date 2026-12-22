import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np
from import_textage_html import extract_all, write_db
from overlay_app import QApplication, ChartOverlayWindow, SidePanel
from recog_bridge import RecogSnapshot, SpRecognitionBridge, normalize_difficulty
import select_recognizer as sr


class Step44(unittest.TestCase):
    def test_retry_and_settle(self):
        b = SpRecognitionBridge()
        image = np.zeros((1080, 1920, 3), np.uint8)
        ok = RecogSnapshot("SP", "NORMAL", 3, "GIGANT", True)
        b.poll = Mock(side_effect=[(RecogSnapshot("SP", "HYPER", 11, "EMERALDAS", True), True),
                                   (RecogSnapshot("SP", is_sp=True), False),
                                   (ok, True), (ok, False)])
        b.poll_changed(image)
        image[525, 1330] = 50
        self.assertIsNone(b.poll_changed(image)[0].songname)
        self.assertEqual(b.poll_changed(image), (ok, True))
        for _ in range(5):
            self.assertEqual(b.poll_changed(image), (ok, False))
        self.assertEqual(b.poll.call_count, 4)

    def test_green_short_ocr(self):
        self.assertEqual(normalize_difficulty("B"), "BEGINNER")
        for rgb, name in [((0, 255, 0), "BEGINNER"), ((0, 180, 255), "NORMAL"),
                          ((255, 255, 0), "HYPER"), ((255, 0, 0), "ANOTHER"),
                          ((255, 0, 255), "LEGGENDARIA")]:
            masks = sr.color_masks(np.full((42, 72, 3), rgb, np.uint8))
            self.assertEqual([k for k, m in masks.items() if m.any()], [name])
        img = np.zeros((1080, 1920, 3), np.uint8)
        img[525:550, 1250:1280] = (0, 255, 0)
        img[530:545, 1340:1400] = 255
        with TemporaryDirectory() as tmp, patch.object(sr, "ROOT", Path(tmp)), \
                patch.object(sr, "playmode", return_value="SP"), \
                patch.object(sr, "match_level", return_value=(2, 1., 1.)), \
                patch.object(sr, "windows_ocr", return_value={"ja":"xyz", "en-US":"xyz"}) as ocr, \
                patch.object(sr, "catalog", return_value={"GIGANT":"gigant", "A":"a", "B":"b"}):
            (Path(tmp) / "select_rects_1080p.json").write_bytes(
                (Path(__file__).parent / "select_rects_1080p.json").read_bytes())
            self.assertIsNone(sr.recognize_select_image(img)["songname"])
            data = json.loads((Path(tmp) / "data/debug_ocr_hold.log").read_bytes())
            self.assertEqual((data["difficulty"], data["level"], len(data["candidates"])),
                             ("BEGINNER", 2, 3))
            ocr.return_value = {"ja":"GIGANT", "en-US":"GIGANT"}
            self.assertEqual(sr.recognize_select_image(img)["songname"], "GIGANT")

    @patch("overlay_app.game_window_visible", return_value=True)
    @patch.object(ChartOverlayWindow, "_maintain_topmost")
    @patch("overlay_app.monotonic")
    def test_visibility(self, clock, top, active):
        app = QApplication.instance() or QApplication([])
        clock.return_value = 10
        with TemporaryDirectory() as tmp:
            w = ChartOverlayWindow(Path(tmp), Mock(return_value=None), capture_mode=True)
            panel = SidePanel(w)
            try:
                self.assertFalse(w.isVisible())
                st = RecogSnapshot("SP", "BEGINNER", 2, "Example", True)
                w._apply_observation((st, True), "")
                self.assertTrue(w.isVisible())
                self.assertIn("BEGINNER", w.diff_label.text())
                self.assertIn("BEGINNER", panel.song.text())
                w._apply_observation((RecogSnapshot(), False), "")
                clock.return_value = 10.4
                w._refresh_song()
                self.assertTrue(w.isVisible())
                clock.return_value = 10.8
                w._refresh_song()
                self.assertFalse(w.isVisible())
                w._apply_observation((RecogSnapshot("DP"), False), "")
                self.assertTrue(w.isVisible())
                w.toggle_visibility()
                w._apply_observation((st, False), "")
                self.assertFalse(w.isVisible())
            finally:
                panel.close()
                w.close()

    def test_sparse_nested(self):
        charts = extract_all("""title="Test";bpm=150;measure=2;ln[3]=288;
            if(k){notes=2;sp=[,"01",,"02",];if(l){notes=1;sp=[,sp[1],,];
            if(g){notes=1;sp=[,,sp[1],];}}}""")
        self.assertEqual(charts["HYPER"]["density"], [1, 0, 1])
        self.assertEqual(charts["BEGINNER"]["scratch_density"], [0, 1, 0])
        self.assertEqual(charts["NORMAL"]["bpm_series"], [150.] * 3)
        with TemporaryDirectory() as tmp:
            write_db(charts, Path(tmp) / "db.json")
        with self.assertRaises(ValueError):
            extract_all('title="Test";bpm=150;measure=2;if(k){notes=1;sp=[,"!!"];}' )
