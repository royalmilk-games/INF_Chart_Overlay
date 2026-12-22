"""Single-worker Textage import. Feed request() from the recognition poll."""
from concurrent.futures import Future
import json
from pathlib import Path
from app_paths import runtime_root
import re
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request

from import_textage_html import extract_all, write_db


# These titles denote different songs depending on capitalization.
CASE_TITLES = {"shooting star", "take me higher", "zenith"}


def normalize(name):
    text = unicodedata.normalize("NFKC", name).strip()
    folded = text.casefold()
    return text if folded in CASE_TITLES else folded


def aliases(title):
    # Keep exact keys for identity. Relax punctuation only for page lookup.
    text = normalize(title).translate(str.maketrans("“”’", "\"\"'"))
    text = "".join(c for c in unicodedata.normalize("NFKD", text)
                   if not c.isspace() and not unicodedata.combining(c)
                   and c not in "♥♡☆★♪♫†‡・·~〜∼❤︎️")
    text = text.replace("æ", "ae").replace("œ", "oe")
    return {text.replace("§", s) for s in ("ss", "s")} - {""}


def lookup_key(key, index):
    key = normalize(key)
    if key in index:
        return key
    if key.casefold() in CASE_TITLES:
        return key
    # The local version 14 table omits this subtitle. Prefer an exact entry.
    if key == "crossroad ~left story~" and key not in index:
        page = index.get("crossroad", {})
        if page.get("tag") == "crosroad" and page.get("version_dir") == "14":
            return "crossroad"
    forms = aliases(key)
    pages = {}
    for name, entry in index.items():
        # A suffix dagger can denote a separate LEGGENDARIA page.
        if name.endswith("†") and not key.endswith("†"):
            continue
        if forms & aliases(name):
            pages[(entry["version_dir"], entry["tag"])] = name
    return next(iter(pages.values())) if len(pages) == 1 else key


def matches_title(title, key, index):
    actual = normalize(title)
    if actual == key:
        return True
    if actual in index and key in index:
        return all(index[actual][field] == index[key][field] for field in ("version_dir", "tag"))
    if not aliases(actual) & aliases(key):
        return False
    page = lookup_key(key, index)
    other = lookup_key(actual, index)
    return page in index and other in index and index[page] == index[other]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_html(url):
    req = urllib.request.Request(url, headers={"User-Agent": "INF-Chart-Overlay/1.0"})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=5) as response:
        return response.read(4_000_001)


def decode(raw):
    if not isinstance(raw, bytes) or len(raw) > 4_000_000:
        raise ValueError("Invalid HTML payload")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp932")


class TextageAutoFetcher:
    def __init__(self, root, on_complete=None, *, fetch_fn=fetch_html,
                 clock=time.monotonic, debounce_sec=0.6, cooldown_sec=1.0):
        self.data = runtime_root(root) / "data"
        self.db = self.data / "song_db.json"
        self.on_complete = on_complete
        self.fetch_fn = fetch_fn
        self.clock = clock
        self.debounce = debounce_sec
        self.cooldown = cooldown_sec
        self.pending = None
        self._local_miss = False
        self._network_ready = False
        self.worker = None
        self._running = False
        self._queued = None
        self.status = "待機中"
        self.failure_messages = {}
        self.failed = {}
        self.done = set()
        self.next_fetch = 0
        self.timeout = 5.0
        self._http_deadline = None
        self.lock = threading.Lock()

    def display_state(self):
        with self.lock:
            remaining = None
            if self.pending and self.pending[2]:
                if self.status.startswith("取得中:"):
                    remaining = self._http_deadline - self.clock()
                elif self._local_miss and self.status.startswith("待機中"):
                    remaining = max(self.since + self.debounce, self.next_fetch,
                                    self._http_deadline or 0) - self.clock()
            return self.status, remaining

    def _download(self, url):
        # Only the serial worker can parse or commit. Late HTTP replies are inert.
        result = Future()
        def read():
            try:
                result.set_result(self.fetch_fn(url))
            except Exception as exc:
                result.set_exception(exc)
        threading.Thread(target=read, daemon=True).start()
        return result.result(timeout=max(0, self._http_deadline - self.clock()))

    def cancel(self):
        with self.lock:
            self.pending = None
            self._queued = None
            if self.status.startswith(("待機中", "取得中:", "解析中:")):
                self.status = "待機中"

    def request(self, song, diff, *, enabled=False):
        """Repeat while selection is stable. OFF permits only explicit local imports."""
        key = normalize(song)
        target = (key, diff, enabled is True)
        with self.lock:
            now = self.clock()
            changed = target != self.pending
            if changed:
                self._queued = None
                self.pending, self.since = target, now
                self._local_miss = self._network_ready = False
                if key in self.failed:
                    self.status = self.failure_messages[key]
                elif (key, diff) in self.done:
                    self.status = f"取得完了: {song}"
                else:
                    self.status = f"待機中（滞在待ち）: {song}" if enabled and key and diff else "待機中"
            if not key or not diff or key in self.failed or (key, diff) in self.done:
                return
            # Disk reads need no debounce. A queued selection may already have
            # settled by the time the previous HTTP call returns.
            remaining = max(self.since + self.debounce, self.next_fetch) - now
            self._network_ready = enabled is True and remaining <= 0
            delay = remaining if enabled and remaining > 0 else None
            if self._local_miss and not self._network_ready:
                return delay
            # Keep the same tuple object for repeated observations. A -> B -> A
            # creates a fresh identity, even though the values compare equal.
            if self._running:
                if changed or (self._local_miss and self._network_ready):
                    self._queued = (self.pending, song)
                return delay
            self._queued = (self.pending, song)
            self.worker = threading.Thread(target=self._drain, daemon=True)
            self._running = True
            try:
                self.worker.start()
            except Exception as exc:
                self._running = False
                self._queued = None
                self.failed[key] = type(exc).__name__
                self.status = self.failure_messages[key] = f"失敗: {song} (起動 / {type(exc).__name__})"
            return delay

    def _drain(self):
        while True:
            with self.lock:
                if self._queued is None:
                    self._running = False
                    return
                target, song = self._queued
                self._queued = None
                key, diff, enabled = target
                if key in self.failed or (key, diff) in self.done:
                    if self.pending is target:
                        self.status = self.failure_messages.get(key, f"取得完了: {song}")
                    continue
                self._network_ready = enabled and self.clock() >= max(
                    self.since + self.debounce, self.next_fetch)
            try:
                self._run(target, song)
            except Exception:
                # An observer can fail after a successful import. Do not strand
                # the queue or retry the already committed chart.
                with self.lock:
                    if self.pending is target:
                        self.status = f"失敗: {song} (完了通知エラー)"

    def _run(self, target, song):
        key, diff, enabled = target
        fetched = False
        stage = "DB読込"
        try:
            db = json.loads(self.db.read_text("utf8")) if self.db.exists() else {}
            if any(normalize(name) == key and isinstance(record, dict)
                   and record.get("SP", {}).get(diff, {}).get("density")
                   for name, record in db.items()):
                with self.lock:
                    if self.pending is not target:
                        return
                    self.done.add((key, diff))
                    self.status = f"取得完了: {song}"
                return
            stage = "インデックス読込"
            index = json.loads((self.data / "textage_index.json").read_text("utf-8-sig"))
            page_key = lookup_key(key, index)
            matches = [v for name, v in index.items() if normalize(name) == page_key]
            if not matches:
                with self.lock:
                    if self.pending is not target:
                        return
                    self.failed[key] = "NotIndexed"
                    self.failure_messages[key] = f"失敗: インデックス未登録: {song}"
                    self.status = self.failure_messages[key]
                return
            entry, = matches
            tag, version = entry["tag"], entry["version_dir"]
            if not all(re.fullmatch(r"[A-Za-z0-9_-]+", v) for v in (tag, version)):
                raise ValueError("Invalid index path")
            url = f"https://textage.cc/score/{version}/{tag}.html"
            if entry.get("url", url) != url:
                raise ValueError("Unexpected score URL")
            path = self.data / "textage_cache" / (tag + ".html")
            if path.is_file():
                stage = "HTML読込"
                raw = path.read_bytes()
            else:
                with self.lock:
                    if self.pending is not target:
                        return
                    self._local_miss = True
                    if not enabled:
                        self.status = "待機中"
                        return
                    if not self._network_ready or self.clock() < self.next_fetch:
                        if self.next_fetch > self.since + self.debounce:
                            self.status = f"待機中（クールダウン）: {song}"
                        return
                    self.next_fetch = self.clock() + self.cooldown
                    self._http_deadline = self.clock() + self.timeout
                    self.status = f"取得中: {song}"
                stage = "HTTP取得"
                fetched = True
                try:
                    raw = self._download(url)
                finally:
                    with self.lock:
                        self._http_deadline = None
                        if self.pending is target:
                            self.status = "待機中"
            stage = "HTML解析"
            with self.lock:
                if self.pending is not target:
                    return
                self.status = f"解析中: {song}"
            charts = extract_all(decode(raw))
            if diff not in charts or not all((matches_title(c["song"], key, index) or
                    (page_key != key and normalize(c["song"]) == page_key)) and
                    all(c["checks"].values()) for c in charts.values()):
                raise ValueError("Chart mismatch")
            with self.lock:
                if self.pending is not target:
                    return
            if fetched:
                stage = "HTML保存"
                path.parent.mkdir(exist_ok=True)
                with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                    staged = Path(tmp) / path.name
                    staged.write_bytes(raw)
                    if staged.read_bytes() != raw:
                        raise IOError("Cache readback failed")
                    staged.rename(path)
            with self.lock:
                if self.pending is not target:
                    return
            stage = "DB保存"
            write_db(charts, self.db, songname=song, for_display=True)
            with self.lock:
                if self.pending is target:
                    self.status = f"取得完了: {song}"
                self.done.update((key, d) for d in charts)
        except Exception as exc:
            save_error = ""
            if fetched and stage == "HTML解析" and isinstance(raw, bytes):
                try:
                    path.parent.mkdir(exist_ok=True)
                    failed = path.with_name("failed_" + path.name)
                    # Keep the first failure intact across sessions.
                    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                        staged = Path(tmp) / failed.name
                        staged.write_bytes(raw)
                        if staged.read_bytes() != raw:
                            raise IOError("Failed HTML readback mismatch")
                        try:
                            staged.rename(failed)
                        except FileExistsError:
                            if failed.read_bytes() != raw:
                                failed = failed.with_name(f"failed_{tag}_{time.time_ns()}.html")
                                staged.rename(failed)
                except OSError as err:
                    save_error = f" / 原文保存失敗: {type(err).__name__}"
            with self.lock:
                reason = type(exc).__name__
                if isinstance(exc, urllib.error.HTTPError):
                    reason = f"HTTP {exc.code}"
                elif isinstance(exc, urllib.error.URLError):
                    reason = type(exc.reason).__name__
                elif stage == "HTML解析" and type(exc) is ValueError:
                    reason = str(exc).split(":")[0][:60]
                if self.pending is not target:
                    return
                self.failed[key] = type(exc).__name__
                self.failure_messages[key] = f"失敗: {song} ({stage} / {reason}{save_error})"
                self.status = self.failure_messages[key]
            return
        with self.lock:
            if self.pending is not target:
                return
        if self.on_complete:
            self.on_complete(song)
