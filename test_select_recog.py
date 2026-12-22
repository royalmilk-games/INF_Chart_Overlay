'''Offline 1080p selection-screen probe. Thresholds are provisional.'''
import json
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent


def crop(image, rect):
    x, y, right, bottom = rect
    if not (0 <= x < right <= image.shape[1] and 0 <= y < bottom <= image.shape[0]):
        raise ValueError(f"Invalid crop: {rect}")
    return image[y:bottom, x:right]


def check_sp(badge):
    # Local y=10 through 90 inclusive.
    if badge.shape[0] < 91:
        raise ValueError("SP badge too short")
    r, g, b = badge[10:91].transpose(2, 0, 1)
    cyan = ((r < 80) & (g > 180) & (b > 180)).mean()
    white = ((r > 210) & (g > 210) & (b > 210)).mean()
    return cyan, white, bool(cyan >= 0.05 and white >= 0.01)


def check_level(badge):
    r, g, b = badge.astype(np.int16).transpose(2, 0, 1)
    masks = {
        "ANOTHER": (r >= 100) & (r - np.maximum(g, b) >= 50),
        "HYPER": (r >= 120) & (g >= 100) & (abs(r - g) < 50) & (np.minimum(r, g) - b >= 50),
        "NORMAL": (b >= 100) & (b - np.maximum(r, g) >= 50),
        "LEGGENDARIA": (r >= 100) & (b >= 100) & (abs(r - b) < 50) & (np.minimum(r, b) - g >= 50),
    }
    ratios = {name: mask.mean() for name, mask in masks.items()}
    peak = max(ratios.values())
    winners = [name for name, value in ratios.items() if value == peak and peak > 0]
    return ratios, winners[0] if len(winners) == 1 else "UNKNOWN"


def main():
    rects = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf-8"))
    with Image.open(ROOT / "debug_select_1080p.png") as image:
        assert image.size == tuple(rects["resolution"]) == (1920, 1080)
        rgb = np.asarray(image.convert("RGB"))
    row = crop(rgb, rects["selected_row"])
    parts = {key: crop(row, box) for key, box in rects["selected_row_subrects"].items()}
    cyan, white, is_sp = check_sp(crop(rgb, rects["sp_badge"]))
    print(f"sp_badge cyan={cyan:.4%} white={white:.4%} is_sp={is_sp}")
    ratios, difficulty = check_level(parts["level_badge"])
    for name, ratio in ratios.items():
        print(f"level_badge {name}={ratio:.4%}")
    print(f"difficulty={difficulty}")


if __name__ == "__main__":
    main()
