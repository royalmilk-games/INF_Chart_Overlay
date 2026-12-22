import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from chart_resolver import ChartResolver
from import_textage_html import ROOT, extract, extract_all, read_source, write_db
from overlay_app import QApplication, DensityGraph


class TextageDensity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.chart = ChartResolver().resolve("A", "SP", "ANOTHER")
        cls.result = extract(read_source()[1])

    def test_db(self):
        db = json.loads((ROOT / "data/song_db.json").read_text("utf8"))
        entry = db["A"]["SP"]["ANOTHER"]
        for key in ("density", "scratch_density", "bpm_series"):
            self.assertEqual(len(entry[key]), 73)
            self.assertEqual(entry[key], self.result[key])
            self.assertEqual(getattr(self.chart, key), entry[key])
        self.assertEqual(sum(self.chart.density), 1260)
        self.assertEqual(sum(self.chart.scratch_density), 44)
        self.assertEqual(self.chart.bpm_series, [93.] * 21 + [191.] * 52)
        other = ChartResolver().resolve("量子の海のリントヴルム", "SP", "NORMAL")
        self.assertEqual((other.source, other.level, other.scratch_density, other.bpm_series),
                         ("song_db", 6, None, None))

    def test_safe_merge(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "db.json"
            path.write_text('{"A":{"SP":{"ANOTHER":{"extra":7}}},"other":{}}')
            write_db(self.result, path)
            saved = path.read_bytes()
            self.assertEqual(json.loads(saved)["A"]["SP"]["ANOTHER"]["extra"], 7)
            self.assertIn("other", json.loads(saved))
            with self.assertRaises(ValueError):
                write_db(dict(self.result, checks={"total": False}), path)
            self.assertEqual(saved, path.read_bytes())

    def test_all_sp(self):
        charts = extract_all(read_source()[1])
        self.assertEqual(set(charts), {"NORMAL", "HYPER", "ANOTHER"})
        sp = json.loads((ROOT / "data/song_db.json").read_text("utf8"))["A"]["SP"]
        for diff, total in (("NORMAL", 666), ("HYPER", 1111), ("ANOTHER", 1260)):
            r = charts[diff]
            self.assertTrue(all(r["checks"].values()))
            self.assertEqual(total, r["declared"])
            self.assertEqual(sum(r["density"]), total)
            self.assertEqual(sum(r["scratch_density"]), r["scratch_notes"])
            for key in ("density", "scratch_density", "bpm_series", "total_notes", "scratch_notes", "lane_counts"):
                self.assertEqual(sp[diff][key], r[key])

    def test_extra_branch_and_failed_batch(self):
        text = read_source()[1]
        extra = "if(leg){notes=73;sp=[" + ',"01"' * 73 + "];}"
        charts = extract_all(text.replace("if(l)", extra + "if(l)", 1))
        self.assertEqual(charts["LEGGENDARIA"]["scratch_notes"], 73)
        bad = extract_all(text.replace("notes=666;", "notes=665;", 1))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "db.json"
            path.write_text('{"A":{"SP":{}}}')
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                write_db(bad, path)
            self.assertEqual(before, path.read_bytes())

    def test_scale(self):
        graph = DensityGraph({"muted_color": "#aaaaaa"})
        graph.resize(396, 84)
        c = self.chart
        for values, scratch, bpm, expected in (
                (c.density, c.scratch_density, c.bpm_series, 47),
                ([48], None, None, 80), ([64], None, None, 80)):
            graph.set_density(values, scratch, bpm)
            img = graph.grab().toImage()
            top = next(y for y in range(img.height()) if any(
                img.pixelColor(x, y).name() == "#e1faff" for x in range(img.width())))
            self.assertEqual(img.height() - 2 - top, expected)

    def test_colors(self):
        graph = DensityGraph({"muted_color": "#aaaaaa"})
        graph.resize(240, 90)
        graph.set_density([8, 8], [1, 0], [150, 150])
        img = graph.grab().toImage()
        self.assertEqual(img.pixelColor(10, 87).name(), "#ff505a")
        self.assertEqual(img.pixelColor(130, 87).name(), "#e1faff")
        self.assertEqual(img.pixelColor(10, 84).name(), "#e1faff")
        for x, y in ((10, 85), (119, 84)):
            self.assertNotIn(img.pixelColor(x, y).name(), ("#ff505a", "#e1faff"))
        c = self.chart

        def colors(scratch, bpm):
            graph.set_density(c.density, scratch, bpm)
            image = graph.grab().toImage()
            return {image.pixelColor(x, y).name() for x in range(image.width())
                    for y in range(image.height())}

        self.assertTrue({"#e1faff", "#ff505a", "#39e66b"} <= colors(c.scratch_density, c.bpm_series))
        self.assertNotIn("#39e66b", colors(c.scratch_density, [150] * 73))
        for scratch, bpm in ((None, None), ([1], [90, 100])):
            pixels = colors(scratch, bpm)
            self.assertIn("#e1faff", pixels)
            self.assertNotIn("#ff505a", pixels)
            self.assertNotIn("#39e66b", pixels)


if __name__ == "__main__":
    unittest.main()
