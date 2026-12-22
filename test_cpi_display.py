import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from chart_resolver import ChartResolver
from overlay_app import QApplication, ChartOverlayWindow, Qt


class CpiDisplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "data").mkdir()
        self.path = self.root / "data/cpi_cache.json"
        self.values = dict(easy=1.25, normal=2, hard=3, exhard=4, fc=5)
        charts = {"NORMAL": 6, "HYPER": 10, "ANOTHER": 12}
        self.path.write_text(json.dumps({" ａ ": {"SP": {d: self.values for d in charts}}}), "utf8")
        db = {"A": {"SP": {d: {"level": n, "clear_rate": {"hard": 50}}
                           for d, n in charts.items()}}}
        (self.root / "data/song_db.json").write_text(json.dumps(db), "utf8")

    def test_guard(self):
        r = ChartResolver(self.root)
        self.assertEqual(r.resolve("A", "SP", "ANOTHER").cpi, self.values)
        for diff in ("NORMAL", "HYPER"):
            self.assertIsNone(r.resolve("A", "SP", diff).cpi)
        self.assertIsNone(r.resolve("A", "SP", "ANOTHER", 11).cpi)
        self.assertIsNone(r.resolve("A", "DP", "ANOTHER", 12).cpi)
        self.assertIsNone(r.resolve("B", "SP", "ANOTHER", 12).cpi)

    def test_optional(self):
        self.path.unlink()
        for raw in (None, "{", "[]"):
            if raw:
                self.path.write_text(raw, "utf8")
            self.assertIsNone(ChartResolver(self.root).resolve("A", "SP", "ANOTHER").cpi)

    def test_rows(self):
        self.path.write_text(json.dumps({"A": {"ANOTHER": dict(self.values, hard=None, fc="N/A")}}), "utf8")
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.loop_enabled = True
        w.selected_items = ["clear_rate", "score_class"]
        w.chart = w.resolver.resolve("A", "SP", "ANOTHER")
        w._refresh_panel()
        w.show()
        self.app.processEvents()
        self.assertTrue(w.cpi_panel.isVisible())
        self.assertEqual((w.width(), w.height()), (700, 250))
        image = w.cpi_panel.grab().toImage()
        self.assertFalse(image.isNull())
        rows = sorted(w.cpi_rows.values(), key=lambda pair: pair[0].y())
        self.assertEqual([n.text() for n, v in rows], "EASY NORMAL HARD EXHARD FC".split())
        self.assertEqual([v.text() for n, v in rows], ["1.25", "2.00", "---", "4.00", "N/A"])
        for (name, value), color in zip(rows, ("#4ce87a", "#4db8ff", "#ff5555", "#ffd24d", "#e070ff")):
            self.assertTrue(value.alignment() & Qt.AlignmentFlag.AlignRight)
            for label in (name, value):
                self.assertEqual(label.palette().windowText().color().name(), color)
        w._next_item()
        self.assertFalse(w.cpi_panel.isVisible())
        w.chart = w.resolver.resolve("A", "SP", "NORMAL")
        w._next_item()
        self.assertFalse(w.cpi_panel.isVisible())
        self.assertTrue(w.item_body.isVisible())
        self.assertIn("HARD: 50%", w.item_body.text())


if __name__ == "__main__":
    unittest.main()
