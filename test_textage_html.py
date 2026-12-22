"""Offline tests only. Never write to the project song database."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from import_textage_html import ROOT, extract_all, write_db
from textage_auto_fetcher import decode, normalize, matches_title


class TextageHTMLTest(unittest.TestCase):
    def verify_merge(self, charts):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "song_db.json"
            song = next(iter(charts.values()))["song"]
            db.write_text(json.dumps({song: {"keep": 1}, "other": {}}), encoding="utf8")
            write_db(charts, db)
            saved = json.loads(db.read_bytes())
            self.assertIn("other", saved)
            self.assertEqual(saved[song]["keep"], 1)
            for diff, chart in charts.items():
                row = saved[song]["SP"][diff]
                self.assertEqual(sum(row["density"]), chart["declared"])
                self.assertEqual(sum(row["scratch_density"]), row["scratch_notes"])
                self.assertEqual(len(row["density"]), chart["measures"])

    def test_synthetic_variants(self):
        js = """
        var title = '合成 TEST', measure = 2;
        bpm = 150; // if(k) { }
        if ( k ) { notes = 3; sp = [, '01', '06'] ;
          if ( a ) { notes=4; sp=[,sp [ 1 ],'0e']; }
        } else if (d) {notes=1; sp=[,'01'];}
        """
        for encoding in ("cp932", "utf8"):
            charts = extract_all(decode(js.encode(encoding)))
            self.assertEqual(set(charts), {"HYPER", "ANOTHER"})
            self.assertEqual(charts["ANOTHER"]["density"], [1, 3])
            self.assertEqual(charts["HYPER"]["song"], "合成 TEST")
            self.verify_merge(charts)

    def test_diagnostics(self):
        for js, reason in [("if(d){}", "Missing SP"), ("if(k){", "Unclosed"),
                           ("if(k){}", "invalid title")]:
            with self.assertRaisesRegex(ValueError, reason):
                extract_all(js)

    def test_failed_pages(self):
        pages = sorted((ROOT / "data/textage_cache").glob("failed_*.html"))
        if not pages:
            self.skipTest("No local failure samples")
        index = json.loads((ROOT / "data/textage_index.json").read_bytes())
        for page in pages:
            with self.subTest(page=page.name):
                charts = extract_all(decode(page.read_bytes()))
                self.verify_merge(charts)
                keys = [k for k, v in index.items() if "failed_" + v["tag"] == page.stem]
                for chart in charts.values():
                    for key in keys:
                        self.assertTrue(matches_title(chart["song"], normalize(key), index))
                    self.assertTrue(all(chart["checks"].values()))

    def test_step31_formats(self):
        from import_textage_html import count_bar, decode_measures
        self.assertEqual(count_bar("#r59gAA_"), [1, 1, 0, 0, 0, 4, 0, 1])
        self.assertEqual(count_bar("#OIDG2OoHAA9IBI_"), [1, 2, 0, 1, 0, 2, 3, 1])
        self.assertEqual(count_bar("#p3P5-cOgQ")[0], 4)
        _, rows = decode_measures("c1[1]=[[2,0,128,1]];c1[2]=[[2,0,128,0]];"
                                  "c1[3]=[[2,0,126,2]];", [], 3)
        self.assertEqual([row[2] for row in rows], [1, 0, 1])
        _, rows = decode_measures('sp[4]="01";', [], 3)
        self.assertEqual(list(map(sum, rows)), [0, 0, 0, 1])

    def test_crossroad(self):
        from textage_auto_fetcher import lookup_key
        index = json.loads((ROOT / "data/textage_index.json").read_bytes())
        key = normalize("CROSSROAD ～Left Story～")
        self.assertEqual(index[lookup_key(key, index)]["tag"], "crosroad")
        self.assertEqual(lookup_key(key, {"crossroad": {"tag": "other"}}), key)

    def test_title_collision(self):
        index = {"a b": {"tag": "one", "version_dir": "1"},
                 "ab": {"tag": "two", "version_dir": "1"}}
        self.assertFalse(matches_title("AB", "a b", index))

    def test_cosmic_ray_local_html(self):
        paths = [ROOT / "data/textage_cache/cosmcray.html", ROOT / "cosmcray.html",
                 ROOT / "data/textage_cache/failed_cosmcray.html"]
        path = next((p for p in paths if p.is_file()), None)
        if path is None:
            self.skipTest("cosmcray.html unavailable")
        charts = extract_all(decode(path.read_bytes()))
        self.assertIn("ANOTHER", charts)
        for diff, chart in charts.items():
            self.assertEqual(normalize(chart["song"]), "cosmic ray")
            print(chart["song"], diff, chart["total_notes"], chart["scratch_notes"],
                  chart["bpm"], chart["measures"], chart["checks"])
        self.verify_merge(charts)


if __name__ == "__main__":
    unittest.main()
