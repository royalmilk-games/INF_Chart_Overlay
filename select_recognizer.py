"""Static 1080p RGB music-select recognition. No capture or result-screen APIs."""
import os
import difflib
import unicodedata
from functools import lru_cache
import gzip
import tempfile
import json
import pickle
import pickletools
import sys
import subprocess
from pathlib import Path
from app_paths import runtime_root

import cv2
import numpy as np
from PIL import Image, ImageOps

ROOT = runtime_root()
TEMPLATES = ROOT / "templates"
MIN_SCORE = 0.85
MIN_GAP = 0.05
SHORT_WIDTH = 120  # native pixels, before 3x enlargement


def crop(image, box):
    x, y, right, bottom = box
    if not (0 <= x < right <= image.shape[1] and 0 <= y < bottom <= image.shape[0]):
        raise ValueError(f"Invalid rectangle {box}")
    return image[y:bottom, x:right]


def color_masks(rgb, *, dim=False):
    h, s, v = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV).transpose(2, 0, 1)
    eligible = (s >= 45) & (v >= 52) if dim else (s >= 75) & (v >= 175)
    eligible[:, :11] = eligible[:, -11:] = False
    bands = {
        "ANOTHER": (h <= 7) | (h >= 173),
        "HYPER": (h >= 8) & (h <= 35),
        "NORMAL": (h >= 90) & (h <= 115) & (v >= (52 if dim else 210)),
        "BEGINNER": (h >= 40) & (h <= 85),
        "LEGGENDARIA": (h >= 145) & (h <= 172),
    }
    return {key: eligible & band for key, band in bands.items()}


def tight(mask):
    x, y, w, h = cv2.boundingRect(mask)
    return mask[y:y+h, x:x+w]


PS = r"""
# Decode a single in-memory PNG; emit only JSON.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing
$engineType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$languages = @($engineType::AvailableRecognizerLanguages)

if (!$languages.Count) { throw 'No OCR languages available' }
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
} | Select-Object -First 1

function Wait-OcrOperation($operation, [type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}

function Read-OcrImage($stream) {
    $stream.Position = 0
    $random = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($stream)
    try {
        $decoder = Wait-OcrOperation ($decoderType::CreateAsync($random)) $decoderType
        $bitmap = Wait-OcrOperation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
        try {
            foreach ($tag in 'ja','en-US') {
                $language = $languages | Where-Object { $_.LanguageTag -eq $tag }
                if (!$language) { throw "Missing language $tag" }
                $engine = $engineType::TryCreateFromLanguage($language)
                $result = Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) $resultType
                $outputs[$tag] = [string]$result.Text
            }
        } finally { $bitmap.Dispose() }
    } finally { $random.Dispose() }
}
$png = [IO.File]::ReadAllBytes($env:INF_OCR_PNG)
$outputs = @{}
Read-OcrImage ([IO.MemoryStream]::new($png))
$outputs | ConvertTo-Json -Compress
"""


def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


CONFUSABLES = str.maketrans({"o": "0", "i": "1", "l": "1", "s": "5"})


@lru_cache(maxsize=4096)
def comparison_key(text):
    return text.translate(CONFUSABLES)


@lru_cache(maxsize=1)
def music_table():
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
    return names


@lru_cache(maxsize=1)
def catalog():
    return {name: normalize(name) for name in music_table()}


@lru_cache(maxsize=64)
def level_candidates(difficulty, level):
    return frozenset(name for name, data in music_table().items()
                     if str(data.get("SP", {}).get(difficulty)) == str(level))


def rank(text, names, preferred=()):
    query = normalize(text)
    if not query:
        return []
    folded = comparison_key(query)
    def score(name, target):
        # Preserve an exact spelling over a visually similar digit substitution.
        if query == target:
            return 1.0
        if len(query) >= 2 and folded == comparison_key(target):
            value = 0.94
        else:
            value = difflib.SequenceMatcher(None, query, target).ratio()
        return value if not preferred or name in preferred else max(0., value - 0.08)

    return sorted(((score(name, target), name) for name, target in names.items()), reverse=True)


def centered(glyph):
    # Keep digit proportions and the relative spacing of two-digit levels.
    h, w = glyph.shape
    canvas = np.zeros((42, 72), np.uint8)
    y, x = (42-h)//2, (72-w)//2
    canvas[y:y+h, x:x+w] = glyph
    return canvas


def similarity(image, ref):
    return float(cv2.matchTemplate(image, ref, cv2.TM_CCOEFF_NORMED).max())


@lru_cache(maxsize=14)
def reference(folder, label):
    with Image.open(TEMPLATES / folder / f"{label}.png") as image:
        ref = np.array(image.convert("L"))
    if not np.ptp(ref):
        raise ValueError("Constant template")
    return centered(ref) if folder == "levels" else ref


def playmode(binary):
    if binary.shape != (81, 138):
        return None
    s, d = [similarity(binary, reference("playmode", key)) for key in "SD"]
    if s >= 0.85 and s - d >= 0.15:
        return "SP"
    if d >= 0.85 and d - s >= 0.15:
        return "DP"
    return None


def match_level(digits):
    if not digits.size:
        return None, None, None
    query = centered(digits)
    scores = sorted(((similarity(query, reference("levels", n)), n)
                     for n in range(1, 13)), reverse=True)
    best, level = scores[0]
    gap = best - scores[1][0]
    return level if best >= 0.72 and gap >= MIN_GAP else None, best, gap


def title_ink(title):
    # Light fill (including tinted lettering) with a dark outline.
    rgb = title[:, :, :3]
    low = rgb.min(axis=2)
    high = rgb.max(axis=2)
    light = (low > 110) | ((low >= 75) & (high >= 160) & (high - low <= 130))
    # Ignore broad, bright bands without a local dark edge.
    floor = cv2.erode(low, np.ones((13, 13), np.uint8))
    return light & (low - floor >= 42)


def dim_ink(title):
    # Neutral gray strokes above their local background, excluding colored glow.
    gray = cv2.cvtColor(title, cv2.COLOR_RGB2GRAY)
    contrast = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, np.ones((9, 9), np.uint8))
    mask = (gray >= 32) & (contrast >= 16) & (np.ptp(title, axis=2) <= 38)
    if np.count_nonzero(mask & (gray <= 110)) < 24:
        return np.zeros_like(mask)
    return mask


def read_badge(rgb, dim=False):
    masks = color_masks(rgb, dim=dim)
    ratios = {key: float(mask.mean()) for key, mask in masks.items()}
    peak = max(ratios.values())
    winners = [key for key, value in ratios.items() if value == peak and peak > 0]
    if len(winners) != 1:
        return {}
    difficulty = winners[0]
    kernel = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    binary = cv2.morphologyEx(masks[difficulty].astype(np.uint8)*255, cv2.MORPH_CLOSE, kernel)
    level, score, gap = match_level(tight(binary))
    return dict(difficulty=difficulty, difficulty_score=peak,
                level=level, level_score=score, level_gap=gap)


def windows_ocr(title):
    # Remove the animated dark band before enlarging the light lettering.
    mask = title if title.ndim == 2 else np.where(title_ink(title), 255, 0).astype(np.uint8)
    gray = ImageOps.invert(Image.fromarray(mask))
    with tempfile.TemporaryDirectory(prefix="inf_ocr_") as tmp:
        png = Path(tmp) / "title.png"
        gray.resize((gray.width*3, gray.height*3), Image.Resampling.BICUBIC).save(png)
        raw = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS],
            env={**os.environ, "INF_OCR_PNG": str(png)}, stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            timeout=30, stderr=subprocess.PIPE)
    return json.loads(raw.decode("utf-8-sig"))


def ocr_title(title, debug=None, *, difficulty=None, level=None):
    texts = windows_ocr(title)
    try:
        preferred = level_candidates(difficulty, level) if difficulty and level else ()
    except OSError:
        preferred = ()
    rankings = [rank(texts[tag], catalog(), preferred) for tag in ("ja", "en-US")]
    ranked = max(rankings, key=lambda items: items[0][0] if items else -1)
    if debug is not None:
        debug.update(raw_ocr={k: str(texts[k])[:256] for k in ("ja", "en-US")},
                     candidates=ranked[:3])
    if not ranked:
        return None, None, None
    best, name = ranked[0]
    # Avoid losing inclusive threshold ties to binary subtraction noise.
    gap = round(best - ranked[1][0], 12) if len(ranked) > 1 else best
    accepted = (best >= 0.70 and gap >= MIN_GAP) or (best >= 0.60 and gap >= 0.15)
    return name if accepted else None, best, gap


def match(glyph, folder):
    scores = {}
    if glyph.size and np.ptp(glyph):
        for path in folder.glob("*.png"):
            with Image.open(path) as image:
                ref = np.array(image.convert("L"))
            h, w = ref.shape
            aspect = glyph.shape[1] * h / (glyph.shape[0] * w)
            if not 0.8 <= aspect <= 1.25 or not np.ptp(ref):
                continue
            aligned = cv2.resize(glyph, (w, h), interpolation=cv2.INTER_NEAREST)
            if not np.ptp(aligned):
                continue
            score = cv2.matchTemplate(aligned, ref, cv2.TM_CCOEFF_NORMED)
            scores[path.stem] = float(score[0, 0])
    if not scores:
        return None, None, None
    order = sorted(scores, key=scores.get, reverse=True)
    best = scores[order[0]]
    gap = best - scores[order[1]] if len(order) > 1 else None
    accepted = best >= MIN_SCORE and (gap is None or gap >= MIN_GAP)
    return order[0] if accepted else None, best, gap


def log_hold(result, debug, title):
    path = ROOT / "data/debug_ocr_hold.log"
    debug.update(method=result["method"], score=result["title_score"],
                 gap=result["title_gap"], level=result["level"], difficulty=result["difficulty"])
    try:
        path.parent.mkdir(exist_ok=True)
        Image.fromarray(title).save(path.with_suffix(".png"))
        path.write_text(json.dumps(debug, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def recognize_select_image(img_rgb):
    rects = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf-8"))
    if (not isinstance(img_rgb, np.ndarray) or img_rgb.dtype != np.uint8
            or img_rgb.shape != (1080, 1920, 3) or rects["resolution"] != [1920, 1080]):
        raise ValueError("Expected 1920x1080 RGB uint8")
    badge = crop(img_rgb, rects["sp_badge"])
    r, g, b = badge[10:91].transpose(2, 0, 1)
    binary = ((r < 80) & (g > 180) & (b > 180)).astype(np.uint8) * 255
    cyan = float((binary > 0).mean())
    white = float(((r > 210) & (g > 210) & (b > 210)).mean())
    mode = playmode(binary)
    sp = mode == "SP"
    result = dict(playmode=mode, is_sp=sp, cyan_ratio=cyan,
                  white_ratio=white, difficulty=None, difficulty_score=None,
                  level=None, level_score=None, level_gap=None, songname=None, title_score=None,
                  title_gap=None, method="not_sp")
    if not sp:
        return result

    row = crop(img_rgb, rects["selected_row"])
    parts = rects["selected_row_subrects"]
    badge_rgb = crop(row, parts["level_badge"])
    badge_result = read_badge(badge_rgb)
    if not badge_result.get("level"):
        relaxed = read_badge(badge_rgb, dim=True)
        if relaxed.get("level") and badge_result.get("difficulty", relaxed["difficulty"]) == relaxed["difficulty"]:
            badge_result = relaxed
    result.update(badge_result)

    title = crop(row, parts["song_title"])
    ink = tight(title_ink(title).astype(np.uint8) * 255)
    debug = dict(raw_ocr=None, candidates=[])
    dim = None if ink.size else dim_ink(title)
    if not ink.size and not dim.any():
        result["method"] = "no_title"
    else:
        if ink.size and ink.shape[1] < SHORT_WIDTH:
            glyph = cv2.resize(255 - ink, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
            name, score, gap = match(glyph, TEMPLATES / "titles_short")
            if name:
                result.update(songname=name, title_score=score, title_gap=gap, method="short_template")
                return result
        if result["level"] is None:
            result["method"] = "no_level"
            return result
        try:
            hints = dict(difficulty=result["difficulty"], level=result["level"])
            name = score = gap = None
            if ink.size:
                name, score, gap = ocr_title(title, debug, **hints)
            if not name:
                if dim is None:
                    dim = dim_ink(title)
                if dim.any():
                    name, score, gap = ocr_title(dim.astype(np.uint8) * 255, debug, **hints)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, pickle.UnpicklingError) as exc:
            result["error"] = f"OCR: {type(exc).__name__}"
            result["method"] = "ocr_error"
        else:
            result.update(songname=name, title_score=score, title_gap=gap,
                          method="ocr_fuzzy" if name else "ocr_rejected")
    if not result["songname"]:
        log_hold(result, debug, title)
    return result


if __name__ == "__main__":
    with Image.open(ROOT / "debug_select_1080p.png") as source:
        print(json.dumps(recognize_select_image(np.array(source.convert("RGB"))), indent=2))

