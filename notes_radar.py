import hashlib
import json
import math
import re
from bisect import bisect_left
from collections import Counter
from pathlib import Path

HEADER = "NOTES RADAR (EST)"
NOTICE = (
    "ノーツレーダーの値は、KONAMIが公式に公開した数値ではありません。管理者様の許可を得て、有志の方々が集計・公開しているデータを参照しています。未収録曲は譜面データから推定します。"
    "\n\nいずれも非公式の参考値・推定値のため、アプリとOBSでは常に「NOTES RADAR (EST)」と表示します。"
)

AXES = ("NOTES", "CHORD", "PEAK", "CHARGE", "SCRATCH", "SOF-LAN")
COLORS = ("#56D9FF", "#FFDF52", "#FF606A", "#65E879", "#FF91CE", "#BA96FF")


import unicodedata
import sys
from functools import lru_cache


_VARIANTS = str.maketrans(
    "“”‘’〜舊體國學樂龍櫻變氣戀會當與眞髙﨑雙禮劍亂黑臺廣實戰靑萬壹貳參圓圖聲點寶應燈螢靈壓邊澤鐵獨覺歸戲氣處",
    "\"\"''~旧体国学楽竜桜変気恋会当与真高崎双礼剣乱黒台広実戦青万壱弐参円図声点宝応灯蛍霊圧辺沢鉄独覚帰戯気処",
)


def key(title):
    text = unicodedata.normalize("NFKC", title)
    return "".join(text.translate(_VARIANTS).split())


@lru_cache(maxsize=4)
def _load(path, stamp):
    data = json.loads(path.read_text("utf-8-sig"))
    songs = data.get("songs", data)
    return songs, {key(t): row for t, row in songs.items()}, data.get("mode") if "songs" in data else None


def reload_cache():
    _load.cache_clear()


def radar_path(root):
    path = Path(root)/"data/notes_radar.json"
    if not path.exists() and getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)/"data/notes_radar.json"
    return path


def display_rows(radar):
    peak = max(radar[k] for k in AXES)
    return [(("★" if peak > 0 and radar[k] == peak else "") + k, f"{radar[k]:.2f}", color)
            for k, color in zip(AXES, COLORS)]


def official(root, title, mode, diff):
    try:
        path = radar_path(root)
        data, index, playmode = _load(path, path.stat().st_mtime_ns)
        if playmode and mode != playmode:
            return
        song = data.get(title) or index.get(key(title), {})
        code = mode + diff[:1]
        row = song.get(mode, {}).get(diff) or song.get(code) or song.get(diff) or data.get(title+"|"+code)
        values = {key: round(float(row[key]), 2) for key in AXES}
        if all(0 <= v <= 200 for v in values.values()):
            return dict(values, source="official")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        pass


def cached_events(root, title, diff, chart):
    # Decode the existing local SP cache without invoking the fetcher.
    from import_textage_html import extract_all
    from textage_auto_fetcher import decode
    data = Path(root)/"data"
    tag = json.loads((data/"textage_index.json").read_text("utf-8-sig"))[title]["tag"]
    if not re.fullmatch(r"[\w-]+", tag):
        return {}
    raw = (data/"textage_cache"/(tag+".html")).read_bytes()
    page = extract_all(decode(raw), radar=True)[diff]
    if page["total_notes"] != chart.get("total_notes"):
        return {}
    events = {key: page[key] for key in ("notes","duration","bpm_changes","charges")}
    if chart.get("charges"):
        events["charges"] = chart["charges"]
    # The supplied cabinet measurement only applies to this legacy cache with no c1 track.
    if (title == "ちょえちょえまぎか" and diff == "ANOTHER" and not events["charges"]
            and chart.get("charges") is None and hashlib.sha256(raw).hexdigest() ==
            "f82a1eff2b364b8c5340935cf3b781e90ab3b5dcf48b97f06e9b59735527ecb1"):
        events["charge_reference"] = 112.45
    return events


def estimate(chart):
    bars = chart.get("density") or []
    bpms = chart.get("bpm_series") or []
    widths = [240/(bpms[i] if i<len(bpms) and bpms[i]>0 else 150) for i in range(len(bars))]
    notes, holds = [], list(chart.get("charges") or [])
    for event in chart.get("notes") or []:
        if isinstance(event, dict):
            t, lane = event["time"], event["lane"]
            if event.get("end") is not None:
                holds.append((t,event["end"]))
        else:
            t, lane = event[:2]
        notes.append((round(t,5),lane))
    notes.sort()
    times = [t for t,_ in notes]
    duration = chart.get("duration") or sum(widths) or (times[-1]+1 if times else 1)
    duration = max(.001,duration)
    total = chart.get("total_notes") or len(notes) or sum(bars)
    groups = Counter(times)
    chord = sum(n*(1+.15*(n-2)) for n in groups.values() if n>=2)
    peak = max((bisect_left(times,t+1)-i for i,t in enumerate(times)),default=0)
    scratches = [t for t,lane in notes if lane==0]
    runs = sum(b-a<=.25 for a,b in zip(scratches,scratches[1:]))
    scratch = len(scratches)
    if not notes:
        peak = max((n/w for n,w in zip(bars,widths)),default=0)
        chord = chart.get("chord_notes") or sum(max(0,n-10) for n in bars)
        scratch = chart.get("scratch_notes") or sum(chart.get("scratch_density") or [])
        runs = sum(max(0,n-4) for n in chart.get("scratch_density") or [])
    charge = 0
    for hold in holds:
        a,b = (hold["start"],hold["end"]) if isinstance(hold,dict) else hold[:2]
        charge += 1+max(0,b-a)*2+.12*max(0,bisect_left(times,b)-bisect_left(times,a)-1)
    changes = chart.get("bpm_changes")
    if not changes:
        changes = []
        elapsed = 0
        for i, bpm in enumerate(bpms):
            changes.append((elapsed, bpm))
            elapsed += widths[i] if i < len(widths) else 240/max(1,bpm)
    sof = 0
    previous = chart.get("initial_bpm")
    for i,event in enumerate(changes):
        t,bpm = (event["time"],event["bpm"]) if isinstance(event,dict) else event
        if previous and bpm>0 and previous!=bpm:
            nearby = (bisect_left(times,t+1)-bisect_left(times,t-1) if notes else sum(bars[max(0,i-1):i+1]))
            sof += abs(math.log2(bpm/previous))*(12+nearby)
        previous = bpm
    values = (12.26*total/duration, 14.658*chord/duration, 7.3976*peak,
              85*charge/duration, (69.21*scratch+45*runs)/duration, sof)
    return dict(zip(AXES,[round(min(200.,max(0.,v)),2) for v in values]),source="estimated")


def resolve(root,title,mode,diff,chart):
    result = official(root,title,mode,diff)
    if result:
        return result
    if mode=="SP" and not chart.get("notes") and chart.get("density"):
        try:
            chart = {**chart,**cached_events(root,title,diff,chart)}
        except (OSError,KeyError,TypeError,ValueError,IndexError,AttributeError,ZeroDivisionError):
            pass
    result = estimate(chart)
    if not chart.get("charges") and chart.get("charge_reference") is not None:
        result["CHARGE"] = round(min(200., max(0., chart["charge_reference"])), 2)
        result["charge_source"] = "reference"
    return result
