"""Static 1080p RGB music-select recognition. No capture or result-screen APIs."""
import ocr_worker
from official_music_sync import MASTER
import difflib
from functools import lru_cache
import gzip
import tempfile
import json
import pickle
import pickletools
import subprocess
from pathlib import Path
import song_identity as identity
import unicodedata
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
        "LEGGENDARIA": (h >= 130) & (h <= 172),
    }
    if dim:
        purple = bands["LEGGENDARIA"] & (s >= 38) & (v >= 32)
        eligible[:, 11:-11] |= purple[:, 11:-11]
    return {key: eligible & band for key, band in bands.items()}


def tight(mask):
    x, y, w, h = cv2.boundingRect(mask)
    return mask[y:y+h, x:x+w]


def normalize(text):
    return identity.loose(text)


CONFUSABLES = str.maketrans({"o": "0", "i": "1", "l": "1", "s": "5"})


@lru_cache(maxsize=4096)
def comparison_key(text):
    return text.translate(CONFUSABLES)


@lru_cache(maxsize=1)
def base_music_table():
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
def music_table():
    base = base_music_table()
    try:
        extra = json.loads((ROOT / "data" / MASTER).read_bytes())
        merged = base.copy()
        for name, rec in extra.items():
            original = base.get(name, {})
            merged[name] = {**rec, **original, "SP": {**rec["SP"], **original.get("SP", {})}}
        return merged
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return base


@lru_cache(maxsize=1)
def catalog():
    return {name: normalize(name) for name in music_table()}


@lru_cache(maxsize=64)
def level_candidates(difficulty, level):
    return frozenset(name for name, data in music_table().items()
                     if str(data.get("SP", {}).get(difficulty)) == str(level))


def short_latin(value):
    return 0 < len(value) <= 4 and value.isascii() and value.isalpha()


def word_prefix(text, name):
    # Preserve casing only as a tie-breaker for clipped whole words.
    visible = unicodedata.normalize("NFKC", text).strip().rstrip(".…").strip()
    full = unicodedata.normalize("NFKC", name)
    return bool(visible and full.startswith(visible) and full[len(visible):len(visible)+1].isspace())


def rank(text, names, preferred=()):
    query = normalize(text)
    if not query:
        return []
    folded = comparison_key(query)
    prefixes = {name for name, target in names.items()
                if target.startswith(query) and len(target) > len(query)}
    compatible = prefixes.intersection(preferred)
    if len(query) >= 6 and len(compatible) > 1:
        boundary = {n for n in compatible if word_prefix(text, n)}
        if len(boundary) == 1:
            compatible = boundary
        elif query not in names.values():
            # Do not substitute an unrelated fuzzy hit for an ambiguous prefix.
            return []
    def score(name, target):
        # Never reinterpret letters as digits or accept a numeric prefix.
        if target.isdecimal():
            return float(query == target and (not preferred or name in preferred))
        if not target:
            return 0.
        # Preserve an exact spelling over a visually similar digit substitution.
        if query == target:
            return 1.0
        if len(target) <= 4 and target.isascii():
            if len(query) != len(target) or short_latin(normalize(name)):
                return 0.
        if name in prefixes:
            if len(query) >= 6 and len(compatible) == 1 and name in compatible:
                return .98
            return 0.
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
    hue, sat, val = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    red = rgb[:, :, 0]
    pink = ((hue >= 145) & (hue <= 178) & (sat >= 45) & (val >= 115)
            & (cv2.subtract(red, rgb[:, :, 1]) > 25))
    # A blue backdrop can have the same minimum channel as the pink fill.
    red_floor = cv2.erode(red, np.ones((13, 13), np.uint8))
    blue = (hue >= 85) & (hue <= 130) & (sat >= 45)
    # Local red excess survives a cyan wave even below the HSV value cutoff.
    excess = cv2.subtract(red, rgb[:, :, 1])
    faint = (hue >= 145) & (hue <= 178) & (excess >= 8) & (val < 150)
    if faint.any():
        local = cv2.adaptiveThreshold(excess, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                      cv2.THRESH_BINARY, 17, -3)
        pink_fill = faint & (local != 0)
    else:
        pink_fill = False
    return pink_fill | (light & ~blue & (low - floor >= 42)) | (pink & (red - red_floor >= 42))


def dim_ink(title):
    # Neutral gray strokes above their local background, excluding colored glow.
    gray = cv2.cvtColor(title, cv2.COLOR_RGB2GRAY)
    contrast = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, np.ones((9, 9), np.uint8))
    mask = (gray >= 32) & (contrast >= 16) & (np.ptp(title, axis=2) <= 38)
    if np.count_nonzero(mask & (gray <= 110)) < 24:
        return np.zeros_like(mask)
    return mask


def dark_title_structure(rgb):
    # Track the ink independently of the moving band behind the letters.
    r, g, b = cv2.split(rgb)
    excess = cv2.subtract(r, g)
    pink = (excess >= 6) & (b > g) & (r >= b) & (r < 150)
    local = cv2.adaptiveThreshold(excess, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                  cv2.THRESH_BINARY, 17, -2)
    return pink & (local != 0)


def purple_digits(rgb):
    # Stretch only purple contrast, so a bright cyan background cannot set the scale.
    r, g, b = cv2.split(rgb)
    hue = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[:, :, 0]
    score = cv2.subtract(cv2.min(r, b), g)
    score[(hue < 130) | (hue > 172) | (score < 4)] = 0
    score[:, :11] = score[:, -11:] = 0
    stretched = cv2.normalize(score, None, 0, 255, cv2.NORM_MINMAX)
    return cv2.threshold(stretched, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]


def read_badge(rgb, dim=False):
    masks = color_masks(rgb, dim=dim)
    ratios = {key: float(mask.mean()) for key, mask in masks.items()}
    peak = max(ratios.values())
    winners = [key for key, value in ratios.items() if value == peak and peak > 0]
    if dim and (not winners or winners == ["LEGGENDARIA"]):
        digits = purple_digits(rgb)
        if cv2.countNonZero(digits) >= 24:
            level, score, gap = match_level(tight(digits))
            if level:
                return dict(difficulty="LEGGENDARIA", difficulty_score=float((digits > 0).mean()),
                            level=level, level_score=score, level_gap=gap)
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
        return ocr_worker.worker.recognize(png)


def warm_ocr():
    try:
        windows_ocr(np.zeros((24, 80), dtype=np.uint8))
    except (OSError, ValueError, subprocess.SubprocessError):
        # Startup is best effort. Real requests retry with a fresh worker.
        pass


def ocr_title(title, debug=None, *, difficulty=None, level=None):
    texts = windows_ocr(title)
    try:
        preferred = level_candidates(difficulty, level) if difficulty and level else ()
    except OSError:
        preferred = ()
    rankings = [rank(texts.get(tag, ""), catalog(), preferred) for tag in ("ja", "en-US")]
    # A second OCR language may see only a few vertical strokes.
    if any(len(normalize(t)) >= 6 for t in texts.values()):
        rankings = [items for items in rankings
                    if not items or not short_latin(normalize(items[0][1]))]
    ranked = max(rankings, default=[], key=lambda items: items[0][0] if items else -1)
    if debug is not None:
        debug.update(raw_ocr={k: str(texts.get(k, ""))[:256] for k in ("ja", "en-US")},
                     candidates=ranked[:3])
    if not ranked:
        return None, None, None
    best, name = ranked[0]
    # Avoid losing inclusive threshold ties to binary subtraction noise.
    gap = round(best - ranked[1][0], 12) if len(ranked) > 1 else best
    accepted = (best >= 0.70 and gap >= MIN_GAP) or (best >= 0.60 and gap >= 0.15)
    if debug is not None:
        debug["prefix"] = accepted and any(
            len(query) >= 6 and query != catalog()[name] and catalog()[name].startswith(query)
            for query in map(normalize, texts.values()))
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
    debug.setdefault("reason", result["method"])
    debug.setdefault("center_ocr", {})
    debug.update(method=result["method"], score=result["title_score"],
                 gap=result["title_gap"], level=result["level"], difficulty=result["difficulty"])
    try:
        path.parent.mkdir(exist_ok=True)
        if title is not None:
            Image.fromarray(title).save(path.with_suffix(".png"))
        path.write_text(json.dumps(debug, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


@lru_cache(maxsize=1)
def center_metadata():
    from textage_auto_fetcher import normalize as index_key
    index = json.loads((ROOT / "data/textage_index.json").read_bytes())
    table = json.loads((ROOT / "center_metadata.json").read_bytes())
    metadata = {name: tuple(normalize(t) for t in table[tag])
            for name in music_table()
            if (tag := index.get(index_key(name), {}).get("tag")) in table}
    for name, rec in music_table().items():
        if rec.get("artist") and rec.get("genre"):
            metadata.setdefault(name, (normalize(rec["genre"]), normalize(rec["artist"])))
    return metadata


def center_read(rgb, colored=False):
    low = rgb.min(axis=2)
    edge = cv2.erode(low, np.ones((21, 21), np.uint8))
    ink = (low >= 135) & (low - edge >= 45)
    if colored:
        red = rgb[:, :, 0]
        floor = cv2.erode(red, np.ones((21, 21), np.uint8))
        ink |= ((red >= 115) & (cv2.subtract(red, rgb[:, :, 1]) > 25)
                & (red - floor >= 45))
    if ink.sum() < 24:
        return set()
    return {normalize(v) for v in windows_ocr(ink.astype(np.uint8)*255).values() if v}


def prefix_consistent(frame, rects, name, difficulty, debug):
    # Only clipped titles pay for extra OCR. Blank panels are not negative evidence.
    metadata = center_metadata().get(name)
    if metadata:
        for part, target in zip(("artist", "genre"), reversed(metadata)):
            values = center_read(crop(frame, rects["center_" + part]))
            debug.setdefault("center_ocr", {})[part] = [s[:48] for s in sorted(values)[:2]]
            if target and values and max(difflib.SequenceMatcher(None, s, target).ratio()
                                         for s in values) < .60:
                return False
    if "center_bpm" in rects:
        values = center_read(crop(frame, rects["center_bpm"]))
        if values:
            try:
                db = json.loads((ROOT / "data/song_db.json").read_bytes())
                bpm = db.get(name, {}).get("SP", {}).get(difficulty, {}).get("bpm")
            except (OSError, ValueError, AttributeError):
                bpm = None
            if bpm and normalize(str(bpm)) not in values:
                return False
    return True


def center_match(frame, rects, difficulty, level, debug=None):
    if level is None and difficulty == "LEGGENDARIA":
        pool = {name for name, data in music_table().items()
                if data.get("SP", {}).get(difficulty) or data.get("leggendaria") in ("SP", "BOTH")}
    else:
        pool = level_candidates(difficulty, level)
    if not pool:
        return None
    def read(part):
        values = {normalize(v) for v in center_read(
            crop(frame, rects["center_" + part]), part == "title") if v}
        values.discard("")
        if debug is not None:
            debug.setdefault("center_ocr", {})[part] = [v[:48] for v in sorted(values)[:2]]
        return values

    titles = read("title")
    exact = [n for n in pool if catalog()[n] and catalog()[n] in titles]
    if len(exact) == 1 and level is not None and difficulty != "LEGGENDARIA" and len(exact[0]) > 1:
        return exact[0], 1.0, 1.0, "center_title"
    # A long unique title is sufficient when the locked badge hides the
    # level. Never override conflicting evidence from the center panel.
    strong = (difficulty == "LEGGENDARIA" and len(exact) == 1
              and len(catalog()[exact[0]]) >= 6)
    genres = read("genre")
    artists = read("artist")
    if not genres or not artists:
        if strong or (len(exact) == 1 and level is not None):
            return exact[0], 1.0, 1.0, "center_title"
        return None

    def score(values, target):
        return max((difflib.SequenceMatcher(None, v, target).ratio()
                    for v in values if v and target), default=0.0)

    metadata = center_metadata()
    if (strong or (len(exact) == 1 and level is not None)) and exact[0] not in metadata:
        return exact[0], 1.0, 1.0, "center_title"
    # A single noisy glyph can match another title exactly.
    pairs = [n for n in pool if n in metadata and metadata[n][0] in genres
             and metadata[n][1] in artists]
    if len(pairs) == 1 and len(pairs[0]) == 1 and level is not None:
        return pairs[0], 1.0, 1.0, "center_metadata"
    if len(exact) == 1 and level is not None and difficulty != "LEGGENDARIA":
        return exact[0], 1.0, 1.0, "center_title"
    if strong and not pairs:
        genre, artist = metadata[exact[0]]
        if max(score(genres, genre), score(artists, artist)) >= .9:
            return exact[0], 1.0, 1.0, "center_title"
    title_scores = {name: score(titles, catalog()[name]) for name in pool if name in metadata}
    use_title = max(title_scores.values(), default=0) >= .80
    ranked = []
    for name in pool:
        if name in metadata:
            genre, artist = metadata[name]
            g, a = score(genres, genre), score(artists, artist)
            pair = (g + a) / 2
            # A near title can break a genre/artist tie, never replace either field.
            combined = .75 * pair + .25 * title_scores[name] if use_title else pair
            ranked.append((combined, min(g, a), name))
    if ranked:
        ranked.sort(reverse=True)
        top, weaker, name = ranked[0]
        gap = top - (ranked[1][0] if len(ranked) > 1 else 0)
        if top >= 0.90 and weaker >= 0.82 and gap >= 0.08 and (not exact or name in exact):
            return name, top, gap, "center_metadata"
    return None


def screen_words(rgb):
    # Skip blank regions, including a fully covered header.
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if np.ptp(gray) < 45:
        return ""
    try:
        return " ".join(center_read(rgb))
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def music_select_screen(frame, badge):
    # A shared SP badge or a partial SELECT heading is never sufficient.
    if not badge.get("difficulty"):
        return False
    header = screen_words(frame[:122, :840])
    if any(word in header for word in ("modeselect", "odeselect", "standard", "class")) or "mode" in header.split():
        return False
    level = badge.get("level")
    locked = badge["difficulty"] == "LEGGENDARIA"
    # Look for additional title rows on either side of the highlighted row.
    rows = 0
    for y in (405, 460, 570, 625):
        strip = frame[y:y+42, 1310:1810]
        low = strip.min(axis=2)
        edges = cv2.Canny(low, 60, 150)
        if np.count_nonzero(edges) >= 100 and np.count_nonzero(low > 135) >= 60:
            rows += 1
    if "musicselect" not in header:
        # When the first word is covered, check the central mode choices.
        choices = screen_words(cv2.resize(frame[235:815, 180:1200], (510, 290)))
        if any(word in choices for word in ("standard", "class", "modeselect", "odeselect")):
            return False
    return bool(level or locked or rows >= 2)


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
    if mode not in ("SP", "DP"):
        return result

    row = crop(img_rgb, rects["selected_row"])
    parts = rects["selected_row_subrects"]
    badge_rgb = crop(row, parts["level_badge"])
    badge_result = read_badge(badge_rgb)
    if not badge_result.get("level"):
        relaxed = read_badge(badge_rgb, dim=True)
        if ((relaxed.get("level") or relaxed.get("difficulty") == "LEGGENDARIA")
                and badge_result.get("difficulty", relaxed["difficulty"]) == relaxed["difficulty"]):
            badge_result = relaxed
    if not music_select_screen(img_rgb, badge_result):
        result.update(playmode=None, is_sp=False,
                      method="no_level" if badge_result.get("difficulty") and not badge_result.get("level") else "not_music_select")
        return result
    if not sp:
        return result
    result.update(badge_result)

    title = crop(row, parts["song_title"])
    ink = tight(title_ink(title).astype(np.uint8) * 255)
    debug = dict(raw_ocr=None, candidates=[])
    dim = None if ink.size else dim_ink(title)
    if result["level"] is None and result["difficulty"] == "LEGGENDARIA":
        result["method"] = "no_level"
    elif not ink.size and not dim.any():
        result["method"] = "no_title"
    else:
        if ink.size and ink.shape[1] < SHORT_WIDTH:
            glyph = cv2.resize(255 - ink, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
            name, score, gap = match(glyph, TEMPLATES / "titles_short")
            if name and not normalize(name).isdecimal() and not short_latin(normalize(name)):
                result.update(songname=name, title_score=score, title_gap=gap, method="short_template")
                return result
        if result["level"] is None:
            result["method"] = "no_level"
            debug["reason"] = "level_none"
            log_hold(result, debug, None)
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
            if name and debug.get("prefix") and not prefix_consistent(
                    img_rgb, rects, name, result["difficulty"], debug):
                name = None
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, pickle.UnpicklingError) as exc:
            reason = str(exc) if isinstance(exc, ocr_worker.OcrUnavailable) else type(exc).__name__
            result["error"] = f"OCR: {reason}"
            result["method"] = "ocr_error"
        else:
            result.update(songname=name, title_score=score, title_gap=gap,
                          method="ocr_fuzzy" if name else "ocr_rejected")
    if (result["songname"] and result["level"] and ink.size and ink.shape[1] < SHORT_WIDTH):
        try:
            hit = center_match(img_rgb, rects, result["difficulty"], result["level"], debug)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, pickle.UnpicklingError):
            hit = None
        if hit and len(hit[0]) == 1 and hit[3] == "center_metadata" and hit[1] == 1:
            result.update(songname=hit[0], title_score=hit[1], title_gap=hit[2], method=hit[3])
    if not result["songname"]:
        missing = result["level"] is None
        debug["reason"] = "level_none" if missing else result["method"]
        if ((result["method"] in ("ocr_rejected", "no_title", "ocr_error") and not missing)
                or (missing and result["difficulty"] == "LEGGENDARIA")):
            try:
                hit = center_match(img_rgb, rects, result["difficulty"], result["level"], debug)
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, pickle.UnpicklingError):
                hit = None
            if hit:
                name, score, gap, method = hit
                result.pop("error", None)
                if missing:
                    known = music_table()[name]["SP"].get(result["difficulty"])
                    result["level"] = int(known) if known else None
                result.update(songname=name, title_score=score, title_gap=gap, method=method)
                return result
            debug["right_reason"] = debug["reason"]
            debug["reason"] = "center_rejected"
        log_hold(result, debug, None if missing else title)
    return result


if __name__ == "__main__":
    with Image.open(ROOT / "debug_select_1080p.png") as source:
        print(json.dumps(recognize_select_image(np.array(source.convert("RGB"))), indent=2))

