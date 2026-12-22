"""Merge one SP [K]eyInfo text export into the local chart database."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

DB = Path(__file__).resolve().parent / "data/song_db.json"
ROW = re.compile(
    r"^\s*(?P<label>\[TOTAL\]|[S1-7])(?:[\s.:|…]+)"
    r"(?P<count>\d{1,3}(?:,\d{3})+|\d+)\s*\(\s*\d+(?:\.\d+)?\s*%\s*\)\s*$",
    re.I,
)


def parse_keyinfo_text(text):
    values = {}
    for line in unicodedata.normalize("NFKC", text.lstrip("\ufeff")).splitlines():
        match = ROW.fullmatch(line)
        if not match:
            continue
        label = match["label"].upper()
        if label in values:
            raise ValueError(f"Duplicate row: {label}")
        values[label] = int(match["count"].replace(",", ""))
    if len(values) != 9:
        raise ValueError("Expected S, 1 through 7 and [TOTAL] with percentages")
    lanes = {"scratch": values["S"], **{f"k{i}": values[str(i)] for i in range(1, 8)}}
    if sum(lanes.values()) != values["[TOTAL]"]:
        raise ValueError("Lane sum differs from [TOTAL]")
    return dict(lane_counts=lanes, total_notes=values["[TOTAL]"], scratch_notes=values["S"])


def merge_chart(path, song, diff, text, bpm=None):
    update = parse_keyinfo_text(text)
    if bpm is not None:
        update["bpm"] = bpm.strip()
    if not song.strip() or (bpm is not None and not update["bpm"]):
        raise ValueError("Empty song or BPM")
    original = path.read_bytes() if path.exists() else None
    db = json.loads(original.decode("utf-8-sig")) if original is not None else {}
    chart = db
    for key in (song, "SP", diff):
        if not isinstance(chart, dict) or not isinstance(chart.setdefault(key, {}), dict):
            raise ValueError(f"Invalid database structure at {key}")
        chart = chart[key]
    chart.update(update)
    data = (json.dumps(db, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            if (path.read_bytes() if path.exists() else None) != original:
                raise ValueError("Database changed during import")
            os.replace(tmp, path)
        finally:
            stream.close()
            tmp.unlink(missing_ok=True)
    if path.read_bytes() != data:
        raise OSError("Database verification failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--song", required=True)
    parser.add_argument("--diff", required=True, type=str.upper,
                        choices=["NORMAL", "HYPER", "ANOTHER", "LEGGENDARIA"])
    parser.add_argument("--bpm")
    parser.add_argument("--text-file", required=True, help="UTF-8 file or - for stdin")
    args = parser.parse_args()
    try:
        text = (sys.stdin.read() if args.text_file == "-" else
                Path(args.text_file).read_text(encoding="utf-8-sig"))
        merge_chart(DB, args.song, args.diff, text, args.bpm)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Saved {args.song} SP {args.diff}")
