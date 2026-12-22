"""Offline batch probe. Run with python -B test_batch_select.py."""
import base64
import json
from pathlib import Path
import subprocess

import cv2
import numpy as np
from PIL import Image

from select_recognizer import color_masks, crop, recognize_select_image
from test_win_ocr_tune import PS

ROOT = Path(__file__).resolve().parent
IDS = ("232716910", "232709345", "232702888", "232658356", "232645426", "232628462")


def process(path, rects):
    with Image.open(path) as image:
        print(path.name, image.size)
        if image.size != (1920, 1080):
            print("SKIP: expected 1920x1080")
            return None
        rgb = np.array(image.convert("RGB"))
    result = recognize_select_image(rgb)
    row = crop(rgb, rects["selected_row"])
    boxes = rects["selected_row_subrects"]
    badge = crop(row, boxes["level_badge"])
    masks = color_masks(badge)
    ratios = {k: float(v.mean()) for k, v in masks.items()}
    winner = result["difficulty"] or max(ratios, key=ratios.get)
    title = crop(row, boxes["song_title"])
    low = title.min(axis=2)
    ink = ((low >= 125) & (title.max(axis=2) - low <= 45)).astype(np.uint8) * 255
    width = cv2.boundingRect(ink)[2]
    prep = cv2.resize(255 - ink, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
    folder = ROOT / "debug_batch_crops" / path.stem
    folder.mkdir(parents=True, exist_ok=True)
    crops = dict(sp_badge=crop(rgb, rects["sp_badge"]), level_badge=badge,
                 level_badge_mask=masks[winner].astype(np.uint8) * 255,
                 song_title=title, song_title_prep=prep)
    for key, data in crops.items():
        output = folder / (key + ".png")
        Image.fromarray(data).save(output)
        with Image.open(output) as saved:
            if not np.array_equal(data, saved):
                raise IOError(output)
    result.update(color_ratios=ratios, title_width=width)
    print(json.dumps(result))
    return (folder / "song_title_prep.png").read_bytes()


def main():
    rects = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf-8"))
    cases = []
    for key in IDS:
        stem = "iidx_infinitas_20261220" + key
        files = [p for p in ROOT.glob(stem + ".*") if p.stem == stem
                 and p.suffix.lower() in Image.registered_extensions()]
        if len(files) != 1:
            print(stem, "SKIP: matching image count", len(files))
            continue
        png = process(files[0], rects)
        if png:
            cases.append(key + ":" + base64.b64encode(png).decode("ascii"))
    if cases:
        print("Windows OCR", flush=True)
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS],
                       input=" ".join(cases).encode("ascii"), check=True)


if __name__ == "__main__":
    main()
