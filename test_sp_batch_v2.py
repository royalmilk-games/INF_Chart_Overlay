"""Offline batch diagnostics, using the project OCR and shape-test helpers."""
import base64
import io
import json
from pathlib import Path
import re
import subprocess
import sys

import cv2
import numpy as np
from PIL import Image, ImageOps

from select_recognizer import crop
from test_playmode_shape import mask, score, classify
from test_full_title_match import catalog, rank
from test_win_ocr_tune import PS

ROOT = Path(__file__).resolve().parent
IDS = "234413994 234430317 234434712 234438411 234448035 234456565 234515668 234517301 234519201 234524191 234503563".split()


def level_info(rgb):
    h, s, v = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV).transpose(2, 0, 1)
    eligible = (s >= 75) & (v >= 175)
    eligible[:, :11] = eligible[:, -11:] = False
    bands = {
        "ANOTHER": (h <= 7) | (h >= 173),
        "HYPER": (h >= 8) & (h <= 35),
        "NORMAL": (h >= 90) & (h <= 115) & (v >= 210),
        "LEGGENDARIA": (h >= 145) & (h <= 172),
    }
    ratios = {k: float((eligible & band).mean()) for k, band in bands.items()}
    first, second = sorted(ratios, key=ratios.get, reverse=True)[:2]
    winner = first if ratios[first] > ratios[second] else None
    selected = eligible & bands[first] if winner else np.zeros_like(eligible)
    binary = cv2.morphologyEx(selected.astype(np.uint8)*255, cv2.MORPH_CLOSE,
                              cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3)))
    return ratios, winner, binary


def ocr(cases):
    raw = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS],
        input=" ".join(cases).encode("ascii")).decode("utf-8")
    return {(key, lang): text for key, lang, text in
            re.findall(r"(\d{9}) (ja|en-US) Text=\[(.*?)\]\r?$", raw, re.M | re.S)}


def main():
    rects = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf8"))
    parts = rects["selected_row_subrects"]
    templates = []
    for letter in "SD":
        with Image.open(ROOT / "templates/playmode" / (letter + ".png")) as ref:
            templates.append(np.array(ref.convert("L")))
    names = catalog()
    print("catalog", len(names))
    cases, keys = [], []
    for key in IDS:
        stem = "iidx_infinitas_20261220" + key
        files = [p for p in ROOT.glob(stem + ".*") if p.stem == stem
                 and p.suffix.lower() in Image.registered_extensions()]
        if len(files) != 1:
            print(key, "SKIP image count", len(files))
            continue
        with Image.open(files[0]) as src:
            if src.size != (1920, 1080):
                print(key, "SKIP expected 1920x1080, got", src.size)
                continue
            rgb = np.array(src.convert("RGB"))
        row = crop(rgb, rects["selected_row"])
        badge = crop(rgb, rects["sp_badge"])
        cyan = mask(Image.fromarray(badge))
        s, d = [score(cyan, t) for t in templates]
        mode, is_sp = classify(s, d)
        level = crop(row, parts["level_badge"])
        title = crop(row, parts["song_title"])
        ratios, difficulty, binary = level_info(level)
        folder = ROOT / "debug_batch_crops_v2" / stem
        folder.mkdir(parents=True, exist_ok=True)
        for label, data in dict(sp_badge=badge, level_badge=level,
                                level_badge_mask=binary, song_title=title).items():
            path = folder / (label + ".png")
            Image.fromarray(data).save(path)
            with Image.open(path) as saved:
                if not np.array_equal(data, saved):
                    raise IOError(path)
        print(key, "1920x1080", mode, is_sp, f"{s:.4f}/{d:.4f}",
              *[f"{v:.2%}" for v in ratios.values()], difficulty,
              cv2.countNonZero(binary), cv2.boundingRect(binary), flush=True)
        gray = ImageOps.invert(Image.fromarray(title).convert("L"))
        buf = io.BytesIO()
        gray.resize((gray.width*3, gray.height*3), Image.Resampling.BICUBIC).save(buf, "PNG")
        cases.append(key + ":" + base64.b64encode(buf.getvalue()).decode())
        keys.append(key)
    texts = ocr(cases) if cases else {}
    for key in keys:
        print(key, texts[key, "ja"], "|", texts[key, "en-US"])
        results = {lang: rank(texts[key, lang], names) for lang in ("ja", "en-US")}
        best = max(results, key=lambda lang: results[lang][0][0] if results[lang] else -1)
        if not results[best]:
            print(key, "no OCR text")
            continue
        (top, name), (next_score, runner) = results[best][:2]
        print(key, name, best, f"{top:.5f} {next_score:.5f} {top-next_score:.5f}", runner)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
