from pathlib import Path
import json

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent
CROPS = ROOT / "debug_final_crops"
LEVELS = ROOT / "templates" / "levels"


def read_crop(name, size):
    path = CROPS / f"{name}.png"
    if not path.exists():
        config = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf-8"))
        with Image.open(CROPS / "selected_row.png") as row:
            box = config["selected_row_subrects"][name]
            x, y, right, bottom = box
            if not (0 <= x < right <= row.width and 0 <= y < bottom <= row.height):
                raise ValueError(box)
            tile = row.crop(box)
            if tile.size != size:
                raise ValueError(tile.size)
            with path.open("xb") as output:
                tile.save(output, "PNG")
    with Image.open(path) as image:
        if image.size != size:
            raise ValueError(f"{name}: {image.size}")
        return np.array(image.convert("RGB"))


def save_mask(path, mask):
    Image.fromarray(mask).save(path)
    with Image.open(path) as saved:
        if not np.array_equal(saved, mask):
            raise IOError(path)
        print(path.name, saved.size)


def level_mask(rgb):
    r, g, b = rgb.astype(np.int16).transpose(2, 0, 1)
    return ((r >= 100) & (r - np.maximum(g, b) >= 50)).astype(np.uint8) * 255


def title_mask(rgb):
    low = rgb.min(axis=2)
    silver = (low >= 125) & (rgb.max(axis=2) - low <= 45)
    return silver.astype(np.uint8) * 255


def main():
    badge = read_crop("level_badge", (72, 42))
    title = read_crop("song_title", (504, 42))
    LEVELS.mkdir(parents=True, exist_ok=True)
    mask = level_mask(badge)
    x, y, w, h = cv2.boundingRect(mask)
    sample = mask[y:y+h, x:x+w]
    if not sample.size or not np.ptp(sample):
        raise ValueError("Empty or constant level template")
    print("level xywh", (x, y, w, h))
    save_mask(CROPS / "level_badge_mask.png", mask)
    save_mask(LEVELS / "12_ANOTHER_sample.png", sample)
    for path in sorted(LEVELS.glob("*.png")):
        with Image.open(path) as image:
            template = np.array(image.convert("L"))
        if not np.ptp(template) or any(t > m for t, m in zip(template.shape, mask.shape)):
            print(path.name, "skipped: constant or oversized")
            continue
        result = cv2.matchTemplate(mask, template, cv2.TM_CCOEFF_NORMED)
        _, score, _, location = cv2.minMaxLoc(result)
        print(path.name, f"score={score:.8f}", location)

    ink = title_mask(title)
    xs = np.nonzero(ink)[1]
    print("title x inclusive", (int(xs.min()), int(xs.max())) if xs.size else None, "pixels", xs.size)
    enlarged = cv2.resize(255 - ink, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
    save_mask(CROPS / "song_title_prep.png", enlarged)


if __name__ == "__main__":
    main()
