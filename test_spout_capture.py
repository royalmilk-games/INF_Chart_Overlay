import unittest
from unittest.mock import patch
from pathlib import Path
import numpy as np
from overlay_app import capture_provider, capture_informations
from spout_capture import SpoutCapture


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.source = SpoutCapture()
        self.addCleanup(self.source.close)
        self.r = self.enterContext(patch("SpoutGL.SpoutReceiver")).return_value
        self.r.getSenderWidth.return_value = 1920
        self.r.getSenderHeight.return_value = 1080
        self.r.isUpdated.return_value = False
        self.r.receiveImage.return_value = True

    def test_rgb(self):
        def fill(buf, fmt, invert, index):
            if buf is not None:
                buf[:4] = bytes([1, 2, 3, 255])
            return True
        self.r.receiveImage.side_effect = fill
        self.assertIsNone(self.source())
        frame = self.source()
        self.assertEqual(frame.shape, (1080, 1920, 3))
        self.assertEqual(frame.dtype, np.uint8)
        self.assertTrue(frame.flags.c_contiguous)
        self.assertEqual(frame[0, 0].tolist(), [1, 2, 3])
        self.assertFalse(frame[-1].any())
        self.r.setReceiverName.assert_called_once_with("Spout_OBS_Filter")

    def test_size(self):
        self.r.getSenderHeight.return_value = 720
        self.assertIsNone(self.source())
        self.assertIn("1920x720", self.source.status)
        self.r.releaseReceiver.assert_called_once()

    def test_wait(self):
        self.r.receiveImage.return_value = False
        self.assertEqual(self.source.read(), (None, self.source.waiting))
        self.assertIsNone(self.source())
        self.r.receiveImage.assert_called_once()

    def test_reconnect(self):
        self.r.receiveImage.side_effect = [RuntimeError(), True, True]
        self.assertIsNone(self.source())
        self.assertIn("RuntimeError", self.source.status)
        self.source.retry = 0
        self.assertIsNone(self.source())
        self.assertIsNotNone(self.source())
        self.source.close()
        self.r.closeOpenGL.assert_called()

    def test_bitblt(self):
        with patch("overlay_app.load_config", return_value={"capture":{"mode":"bitblt"}}):
            self.assertIs(capture_provider(Path(), ["--capture"]), capture_informations)

    def test_config(self):
        with patch("overlay_app.load_config", return_value={"capture":{"spout_sender":"mock"}}):
            self.assertEqual(capture_provider(Path(), ["--capture"]).sender, "mock")
