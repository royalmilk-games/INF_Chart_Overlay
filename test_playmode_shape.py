"""Offline SP/DP shape test. No live capture or application changes."""
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "templates/playmode"
PREFIX = "iidx_infinitas_20261220"
SP = ("232628462 232645426 232658356 232702888 232709345 232716910 "
      "234413994 234430317 234434712 234438411 234448035 234456565 "
      "234503563 234515668 234517301 234519201 234524191").split()
DP = ["234942022", "234946925"]


def mask(badge):
    if badge.size != (138, 93):
        raise ValueError(badge.size)
    r, g, b = np.array(badge.convert("RGB"))[10:91].transpose(2, 0, 1)
    return ((r < 80) & (g > 180) & (b > 180)).astype(np.uint8) * 255


def template(letter, source):
    with Image.open(source) as image:
        binary = mask(image)
    x, y, w, h = cv2.boundingRect(binary)
    glyph = binary[y:y+h, x:x+w]
    if not glyph.size or not np.ptp(glyph):
        raise ValueError(letter)
    path = OUT / (letter + ".png")
    if not path.exists():
        with path.open("xb") as stream:
            Image.fromarray(glyph).save(stream, "PNG")
    with Image.open(path) as saved:
        data = np.array(saved)
        if not np.array_equal(data, glyph):
            raise ValueError(path)
        print(path.name, saved.size)
        return data


def score(binary, glyph):
    h, w = binary.shape
    th, tw = glyph.shape
    padded = np.pad(binary, ((0, max(0, th-h)), (0, max(0, tw-w))))
    return float(cv2.matchTemplate(padded, glyph, cv2.TM_CCOEFF_NORMED).max())


def classify(s, d):
    if s >= 0.85 and s - d >= 0.15:
        return "SP", True
    if d >= 0.85 and d - s >= 0.15:
        return "DP", False
    return None, False


def main():
    box = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf8"))["sp_badge"]
    OUT.mkdir(parents=True, exist_ok=True)
    st = template("S", ROOT / "debug_final_crops/sp_badge.png")
    dt = template("D", ROOT / "debug_dp_crops" / (PREFIX + DP[0]) / "sp_badge.png")
    cases = [("debug_select_1080p", "SP")]
    cases += [(PREFIX + key, "SP") for key in SP]
    cases += [(PREFIX + key, "DP") for key in DP]
    # Keep the supplied labels separate from the two visually verified DP badges.
    corrections = {PREFIX + key for key in ("232709345", "232716910")}
    checked = 0
    hits = {"SP": 0, "DP": 0}
    print("stem S D abs_gap mode is_sp supplied_ok checked_ok")
    for stem, expected in cases:
        with Image.open(ROOT / (stem + ".png")) as image:
            assert image.size == (1920, 1080)
            binary = mask(image.crop(box))
        s, d = score(binary, st), score(binary, dt)
        mode, is_sp = classify(s, d)
        ok = mode == expected and is_sp == (expected == "SP")
        hits[expected] += int(ok)
        reference = "DP" if stem in corrections else expected
        verified = mode == reference and is_sp == (reference == "SP")
        checked += int(verified)
        print(stem, f"{s:.6f} {d:.6f} {abs(s-d):.6f}", mode, is_sp, ok, verified)
    print(hits, sum(hits.values()), "/", len(cases))
    print("Checked labels", checked, "/", len(cases))
    return int(sum(hits.values()) != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
