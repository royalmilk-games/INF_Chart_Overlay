import json
import math
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import notes_radar

DEFAULT = "royalmilk-games/INF_Chart_Overlay"


def validate(data):
    songs = data["songs"]
    if data.get("mode") != "SP" or not isinstance(songs, dict) or len(songs) < 1000:
        raise ValueError("invalid SP catalogue")
    for title, charts in songs.items():
        if not title.strip() or not isinstance(charts, dict) or not charts:
            raise ValueError("invalid song")
        for diff, row in charts.items():
            if diff not in ("BEGINNER", "NORMAL", "HYPER", "ANOTHER", "LEGGENDARIA"):
                raise ValueError("invalid difficulty")
            if type(row["notes"]) is not int or row["notes"] <= 0:
                raise ValueError("invalid notes")
            for axis in notes_radar.AXES:
                v = row[axis]
                if type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 200:
                    raise ValueError("invalid axis")
    return len(songs), sum(map(len, songs.values()))


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def sync(root, cfg, manual=False):
    path = Path(root)/"data/notes_radar.json"
    info = path.with_name("notes_radar_meta.json")
    repo = cfg.get("github_repo") or (cfg.get("update") or {}).get("github_repo") or DEFAULT
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("invalid repository")
    now = datetime.now(timezone.utc)
    try:
        meta = json.loads(info.read_bytes())
        if not path.exists() or meta.get("repo", DEFAULT) != repo:
            meta = {}
        if not manual and now - datetime.fromisoformat(meta["last_checked_at"]) < timedelta(
                days=max(0, int(cfg.get("notes_radar_sync_interval_days", 7)))):
            return False, "確認間隔内です"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        meta = {}
    request = Request(f"https://raw.githubusercontent.com/{repo}/main/data/notes_radar.json")
    if meta.get("etag"):
        request.add_header("If-None-Match", meta["etag"])
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as exc:
        if exc.code != 304:
            raise
        response = exc
    changed = False
    with response:
        if response.status == 200:
            raw = response.read(16000001)
            if len(raw) > 16000000:
                raise ValueError("oversized response")
            data = json.loads(raw)
            count, charts = validate(data)
            meta = dict(repo=repo, etag=response.headers.get("ETag"), updated_at=data["updated_at"],
                        song_count=count, chart_count=charts)
            if not path.exists() or path.read_bytes() != raw:
                atomic(path, raw)
                notes_radar.reload_cache()
                changed = True
        elif response.status != 304 or not path.exists():
            raise ValueError("unexpected response")
    meta["last_checked_at"] = now.isoformat()
    atomic(info, json.dumps(meta).encode())
    return changed, "更新しました" if changed else "変更はありません"
