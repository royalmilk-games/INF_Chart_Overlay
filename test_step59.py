import unittest
from unittest.mock import patch, Mock
from PIL import Image, ImageDraw, ImageFont
import numpy as np
import select_recognizer as sr
from recog_bridge import SpRecognitionBridge, RecogSnapshot


def sample(name, intensity=85, color=(85, 0, 0)):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[519:561, 1235:1307][sr.reference("levels", 12) > 127] = color
    title = Image.new("RGB", (504, 42), (12, 18, 23))
    ImageDraw.Draw(title).text((12, 2), name, font=ImageFont.truetype("arialbd.ttf", 28),
                                fill=(intensity,)*3, stroke_width=2, stroke_fill="black")
    frame[519:561, 1309:1813] = np.asarray(title)
    return frame


class Step59(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sr, "playmode", return_value="SP"))

    def test_real_local_ocr(self):
        for name in ("DAY DREAM", "Despair of ELFERIA", "Do it!! Do it!!", "Do What You Want"):
            with self.subTest(name=name), patch.object(sr, "log_hold"), patch.object(
                    sr, "windows_ocr", wraps=sr.windows_ocr) as ocr:
                bright = name == "Do What You Want"
                frame = sample(name, 220 if bright else 85, (255 if bright else 85, 0, 0))
                result = sr.recognize_select_image(frame)
                self.assertEqual(result["songname"], name, result)
                self.assertEqual(result["level"], 12)
                ocr.assert_called_once()
                self.assertEqual(ocr.call_args.args[0].ndim, 3 if bright else 2)

    def test_rejected_then_dim(self):
        frame = sample("DAY DREAM")
        frame[530:538, 1500:1508] = 255
        with patch.object(sr, "log_hold"), patch.object(sr, "windows_ocr", side_effect=[
                {"ja":"", "en-US":"架空検証用誤読文字列零壱弐参肆伍陸漆捌玖"}, {"ja":"", "en-US":"DAY DREAM"}]) as ocr:
            self.assertEqual(sr.recognize_select_image(frame)["songname"], "DAY DREAM")
            self.assertEqual(ocr.call_count, 2)

    def test_badges(self):
        for color, diff in [((85, 0, 0), "ANOTHER"), ((85, 85, 0), "HYPER"),
                            ((0, 60, 85), "NORMAL"), ((85, 0, 85), "LEGGENDARIA"),
                            ((65, 85, 65), "BEGINNER")]:
            with self.subTest(diff=diff), patch.object(sr, "log_hold"), patch.object(
                    sr, "ocr_title", return_value=("DAY DREAM", 1., 1.)):
                r = sr.recognize_select_image(sample("DAY DREAM", color=color))
                self.assertEqual((r["difficulty"], r["level"]), (diff, 12))
        frame = sample("DAY DREAM")
        frame[519:561, 1235:1307] = (85, 0, 0)
        with patch.object(sr, "ocr_title", return_value=("DAY DREAM", 1., 1.)):
            r = sr.recognize_select_image(frame)
            self.assertIsNone(r["difficulty"])
            self.assertIsNone(r["level"])

    def test_dim_motion_cache(self):
        frame = sample("DAY DREAM")
        b = SpRecognitionBridge()
        b.poll = Mock(return_value=(RecogSnapshot("SP", "ANOTHER", 12, "DAY DREAM", True), True))
        for i in range(10):
            frame[520, 1350] = i
            self.assertFalse(b.poll_changed(frame)[0].selecting)
        b.poll.assert_called_once()
        self.assertTrue(b.poll_changed(sample("Despair of ELFERIA"))[0].selecting)
