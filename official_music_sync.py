"""Offline reconciliation and conditional refresh of the official INFINITAS list."""
from collections import defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import os
import re
import tempfile
import threading
import unicodedata
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from import_textage_index import SP_COLUMNS, decode, parse, parse_actbl
from textage_auto_fetcher import normalize

URL = "https://p.eagate.573.jp/game/infinitas/2/music/index.html"
CACHE = "infinitas_music_official.html"
META = "infinitas_official_meta.json"
REPORT = "infinitas_reconcile_report.json"
MASTER = "infinitas_music_supplement.json"
LOCK = threading.RLock()
OLD = str.maketrans("氣驅劍國戀櫻龍眞鐵廣學樂藥萬圓關黑點靈靜殘滿燒獨獸發禮經繪繼續聲聽舊藝覺變轉邊澤濱",
                    "気駆剣国恋桜竜真鉄広学楽薬万円関黒点霊静残満焼独獣発礼経絵継続声聴旧芸覚変転辺沢浜")


class MusicPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.songs = {}
        self.leg = {}
        self.pack = self.section = ""
        self.new = False
        self.field = None
        self.table = False
        self.cells = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "div" and "cat" in attr.get("class", "").split():
            self.section = attr.get("id", "")
            self.new = self.section == "newsong" or (self.new and not self.section)
        if tag == "table":
            self.table = True
        if tag == "tr":
            self.cells = []
        if tag in ("strong", "h2", "h3", "caption") or (tag == "td" and self.table):
            self.field, self.parts = tag, []

    def handle_data(self, text):
        if self.field:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag == self.field:
            value = " ".join("".join(self.parts).split())
            if tag == "td":
                self.cells.append(value)
            else:
                self.pack = value
            self.field = None
        if tag == "table":
            self.table = False
        if tag != "tr" or not self.table or len(self.cells) != 2:
            return
        name, artist = self.cells
        if not name or not artist:
            return
        if self.section == "leg" or "LEGGENDARIA" in self.pack.upper():
            side = re.search(r"\s*[(（](SP|DP)\s+LEGGENDARIA[)）]$", name, re.I)
            self.leg[name[:side.start()] if side else name] = {
                "side": side[1].upper() if side else "BOTH", "pack": artist}
        else:
            song = self.songs.setdefault(name, {"artist": artist, "packs": []})
            if self.new and "新規追加曲" not in song["packs"]:
                song["packs"].append("新規追加曲")
            if self.pack and self.pack not in song["packs"]:
                song["packs"].append(self.pack)


def parse_official(raw):
    page = MusicPage()
    page.feed(decode(raw)[0])
    page.close()
    if not page.songs or page.table:
        raise ValueError("公式一覧が空または不完全です")
    return page.songs, page.leg


def load(path, default=None):
    return json.loads(path.read_text("utf-8-sig")) if path.exists() else default


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def save(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() == raw:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(raw)
    stage = Path(tmp.name)
    try:
        if stage.read_bytes() != raw:
            raise OSError("staging mismatch")
        os.replace(stage, path)
        if path.read_bytes() != raw:
            raise OSError("readback mismatch")
    finally:
        stage.unlink(missing_ok=True)


def variant(title):
    text = normalize(title).translate(OLD).translate(str.maketrans(
        {"и":"n", "ʞ":"k", "ꓘ":"k", "ə":"e", "ә":"e", "ø":"o", "æ":"ae", "§":"ss"}))
    return "".join(c for c in unicodedata.normalize("NFKD", text) if c.isalnum())


def table_data(root, sources=None):
    center, pages = {}, {}
    if sources is None:
        paths = [root / name for name in ("titletbl.js", "actbl.js")]
        if not all(p.is_file() for p in paths):
            return {}, {}, {}
        sources = [p.read_bytes() for p in paths]
    for title, entry in parse(decode(sources[0])[0], center=center):
        pages[entry["tag"]] = (title, entry)
    return pages, parse_actbl(decode(sources[1])[0]), center


def reconcile(root, songs, leg, sources=None):
    from select_recognizer import base_music_table
    data = root / "data"
    base = base_music_table()
    index = load(data / "textage_index.json", {})
    extra = load(data / MASTER, {})
    pages, levels, center = table_data(root, sources)
    by_form, by_tag, music_forms = defaultdict(set), defaultdict(set), defaultdict(set)
    for tag, (key, entry) in pages.items():
        if not key.endswith("†"):
            by_form[variant(key)].add(tag)
    for name in base:
        music_forms[variant(name)].add(name)
        if normalize(name) in index:
            by_tag[index[normalize(name)]["tag"]].add(name)
    leg_forms = {variant(k): v["side"] for k, v in leg.items()}
    unresolved, added, flags, variants = [], [], [], {}
    before = len(index)
    prior = set(extra)
    for title, info in songs.items():
        key, form = normalize(title), variant(title)
        entry = index.get(key)
        names = music_forms[form] if form else set()
        name = title if title in base else next(iter(names)) if len(names) == 1 else title
        entry = entry or index.get(normalize(name))
        tags = by_form[form] if form else set()
        if tags and not entry:
            if len(tags) > 1:
                tags = {t for t in tags if variant(center[t][1]) == variant(info["artist"])}
            if len(tags) == 1:
                entry = pages[next(iter(tags))][1]
        tag = entry["tag"] if entry else None
        if name not in base and len(by_tag[tag]) == 1:
            name = next(iter(by_tag[tag]))
        if name != title:
            variants[title] = name
        if name not in base:
            added.append(name)
        if not entry or (pages and tag not in pages):
            unresolved.append(title)
        if entry:
            index.setdefault(key, entry)
            index.setdefault(normalize(name), entry)
        row = levels.get(tag)
        existing = base.get(name, {}).get("SP", {})
        side = leg_forms.get(form) if form else leg.get(title, {}).get("side")
        sp = {}
        if row:
            for diff, col in SP_COLUMNS.items():
                if name in base and diff != "LEGGENDARIA":
                    continue
                if diff == "LEGGENDARIA" and side not in ("SP", "BOTH"):
                    continue
                if 1 <= row[col] <= 12 and diff not in existing:
                    sp[diff] = str(row[col])
        if side in ("SP", "BOTH") and not existing.get("LEGGENDARIA"):
            flags.append(name)
        if name not in base or side or name != title or sp or not entry:
            rec = extra.setdefault(name, {"SP": {}})
            rec["SP"].update(sp)
            rec.update(info, official_title=title, leggendaria=side)
            if not entry:
                rec["pending_index"] = True
            else:
                rec.pop("pending_index", None)
            if tag in center:
                rec["genre"] = center[tag][0]
    report = dict(official_total=len(songs), existing=len(songs)-len(added), added=len(added),
                  new_titles=added, index_added=len(index)-before, unresolved=unresolved,
                  leggendaria=leg, missing_flags=flags, aliases=variants, songs=songs)
    if len(index) > before or not (data / "textage_index.json").exists():
        save(data / "textage_index.json", encoded(index))
    save(data / MASTER, encoded(extra))
    save(data / REPORT, encoded(report))
    return report, len(set(added) - prior)


def refresh_tables(root, fetch):
    # Only called by an enabled Textage fetch for a pending official candidate.
    with LOCK:
        raw = (root / "data" / CACHE).read_bytes()
        sources = [fetch("https://textage.cc/score/" + n) for n in ("titletbl.js", "actbl.js")]
        reconcile(root, *parse_official(raw), sources=sources)
        invalidate()


def invalidate():
    import select_recognizer as sr
    for fn in (sr.music_table, sr.catalog, sr.level_candidates, sr.center_metadata):
        fn.cache_clear()


def sync(root, cfg, manual=False, *, opener=None, now=None):
    with LOCK:
        data = Path(root) / "data"
        meta = load(data / META, {})
        cache = data / CACHE
        now = now or datetime.now(timezone.utc)
        if not manual:
            if not cfg.get("auto_sync_official_music", True):
                return "自動同期は無効です"
            last = meta.get("last_checked_at")
            if cache.exists() and last and (now - datetime.fromisoformat(last)).total_seconds() < max(
                    0, int(cfg.get("official_sync_interval_days", 7))) * 86400:
                return "更新間隔内です"
        headers = {}
        if cache.exists():
            for key, field in (("etag", "If-None-Match"), ("last_modified", "If-Modified-Since")):
                if meta.get(key):
                    headers[field] = meta[key]
        try:
            response = (opener or urlopen)(Request(URL, headers=headers), timeout=10)
        except HTTPError as exc:
            if exc.code != 304:
                raise
            response = exc
        with response:
            if response.status == 304 and cache.exists():
                meta["last_checked_at"] = now.isoformat()
                save(data / META, encoded(meta))
                return "更新なし"
            if response.status != 200:
                raise ValueError("公式一覧のHTTP応答が不正です")
            raw = response.read(4000001)
            if len(raw) > 4000000:
                raise ValueError("公式一覧のサイズが不正です")
            songs, leg = parse_official(raw)
            if meta.get("song_count", 0) > 1000 and (
                    len(songs) < meta["song_count"] * .8 or not leg):
                raise ValueError("公式一覧の一部が欠落しています")
            changed = not cache.exists() or cache.read_bytes() != raw
            count = 0
            if changed or not (data / MASTER).exists() or not (data / REPORT).exists():
                _, count = reconcile(Path(root), songs, leg)
                if changed:
                    save(cache, raw)
                invalidate()
            save(data / META, encoded(dict(etag=response.headers.get("ETag"),
                 last_modified=response.headers.get("Last-Modified"),
                 last_checked_at=now.isoformat(), song_count=len(songs))))
            return f"新規追加 {count} 件" if changed or count else "更新なし"

