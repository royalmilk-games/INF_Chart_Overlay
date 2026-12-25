"""Build SP radar data from the six public score tables."""
import json
import re
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

FILES = {
    "NOTES": "1TFGvZpMLWfDddt1gli5RoJmNV8N5yUnZ",
    "CHORD": "13f0ub4dJ88pQ_Eq72-EjsH0xueH94nFi",
    "PEAK": "13J9m4Qdb5W0IixBg5rWOvDaTZgWC5cVM",
    "CHARGE": "14Vme_t1y2quOxYia9rGOwAMNRZC85OjG",
    "SCRATCH": "1qhrMiDEfCHDhOKSwihr_uT9Jq5tByVUZ",
    "SOF-LAN": "1pLn4sybfWGUzZF-PpDc3y-NiQ5aMyDhr",
}
DIFF = dict(zip("BNHAL", ("BEGINNER", "NORMAL", "HYPER", "ANOTHER", "LEGGENDARIA")))
ROW = re.compile(r"(.+?)\s*SP\s+([BNHAL])" + r"\s+(\d+(?:\.\d+)?)" * 7)


def parse(pages):
    rows = {}
    for page in pages:
        if not page or not page.strip():
            raise ValueError("empty PDF page")
        for line in page.splitlines():
            m = ROW.fullmatch(line.strip())
            if not m:
                continue
            title, code, notes, value, *_ = m.groups()
            key = title.strip(), DIFF[code]
            n, v = float(notes), float(value)
            if not n.is_integer() or n <= 0 or v > 200 or rows.get(key, (n, v)) != (n, v):
                raise ValueError("invalid or conflicting row")
            rows[key] = int(n), v
    return rows


MIN_ROWS = {"NOTES": 1000, "CHORD": 1000, "PEAK": 1000,
            "CHARGE": 500, "SCRATCH": 1000, "SOF-LAN": 100}


def merge(tables):
    baseline = tables.get("NOTES", {})
    for axis in FILES:
        rows = tables.get(axis, {})
        if len(rows) < MIN_ROWS[axis]:
            raise ValueError(f"incomplete {axis}")
        if not rows.keys() <= baseline.keys():
            raise ValueError(f"unknown chart in {axis}")

    # The SP tables omit zero scores. NOTES defines the full chart list.
    songs = {}
    for key, (notes, _) in baseline.items():
        title, diff = key
        chart = {"notes": notes}
        for axis in FILES:
            count, value = tables[axis].get(key, (notes, 0.0))
            if count != notes:
                raise ValueError("inconsistent notes")
            chart[axis] = value
        songs.setdefault(title, {})[diff] = chart
    if len(songs) < 1000:
        raise ValueError("too few songs")
    return songs


def update(path, tables):
    songs = merge(tables)
    if path.exists() and json.loads(path.read_bytes())["songs"] == songs:
        return
    data = dict(source="ノーツレーダーPDF (SP・有志集計データ)",
                updated_at=date.today().isoformat(), mode="SP", songs=songs)
    path.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder)/path.name
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)


def main():
    import gdown
    from pypdf import PdfReader
    tables = {}
    with TemporaryDirectory() as folder:
        for axis, file_id in FILES.items():
            target = Path(folder)/(axis + ".pdf")
            if not gdown.download(id=file_id, output=str(target), quiet=True):
                raise RuntimeError(f"download failed: {axis}")
            reader = PdfReader(str(target))
            tables[axis] = parse(page.extract_text() for page in reader.pages)
    update(Path(__file__).resolve().parents[1]/"data/notes_radar.json", tables)


if __name__ == "__main__":
    main()
