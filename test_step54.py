import unittest
from unittest.mock import Mock
from pathlib import Path
import numpy as np
from PIL import Image
from recog_bridge import RecogSnapshot, SpRecognitionBridge
from select_recognizer import ocr_title


class Step54(unittest.TestCase):
    def test_animation_and_scroll(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        bridge = SpRecognitionBridge()
        song = RecogSnapshot("SP", "ANOTHER", 12, "A", True)
        bridge.poll = Mock(return_value=(song, True))
        moving = Mock()
        frame[525:545, 1350:1380] = 210
        for i in range(10):
            frame[515:518, 1215:1850] = i * 25
            frame[530, 1400] = i
            frame[525:545, 1500:1550] = i * 8
            self.assertEqual(bridge.poll_changed(frame, moving)[0], song)
        moving.assert_not_called()
        self.assertEqual(bridge.poll.call_count, 1)
        frame[525:545, 1350:1380] = 0
        self.assertTrue(bridge.poll_changed(frame, moving)[0].selecting)
        moving.assert_called_once()

    def test_saved_crop(self):
        path = Path("dist/INF_Chart_Overlay/data/debug_ocr_hold.png")
        if not path.exists():
            self.skipTest("No local hold sample")
        with Image.open(path) as image:
            title = np.array(image.convert("RGB"))
        import hashlib
        if hashlib.sha256(path.read_bytes()).hexdigest() != "1a60261b273a0b55870acd317a9035ab88c281de5f19d75ef11473097eb24c58":
            self.skipTest("Different hold sample")
        name, score, gap = ocr_title(title, difficulty="ANOTHER", level=12)
        self.assertEqual(name, "水鏡の異界")
