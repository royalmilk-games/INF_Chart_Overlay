import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image
import select_recognizer as sr
from overlay_app import QApplication, ChartOverlayWindow
from recog_bridge import RecogSnapshot
from textage_auto_fetcher import lookup_key

ROOT = Path(__file__).resolve().parent


class Step46(unittest.TestCase):
    def test_almagest(self):
        index = json.loads((ROOT / "data/textage_index.json").read_bytes())
        self.assertEqual(index[lookup_key("Almagest", index)]["url"],
                         "https://textage.cc/score/17/almagest.html")
        self.assertEqual(index["almagest(hcn ver.)"]["tag"], "almag_h")

    def test_short_fallback_and_hold(self):
        img = np.zeros((1080, 1920, 3), np.uint8)
        img[525:550, 1250:1280] = (255, 255, 0)
        img[530:545, 1340:1400] = 255
        sr.catalog()
        with TemporaryDirectory() as tmp, patch.object(sr, "ROOT", Path(tmp)), \
                patch.object(sr, "playmode", return_value="SP"), \
                patch.object(sr, "match_level", return_value=(10, 1., 1.)), \
                patch.object(sr, "match", return_value=(None, 0.1, None)) as template, \
                patch.object(sr, "windows_ocr", return_value={"ja":"", "en-US":"Ａ0 - l"}) as ocr:
            (Path(tmp) / "select_rects_1080p.json").write_bytes((ROOT / "select_rects_1080p.json").read_bytes())
            result = sr.recognize_select_image(img)
            template.assert_called_once()
            ocr.assert_called_once()
            self.assertEqual(result["songname"], "AO-1")
            ocr.return_value = {"ja":"", "en-US":""}
            for value in (210, 255):
                img[530:545, 1340:1400] = value
                self.assertIsNone(sr.recognize_select_image(img)["songname"])
                folder = Path(tmp) / "data"
                with Image.open(folder / "debug_ocr_hold.png") as crop:
                    np.testing.assert_array_equal(np.asarray(crop), ocr.call_args.args[0])
                self.assertEqual(len(list(folder.glob("*.png"))), 1)
                self.assertEqual(json.loads((folder / "debug_ocr_hold.log").read_bytes())["level"], 10)

    def test_confusable(self):
        with patch.object(sr, "windows_ocr", return_value={"ja":"華爛漫 F10wer5", "en-US":""}):
            self.assertEqual(sr.ocr_title(None, difficulty="HYPER", level=8)[0], "華爛漫 -Flowers-")
        self.assertEqual(sr.comparison_key(sr.normalize("I l S O")), "1150")

    def test_level_preference_and_gap(self):
        pool = sr.level_candidates("HYPER", 10)
        self.assertIn("AO-1", pool)
        self.assertNotIn("Almagest", pool)
        with patch.object(sr, "catalog", return_value={"AO-1":"ao1", "Almagest":"aol"}), \
                patch.object(sr, "windows_ocr", return_value={"ja":"A0I", "en-US":""}):
            self.assertIsNone(sr.ocr_title(None, difficulty="HYPER")[0])
            self.assertEqual(sr.ocr_title(None, difficulty="HYPER", level=10)[0], "AO-1")

    def test_immediate_render(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data/song_db.json").write_text(json.dumps({"A":{"SP":{"NORMAL":{
                "density":[2, 3], "total_notes":5}}}}))
            w = ChartOverlayWindow(root)
            try:
                w.fetch_enabled = True
                w.fetcher.request = Mock()
                w.bridge.poll = Mock(return_value=(RecogSnapshot("SP", "NORMAL", 7, "A", True), True))
                w._refresh_song()
                self.assertEqual(list(w.density_graph.values), [2,3])
                w.fetcher.request.assert_not_called()
            finally:
                w.close()
