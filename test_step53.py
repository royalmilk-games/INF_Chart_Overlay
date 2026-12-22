import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from overlay_app import QApplication, ChartOverlayWindow, SidePanel
from chart_resolver import ChartData


class SelectingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.frame = np.zeros((1080, 1920, 3), np.uint8)
        self.w = w = ChartOverlayWindow(Path(tmp.name))
        self.addCleanup(w.close)
        w.recog_timer.stop()
        w.frame_provider = lambda: self.frame
        self.panel = SidePanel(w)
        self.addCleanup(self.panel.close)
        self.recognize = self.enterContext(patch("select_recognizer.recognize_select_image"))
        self.recognize.return_value = self.song("A")
        self.old = ChartData("A", difficulty="ANOTHER", level=12, total_notes=42,
                             density=[1, 2], cpi={key: 10 for key in w.cpi_rows},
                             lane_counts=dict.fromkeys(["scratch"] + [f"k{i}" for i in range(1, 8)], 2))
        self.new = ChartData("B", difficulty="ANOTHER", level=12, density=[3, 4])
        w.resolver.resolve = Mock(side_effect=lambda name, *_: {"A": self.old, "B": self.new}[name])
        w._refresh_song()
        self.assertEqual(w.title_label.text(), "A")
        self.assertTrue(w.lane_graph.values and w.density_graph.values)
        self.assertFalse(w.cpi_panel.isHidden())

    @staticmethod
    def song(title):
        return dict(songname=title, is_sp=True, playmode="SP", difficulty="ANOTHER", level=12)

    def move(self):
        self.frame[530:544, 1400:1410] ^= 255
        self.w._refresh_song()

    def test_scroll_clears_before_ocr(self):
        w = self.w
        seen = []

        def recognize(frame):
            seen.append(w.title_stack.currentWidget().text())
            return self.song(None)

        self.recognize.side_effect = recognize
        for _ in range(3):
            self.move()
            self.assertEqual(self.panel.song.text(), "選曲中...")
            self.assertEqual(w.diff_label.text(), "SEARCHING CHART...")
            self.assertFalse(w.lane_graph.values or w.density_graph.values)
            self.assertEqual(w.total_label.text(), "---")
            self.assertTrue(w.cpi_panel.isHidden())
            self.assertTrue(all(label.text() == "---" for _, label in w.cpi_rows.values()))
            self.assertEqual(w.item_body.text(), "---")
        self.assertEqual(seen, ["SELECTING..."] * 3)
        w._reload_chart("A")
        self.assertEqual(w.title_stack.currentWidget().text(), "SELECTING...")

    def test_no_flicker(self):
        with patch.object(self.w, "_show_selecting") as selecting:
            for _ in range(12):
                self.frame[0, 0] += 1
                self.w._refresh_song()
            selecting.assert_not_called()
        self.recognize.assert_called_once()
        self.assertIs(self.w.chart, self.old)

    def test_cached_on_first_stationary_frame(self):
        self.recognize.return_value = self.song("B")
        self.move()
        self.assertTrue(self.w.selecting)
        self.w._refresh_song()
        self.assertEqual(self.recognize.call_count, 2)
        self.assertFalse(self.w.selecting)
        self.assertEqual(self.w.title_label.text(), "B")
        self.assertIn("B (SP", self.panel.song.text())
        self.assertEqual(self.w.density_graph.values, (3, 4))
        self.assertFalse(self.w.lane_graph.values)

    def test_stale_ocr_then_fetch(self):
        self.move()  # Moving row still recognized as A.
        self.assertTrue(self.w.selecting)
        self.new = ChartData("B", difficulty="ANOTHER", level=12)
        self.recognize.return_value = self.song("B")
        self.w.fetch_enabled = True
        with patch.object(self.w.fetcher, "request", return_value=None) as request:
            self.w._refresh_song()
            request.assert_called_once_with("B", "ANOTHER", enabled=True)
        self.w._reload_chart("A")
        self.assertEqual(self.w.title_label.text(), "B")
        self.assertFalse(self.w.density_graph.values or self.w.lane_graph.values)
