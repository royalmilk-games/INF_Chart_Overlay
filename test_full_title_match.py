"""Read-only Windows OCR benchmark. Expected titles are used only for grading."""
import base64
import difflib
import gzip
import io
import pickle
import pickletools
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps
from select_recognizer import recognize_select_image
from test_win_ocr_tune import PS

ROOT = Path(__file__).resolve().parent
EXPECTED = {
    "232716910": "ALL MY TURN -このターンに、オレの全てを賭ける-",
    "232709345": "龍王の霊廟(Mausoleum Of The Primal Dragon)",
    "232702888": "♥LOVE2 シュガ→♥",
    "232658356": "ASIAN VIRTUAL REALITIES (MELTING TOGETHER IN DAZZLING DARKNESS)",
    "232645426": "リメンバーリメンバー",
    "232628462": "A MINSTREL ～ ver. short-scape ～",
}


def normalize(text):
    return "".join(c for c in text.lower() if c.isalnum())


def catalog():
    data = (ROOT / "infnotebook/resources/musictable1.2.res").read_bytes()
    if data.startswith(b"\x1f\x8b"):
        data = gzip.decompress(data)
    allowed = set(("SETITEMS BINGET EMPTY_LIST STOP PROTO MEMOIZE MARK "
                   "SHORT_BINUNICODE APPENDS FRAME EMPTY_DICT LONG_BINGET").split())
    if any(op.name not in allowed for op, _, _ in pickletools.genops(data)):
        raise ValueError("Unexpected resource format")
    names = pickle.loads(data)["musics"]
    if len(names) != 1911:
        raise ValueError(f"Unexpected catalog size: {len(names)}")
    return {name: normalize(name) for name in names}


def read_titles():
    cases = []
    for key in EXPECTED:
        folder = ROOT / "debug_batch_crops" / ("iidx_infinitas_20261220" + key)
        with Image.open(folder / "song_title.png") as image:
            gray = ImageOps.invert(image.convert("L"))
        buf = io.BytesIO()
        gray.resize((gray.width * 3, gray.height * 3), Image.Resampling.BICUBIC).save(buf, "PNG")
        cases.append(key + ":" + base64.b64encode(buf.getvalue()).decode("ascii"))
    output = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS],
        input=" ".join(cases).encode("ascii")).decode("utf-8")
    return {(k, lang): text for k, lang, text in
            re.findall(r"(\d{9}) (ja|en-US) Text=\[(.*?)\]\r?$", output, re.M | re.S)}


def rank(text, names):
    query = normalize(text)
    if not query:
        return []
    return sorted(((difflib.SequenceMatcher(None, query, target).ratio(), name)
                   for name, target in names.items()), reverse=True)


def main():
    names = catalog()
    print("catalog", len(names))
    texts = read_titles()
    hits = 0
    for key, expected in EXPECTED.items():
        results = {}
        for lang in ("ja", "en-US"):
            raw = texts[key, lang]
            ranked = rank(raw, names)
            print(key, lang, repr(raw), ranked[:1])
            if ranked:
                results[lang] = ranked
        if not results:
            print(key, "FAIL: empty OCR")
            continue
        lang = max(results, key=lambda tag: results[tag][0][0])
        (score, title), (second, other) = results[lang][:2]
        ok = title == expected
        hits += ok
        print(key, lang, title, f"{score:.6f}", other, f"{second:.6f}",
              f"gap={score-second:.6f}", "PASS" if ok else "FAIL")
    with Image.open(ROOT / "debug_select_1080p.png") as image:
        a = recognize_select_image(np.array(image.convert("RGB")))
    ok = a["method"] == "short_template" and a["songname"] == "A"
    print(a)
    print(f"OCR {hits}/6, total {hits+ok}/7")
    return 0 if hits == 6 and ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
