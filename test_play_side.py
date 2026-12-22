import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from overlay_app import QApplication, ChartOverlayWindow, SidePanel, load_config


class SideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "config.json"

    def test_defaults(self):
        self.assertEqual(load_config(self.root)["play_side"], "1P")
        for bad in ("3P", None, [], 2):
            self.path.write_text(json.dumps({"play_side": bad}))
            self.assertEqual(load_config(self.root)["play_side"], "1P")

    def test_switch(self):
        cfg = {"extra": {"preserve": [1, "日本語"]}}
        self.path.write_text(json.dumps(cfg))
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        panel = SidePanel(w)
        self.addCleanup(panel.close)
        w.show()
        panel.show()
        g = w.lane_graph
        g.set_counts(dict(scratch=44, k1=210, k2=120, k3=210, k4=124, k5=195, k6=153, k7=204))
        w.item_body.hide()
        g.show()
        self.app.processEvents()
        first = g.display_lanes()
        self.assertEqual([x[0] for x in first], list("S1234567"))
        self.assertEqual([x[1] for x in first], [44,210,120,210,124,195,153,204])
        self.assertEqual([x[2] for x in first], ["#FF727D"] + ["#D2F7FF","#529EFF"]*3 + ["#D2F7FF"])
        for side in ("1P", "2P", "2P", "1P", "2P"):
            panel.buttons[side].click()
            self.app.processEvents()
            self.assertEqual([k for k,b in panel.buttons.items() if b.isChecked()], [side])
            self.assertIs(g.parentWidget(), w.lane_frames[side])
            other_frame = w.lane_frames["2P" if side == "1P" else "1P"]
            self.assertEqual(other_frame.layout().count(), 0)
            self.assertTrue(other_frame.isVisible())
            self.assertEqual(other_frame.grab().toImage().pixelColor(10, 10).name(), "#101522")
            expected = first if side == "1P" else first[::-1]
            self.assertEqual(g.display_lanes(), expected)
            image = g.grab().toImage()
            for i, (_, _, color) in enumerate(expected):
                x = (2*i+1)*image.width()//16
                self.assertEqual(image.pixelColor(x, image.height()-21).name().upper(), color)
            self.assertEqual((w.width(), w.height()), (700, 250))
        self.assertEqual(json.loads(self.path.read_text("utf-8")), dict(cfg, play_side="2P"))
        other = ChartOverlayWindow(self.root)
        self.addCleanup(other.close)
        self.assertEqual(other.lane_graph.play_side, "2P")
        self.path.write_text("{")
        panel.buttons["1P"].click()
        self.assertTrue(panel.buttons["2P"].isChecked())
        self.assertEqual(self.path.read_text(), "{")
        self.assertTrue(panel.error.isVisible())


if __name__ == "__main__":
    unittest.main(verbosity=2)
