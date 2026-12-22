"""Offline SP level benchmark. Use --register only to build the numeric PNGs."""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from test_sp_batch_v2 import level_info
from test_playmode_shape import classify, mask, score
from select_recognizer import crop, tight

ROOT = Path(__file__).resolve().parent
LEVELS = ROOT / "templates/levels"
SOURCES = [
    ("234413994", "NORMAL", 1), ("234430317", "NORMAL", 2),
    ("234434712", "NORMAL", 3), ("234438411", "NORMAL", 4),
    ("232702888", "NORMAL", 5), ("232628462", "ANOTHER", 6),
    ("234448035", "HYPER", 7), ("234456565", "HYPER", 8),
    ("234515668", "LEGGENDARIA", 9), ("234517301", "LEGGENDARIA", 10),
    ("234519201", "LEGGENDARIA", 11), ("234524191", "LEGGENDARIA", 12),
]
EXTRA = [
    ("232645426", "ANOTHER", 9), ("234503563", "HYPER", 10),
    ("232658356", "ANOTHER", 12), ("debug_select_1080p", "ANOTHER", 12),
]


def read_mask(path):
    with Image.open(path) as image:
        return np.array(image.convert("L"))


def extract(key, rects, modes):
    stem = "iidx_infinitas_20261220" + key if key.isdigit() else key
    with Image.open(ROOT / (stem + ".png")) as image:
        assert image.size == (1920, 1080)
        rgb = np.array(image.convert("RGB"))
    cyan = mask(Image.fromarray(crop(rgb, rects["sp_badge"])))
    if not classify(*(score(cyan, ref) for ref in modes))[1]:
        raise ValueError(f"{key}: not SP")
    row = crop(rgb, rects["selected_row"])
    badge = crop(row, rects["selected_row_subrects"]["level_badge"])
    _, difficulty, binary = level_info(badge)
    glyph = tight(binary)
    if not difficulty or not glyph.size:
        raise ValueError(f"{key}: missing level")
    return difficulty, glyph


def centered(glyph):
    # Keep digit proportions and the relative spacing of two-digit levels.
    h, w = glyph.shape
    canvas = np.zeros((42, 72), np.uint8)
    y, x = (42-h)//2, (72-w)//2
    canvas[y:y+h, x:x+w] = glyph
    return canvas


def rank(glyph, refs):
    query = centered(glyph)
    return sorted(((score(query, centered(ref)), n) for n, ref in refs.items()), reverse=True)


def main(register):
    rects = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf8"))
    modes = [read_mask(ROOT / "templates/playmode" / (c+".png")) for c in "SD"]
    samples = {k: extract(k, rects, modes) for k, _, _ in SOURCES + EXTRA}
    original = LEVELS / "12_ANOTHER_sample.png"
    paths = {n: LEVELS / f"{n}.png" for n in range(1, 13)}
    if register:
        for key, _, n in SOURCES:
            path = paths[n]
            data = samples[key][1]
            if path.exists() and not np.array_equal(read_mask(path), data):
                if n != 12 or path.read_bytes() != original.read_bytes():
                    raise FileExistsError(path)
        for key, _, n in SOURCES:
            Image.fromarray(samples[key][1]).save(paths[n])
    refs = {n: read_mask(path) for n, path in paths.items()}
    for key, _, n in SOURCES:
        assert np.array_equal(refs[n], samples[key][1])
        print(n, refs[n].shape[::-1])
    print("sample vs 12", read_mask(original).shape[::-1],
          rank(read_mask(original), {12: refs[12]}))
    colors = levels = both = 0
    for key, expected, number in SOURCES + EXTRA:
        predicted, glyph = samples[key]
        (top, n), (second, alt) = rank(glyph, refs)[:2]
        ok = predicted == expected and n == number
        colors += predicted == expected
        levels += n == number
        both += ok
        print(key, expected, predicted, number, n, f"{top:.6f}", alt,
              f"{second:.6f} {top-second:.6f}", "PASS" if ok else "FAIL")
    print("difficulty, level, both /16:", colors, levels, both)
    return int(both != 16)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--register", action="store_true")
    raise SystemExit(main(parser.parse_args().register))
