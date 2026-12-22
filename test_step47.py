import unittest

from import_textage_index import build
from textage_auto_fetcher import lookup_key, matches_title, normalize


class IndexRegression(unittest.TestCase):
    def test_stylized_title(self):
        entry = dict(tag="act0", version_dir="31")
        index = build([("actø", entry)], {"ACT0": {"version": "EPOLIS"}})
        self.assertTrue(matches_title("ACTØ", "act0", index))
        self.assertEqual(index[normalize("ＡＣＴ０")], entry)

    def test_wrong_edition_or_tag(self):
        for tag, version in [("act0", "30"), ("act1", "31")]:
            rows = [("actø", dict(tag=tag, version_dir=version))]
            self.assertNotIn("act0", build(rows, {"ACT0": {"version": "EPOLIS"}}))

    def test_capitalization(self):
        rows = [("Shooting Star", dict(tag="shoot_rg", version_dir="33")),
                ("SHOOTING STAR", dict(tag="shotstar", version_dir="10"))]
        index = build(rows, {k: {} for k, _ in rows})
        for title, entry in rows:
            self.assertEqual(index[lookup_key(title, index)], entry)
        self.assertNotIn(lookup_key("shooting star", index), index)
        self.assertFalse(matches_title("Shooting Star", "SHOOTING STAR", index))

    def test_same_edition_collision(self):
        rows = [("advance", dict(tag=tag, version_dir="9"))
                for tag in ("advance", "advanc32")]
        index = build(rows, {"ADVANCE": {"version": "9th style"}})
        self.assertNotIn(lookup_key("ADVANCE", index), index)

