import unittest
from unittest.mock import patch

from import_textage_index import build, parse


class CandidateTests(unittest.TestCase):
    def resolve(self, artist=None, pages=None):
        source = """titletbl={
'example':[9,901,1,"genre","A B","Example"," (Mix)"],
'examp_cs':[9,902,0,"genre","Other","Example","<span> (Mix)</span>"],
'exampl':[9,903,0,"genre","AB","Example (Mix)†"],
'examp2':[9,904,0,"genre","AB","Example (Remix)"]
};"""
        meta, remaining = {}, []
        rows = list(parse(source, meta))
        song = {"version": "9th style", "SP": {"NORMAL": "4", "ANOTHER": "8"},
                "artist": artist}
        with patch("import_textage_index.cached_sp",
                   side_effect=lambda tag, title: (pages or {}).get(tag)):
            index = build(rows, {"Example (Mix)": song}, meta, remaining)
        return index.get("example (mix)", {}).get("tag"), remaining

    def test_artist_normalized_with_subtitle(self):
        self.assertEqual(self.resolve("ＡＢ"), ("example", []))

    def test_no_guess_by_suffix_or_flag(self):
        tag, remaining = self.resolve()
        self.assertIsNone(tag)
        self.assertEqual(remaining, [dict(title="Example (Mix)", version="9th style",
                                        artist="A B / Other", tags=["example", "examp_cs"])])

    def test_partial_artist_is_insufficient(self):
        self.assertIsNone(self.resolve("Other feat. Guest")[0])

    def test_verified_another_only(self):
        pages = {"example": ({"NORMAL", "ANOTHER"}, False),
                 "examp_cs": ({"ANOTHER"}, True)}
        self.assertEqual(self.resolve(pages=pages), ("example", []))

    def test_missing_or_partial_page_is_not_absence(self):
        pages = {"example": ({"NORMAL", "ANOTHER"}, False)}
        self.assertIsNone(self.resolve(pages=pages)[0])
        pages["examp_cs"] = ({"ANOTHER"}, False)
        self.assertIsNone(self.resolve(pages=pages)[0])

