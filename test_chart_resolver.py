import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from pathlib import Path
import unittest
import json
from tempfile import TemporaryDirectory
from import_keyinfo import merge_chart, parse_keyinfo_text
from unittest.mock import Mock, patch

from chart_resolver import ChartResolver
from recog_bridge import RecogSnapshot
from overlay_app import QApplication, ChartOverlayWindow, Qt, panel_text

ROOT = Path(__file__).resolve().parent


class ChartTests(unittest.TestCase):
    def test_keyinfo(self):
        text = """S ... 44 (3.49%)
1 ... 210 (16.67%)
2 ... 120 (9.52%)
3 ... 210 (16.67%)
4 ... 124 (9.84%)
5 ... 195 (15.48%)
6 ... 153 (12.14%)
7 ... 204 (16.19%)
[TOTAL] 1260 (100%)"""
        parsed = parse_keyinfo_text(text)
        lanes = dict(scratch=44, k1=210, k2=120, k3=210, k4=124, k5=195, k6=153, k7=204)
        self.assertEqual(parsed, dict(total_notes=1260, scratch_notes=44, lane_counts=lanes))
        self.assertEqual(sum(lanes.values()), 1260)
        c = ChartResolver(ROOT).resolve("A", "SP", "ANOTHER")
        self.assertEqual((c.bpm, c.total_notes, c.scratch_notes, c.lane_counts),
                         ("93~191", 1260, 44, lanes))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "db.json"
            path.write_text('{"A":{"SP":{"ANOTHER":{"level":12,"bpm":"93~191"}}},"B":{}}')
            merge_chart(path, "A", "ANOTHER", text)
            saved = path.read_bytes()
            db = json.loads(saved.decode("utf-8"))
            self.assertEqual(db["B"], {})
            self.assertEqual(db["A"]["SP"]["ANOTHER"], dict(parsed, level=12, bpm="93~191"))
            for bad in (text.replace("1260", "1261"), text[20:], text + "\nS 44 (3.49%)"):
                with self.assertRaises(ValueError):
                    merge_chart(path, "A", "ANOTHER", bad)
                self.assertEqual(path.read_bytes(), saved)

    def test_graph(self):
        app = QApplication.instance() or QApplication([])
        self.addCleanup(app.processEvents)
        # Exercise the three-page cycle independently of the user's saved selections.
        with patch("overlay_app.load_config", return_value={"play_side": "1P", "display": {"auto_loop": {"enabled": True}}}):
            w = ChartOverlayWindow(ROOT)
        self.addCleanup(w.close)
        w.show()
        w.bridge.poll = Mock(side_effect=[
            (RecogSnapshot("SP", "ANOTHER", 12, "A", True), True),
            (RecogSnapshot("SP", "NORMAL", 2, "Alpheratz", True), True)])
        w._refresh_song()
        app.processEvents()
        self.assertEqual((w.width(), w.height()), (700, 250))
        self.assertTrue(w.lane_graph.isVisible())
        self.assertEqual(w.lane_graph.values, (44, 210, 120, 210, 124, 195, 153, 204))
        image = w.lane_graph.grab().toImage()
        colors = {image.pixelColor(x, y).name() for y in range(image.height())
                  for x in range(image.width())}
        self.assertTrue({"#ff727d", "#d2f7ff", "#529eff"} <= colors)
        w._next_item()
        self.assertTrue(w.lane_graph.isVisible())
        w._refresh_song()
        app.processEvents()
        self.assertFalse(w.lane_graph.values)
        self.assertEqual(w.total_label.text(), "---")
        self.assertTrue(w.item_body.isVisible())
        self.assertFalse(w.grab().isNull())

    def test_local(self):
        r = ChartResolver(ROOT)
        for name, diff, level, version in [
            ("A", "ANOTHER", 12, "7th style"),
            ("量子の海のリントヴルム", "NORMAL", 6, "copula"),
        ]:
            c = r.resolve(name, "SP", diff)
            self.assertEqual((c.source, c.level, c.version), ("song_db", level, version))
            self.assertEqual(c.total_notes, 1260 if name == "A" else None)
        self.assertEqual(r.resolve("A", "SP", "ANOTHER", 11).level, 11)
        self.assertEqual(r.resolve("A", "SP", "NORMAL").level, 6)

    def test_table(self):
        r = ChartResolver(ROOT)
        self.assertEqual(len(r.musics), 1911)
        c = r.resolve("Alpheratz", "SP", "NORMAL")
        self.assertEqual((c.source, c.version, c.level), ("musictable_only", "CANNON BALLERS", 2))
        self.assertIsNone(c.notes_radar)
        self.assertIsNone(c.total_notes)
        self.assertEqual(panel_text(c, "clear_rate"), "---")
        with patch.object(Path, "read_text", side_effect=FileNotFoundError):
            self.assertEqual(ChartResolver(ROOT).resolve("A", "SP", "ANOTHER").level, 12)

    def test_unknown(self):
        r = ChartResolver(ROOT)
        self.assertEqual(r.resolve("__unknown__").source, "unknown")
        self.assertEqual(r.resolve("A", "DP", "ANOTHER").source, "unknown")

    def test_ui(self):
        app = QApplication.instance() or QApplication([])
        self.assertEqual(app.platformName(), "offscreen")
        # Exercise the three-page cycle independently of the user's saved selections.
        with patch("overlay_app.load_config", return_value={"play_side": "1P", "display": {"auto_loop": {"enabled": True}}}):
            w = ChartOverlayWindow(ROOT)
        self.addCleanup(app.processEvents)  # Keep QApplication alive through widget cleanup.
        self.addCleanup(w.close)
        w.show()
        app.processEvents()
        self.assertTrue(w.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(w.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertIsNone(w.frame_provider)
        w.resolver.db["A"]["SP"]["ANOTHER"].update(
            total_notes=123, lane_counts=None, notes_radar={"peak": 5}, clear_rate={"hard": 0},
            rival_score={"top": 88}, score_class={"rank": 3})
        a = RecogSnapshot("SP", "ANOTHER", 12, "A", True)
        other = RecogSnapshot("SP", "NORMAL", None, "Alpheratz", True)
        w.bridge.poll = Mock(side_effect=[(a, True), (a, False), (other, True),
                                         (RecogSnapshot("DP"), False)])
        w._refresh_song()
        self.assertIn("★12", w.diff_label.text())
        self.assertEqual(w.version_label.text(), "7th style")
        self.assertEqual(w.total_label.text(), "123")
        self.assertIn("PEAK: 5", panel_text(w.chart, "notes_radar"))
        self.assertEqual(w.item_title.text(), "CPIデータ")
        self.assertIn("HARD: 0%", panel_text(w.chart, "clear_rate"))
        for text in ["TOP: 88", "RANK: 3"]:
            w._next_item()
            self.assertIn(text, w.item_body.text())
        w._refresh_song()
        self.assertEqual(w.current_index, 2)
        w._refresh_song()
        self.assertEqual(w.current_index, 0)
        self.assertTrue(w.loop_timer.isActive())
        self.assertEqual(w.diff_label.text(), "NORMAL ★2")
        self.assertEqual(w.version_label.text(), "CANNON BALLERS")
        self.assertEqual(w.total_label.text(), "---")
        self.assertNotIn("123", w.item_body.text())
        w._refresh_song()
        self.assertEqual(w.title_label.text(), "Alpheratz")


if __name__ == "__main__":
    unittest.main(verbosity=2)
