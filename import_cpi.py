"""Offline importer for the saved SP level-12 CPI scores table."""
import argparse
from collections import Counter
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import tempfile

from chart_resolver import CPI_KEYS, ChartResolver

ROOT = Path(__file__).resolve().parent
DIFF = {"N": "NORMAL", "H": "HYPER", "A": "ANOTHER", "L": "LEGGENDARIA"}


class Scores(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in ("th", "td") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def number(text):
    if text in ("", "-", "---", "未算出", "∞"):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def parse(raw):
    for encoding in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Unsupported encoding")
    parser = Scores()
    parser.feed(text)
    parser.close()
    columns = ("TITLE", "EASY", "CLEAR", "HARD", "EXHARD", "FC")
    if (len(parser.rows) < 2 or len(parser.rows[0]) != 6
            or not all(cell.startswith(key) for cell, key in zip(parser.rows[0], columns))
            or len(parser.rows) != len(re.findall(r"<tr\b", text, re.I))):
        raise ValueError("Incomplete or unexpected CPI table")
    cache = {}
    for row in parser.rows[1:]:
        if len(row) != 6:
            raise ValueError("Expected six cells")
        title = row[0]
        suffix = re.search(r"\[([NAHL])\]$", title, re.I)
        diff = "ANOTHER"
        if suffix:
            diff = DIFF[suffix[1].upper()]
            title = title[:suffix.start()].strip()
        charts = cache.setdefault(title, {"SP": {}})["SP"]
        if not title or diff in charts:
            raise ValueError(f"Empty or duplicate chart: {title} {diff}")
        charts[diff] = dict(zip(CPI_KEYS, map(number, row[1:])))
    return cache, encoding


def save(cache):
    path = ROOT / "data/cpi_cache.json"
    payload = (json.dumps(cache, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    path.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / path.name
        tmp.write_bytes(payload)
        if json.loads(tmp.read_bytes()) != cache:
            raise ValueError("Cache verification failed")
        tmp.replace(path)
    if path.read_bytes() != payload:
        raise ValueError("Cache readback failed")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--write-cache", action="store_true")
    opts = args.parse_args()
    cache, encoding = parse((ROOT / "cpi_scores.html").read_bytes())
    counts = Counter(d for song in cache.values() for d in song["SP"])
    print(encoding, len(cache), "titles", sum(counts.values()), "charts", dict(counts))
    if opts.write_cache:
        save(cache)
        resolver = ChartResolver(ROOT)
        for name, song in cache.items():
            for diff, values in song["SP"].items():
                if resolver.resolve(name, "SP", diff, 12).cpi != values:
                    raise ValueError(f"Resolver mismatch: {name} {diff}")
            if name == "A" or name.startswith("ASIAN VIRTUAL REALITIES"):
                chart = resolver.resolve(name, "SP", "ANOTHER")
                print(name, chart.difficulty, chart.level, chart.cpi)
        print("PASS: cache readback and SP12 lookup")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
