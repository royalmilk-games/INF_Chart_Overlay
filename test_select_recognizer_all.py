"""Regression checks on the fixed set of 20 screenshots."""
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
import select_recognizer as sr

ROOT = Path(__file__).resolve().parent
SP = {
    "debug_select_1080p": ("ANOTHER", 12, "A"),
    "232628462": ("HYPER", 6, "A MINSTREL ～ ver. short-scape ～"),
    "232645426": ("ANOTHER", 9, "リメンバーリメンバー"),
    "232658356": ("ANOTHER", 12, "ASIAN VIRTUAL REALITIES (MELTING TOGETHER IN DAZZLING DARKNESS)"),
    "232702888": ("NORMAL", 5, "♥LOVE2 シュガ→♥"),
    "234413994": ("NORMAL", 1, "quick master (reform version)"),
    "234430317": ("NORMAL", 2, "Alpheratz"),
    "234434712": ("NORMAL", 3, "A MINSTREL ～ ver. short-scape ～"),
    "234438411": ("NORMAL", 4, "Acid Pumper"),
    "234448035": ("HYPER", 7, "airflow -dreaming of the sky- Game Edition"),
    "234456565": ("HYPER", 8, "AGAiN"),
    "234515668": ("LEGGENDARIA", 9, None),
    "234517301": ("LEGGENDARIA", 10, "Burning Heat! (Full Option Mix)"),
    "234519201": ("LEGGENDARIA", 11, "Golden Palms"),
    "234524191": ("LEGGENDARIA", 12, None),
    "234503563": ("HYPER", 10, "Aftermath"),
}
DP = ("232709345", "232716910", "234942022", "234946925")
FIELDS = "playmode is_sp difficulty level level_score songname title_score title_gap method".split()


def excluded(rgb):
    with (patch.object(sr, "color_masks", side_effect=AssertionError),
          patch.object(sr, "match_level", side_effect=AssertionError),
          patch.object(sr, "windows_ocr", side_effect=AssertionError)):
        r = sr.recognize_select_image(rgb)
    assert r["is_sp"] is False and all(r[k] is None for k in FIELDS[2:-1])
    return r


def main():
    assert excluded(np.zeros((1080, 1920, 3), np.uint8))["playmode"] is None
    failures = []
    print("file", *FIELDS, "result", sep=" | ")
    for key in (*DP, *SP):
        stem = "iidx_infinitas_20261220" + key if key.isdigit() else key
        with Image.open(ROOT / (stem + ".png")) as image:
            rgb = np.array(image.convert("RGB"))
        if key in DP:
            r = excluded(rgb)
            ok = r["playmode"] == "DP"
        else:
            r = sr.recognize_select_image(rgb)
            difficulty, level, name = SP[key]
            names = [name, None] if key == "234456565" else [name]
            ok = (r["playmode"] == "SP" and r["is_sp"] is True
                  and r["difficulty"] == difficulty and r["level"] == level
                  and r["songname"] in names and r["method"] != "ocr_error")
        if not ok:
            failures.append(key)
        print(key, *(f"{v:.5f}" if isinstance(v, float) else str(v)
                     for v in (r[k] for k in FIELDS)), "PASS" if ok else "FAIL",
              sep=" | ", flush=True)
    print("Failures:", failures)
    return int(bool(failures))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
