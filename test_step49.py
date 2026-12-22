import unittest

from import_textage_index import build, parse_actbl


class ActblTests(unittest.TestCase):
    def resolve(self, flag="2", other="1", normal="4", chart="7"):
        table = parse_actbl(f"""actbl={{
// 'omitted':[0],
'advance':[{flag},0,0,0,0,{normal},{chart},6,7,7,7,0,0,0,0,5,7,6,7,7,7,0,0,"(CS9th)"],
'advanc32':[{other},0,0,0,0,4,7,6,7,A,F,0,0,0,0,4,7,6,7,A,7,0,0],
}};""")
        self.assertEqual(table["advanc32"][9:11], (10, 15))
        rows = [("advance", dict(tag=tag, version_dir="9")) for tag in table]
        songs = {"ADVANCE": {"version": "9th style",
                             "SP": {"NORMAL": "4", "HYPER": "6", "ANOTHER": "7"}}}
        return build(rows, songs, actbl=table).get("advance", {}).get("tag")

    def test_inf_over_newer_ac(self):
        self.assertEqual(self.resolve(), "advance")
        self.assertEqual(self.resolve(flag="B", normal="5"), "advance")

    def test_multiple_or_no_active(self):
        self.assertIsNone(self.resolve(other="3"))
        self.assertIsNone(self.resolve(flag="0"))

    def test_sp_not_available(self):
        self.assertIsNone(self.resolve(chart="1"))

    def test_invalid_table(self):
        row = "'x':[" + ",".join(["0"] * 23) + "],"
        for body in (row + "\n" + row, "'x':[3,0]", "'x':[call()]", ""):
            with self.assertRaises(ValueError):
                parse_actbl("actbl={\n" + body + "\n};")

