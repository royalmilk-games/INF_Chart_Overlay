"""Build a local Textage lookup without evaluating JS or contacting the site."""
import argparse
from collections import Counter, defaultdict
import html
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata

from chart_resolver import ChartResolver
from textage_auto_fetcher import aliases, normalize

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "data/textage_index.json"
EXAMPLES = ("A", "量子の海のリントヴルム", "リメンバーリメンバー", "Alpheratz",
            "ASIAN VIRTUAL REALITIES (MELTING TOGETHER IN DAZZLING DARKNESS)")


def decode(raw):
    for encoding in ("utf-8-sig", "shift_jis", "cp932"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("Unsupported encoding")


def build_center_metadata():
    """Generate the offline overlay sidecar from the local title table."""
    center = {}
    for _ in parse(decode((ROOT / "titletbl.js").read_bytes())[0], center=center):
        pass
    path = ROOT / "center_metadata.json"
    path.write_text(json.dumps(center, ensure_ascii=False), encoding="utf8")
    assert json.loads(path.read_bytes()) == {tag: list(pair) for tag, pair in center.items()}


def parse(text, metadata=None, center=None):
    body = re.search(r"titletbl\s*=\s*\{(.*?)\};", text, re.S)
    if not body:
        raise ValueError("Incomplete titletbl")
    seen = set()
    for line in body[1].splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        row = re.fullmatch(r"'([\w-]+)'\s*:\s*(\[.*\]),?", line, re.ASCII)
        if not row or row[1] in seen:
            raise ValueError("Unexpected row or duplicate tag")
        tag, data = row.groups()
        seen.add(tag)
        if tag == "__dmy__":
            continue
        data = re.sub(r'/\*.*?\*/|\.fontcolor\("[^"]*"\)', '', data)
        fields = json.loads(re.sub(r'^\[SS,', '["s",', data), strict=False)
        version = str(fields[0])
        title = html.unescape(re.sub(r"</?[A-Za-z][^>]*>", "", "".join(fields[5:])))
        if not title.strip() or not re.fullmatch(r"s|[0-9]+", version):
            raise ValueError(f"Invalid entry: {tag}")
        if metadata is not None or center is not None:
            artist = html.unescape(re.sub(r"</?[A-Za-z][^>]*>", "", fields[4])).strip()
            if metadata is not None:
                metadata[tag] = (normalize(title), artist)
            if center is not None:
                genre = html.unescape(re.sub(r"</?[A-Za-z][^>]*>", "", fields[3])).strip()
                center[tag] = (genre, artist)
        yield normalize(title), dict(tag=tag, version_dir=version,
                                     url=f"https://textage.cc/score/{version}/{tag}.html")


VERSIONS = {name: str(i) for i, name in enumerate((
    "2nd style", "3rd style", "4th style", "5th style", "6th style", "7th style",
    "8th style", "9th style", "10th style", "IIDX RED", "HAPPY SKY", "DistorteD",
    "GOLD", "DJ TROOPERS", "EMPRESS", "SIRIUS", "Resort Anthem", "Lincle",
    "tricoro", "SPADA", "PENDUAL", "copula", "SINOBUZ", "CANNON BALLERS",
    "Rootage", "HEROIC VERSE", "BISTROVER", "CastHour", "RESIDENT", "EPOLIS",
    "Pinky Crush", "Sparkle Shower"), start=2)}
VERSIONS["INFINITAS"] = "0"


# Restrict substitutions to a single verified title, tag and edition.
TITLE_PAGES = {
    "act0": ("actø", "act0", "31"),
    "code:0": ("code:ø", "code_0", "26"),
    "love will・・・": ("love will...", "lovewill", "4"),
    "polkamania": ("polꓘamaиia", "plkmania", "28"),
    "rinne": ("rinиe", "rinne", "30"),
    "void": ("vøid", "vo_id", "30"),
    "ather": ("æther", "_aether", "21"),
    "x-den": ("χ-den", "_kai_den", "26"),
    "ギョギョっと人魚 爆婚ブライダル": ("ギョギョっと人魚♨爆婚ブライダル", "_gyogyo", "23"),
    "ジオメトリックティーパーティー": ("ジオメトリック∮ティーパーティー", "_geo_tea", "0"),
    "火影": ("焱影", "_hikage", "24"),
    "!viva!": ("¡viva!", "_viva_", "24"),
    "ZENITH": ("zeиith", "zenithsv", "30"),
    "uen": ("uәn", "_uen", "32"),
    "crossroad ~left story~": ("crossroad", "crosroad", "14"),
}


# actbl columns: availability, then (level, flags) for SBo, SB, SN,
# SH, SA, SX and DP. Bit 0 is AC and bit 1 is INFINITAS.
INFINITAS = 0x2
SP_COLUMNS = {"BEGINNER": 3, "NORMAL": 5, "HYPER": 7,
              "ANOTHER": 9, "LEGGENDARIA": 11}


def parse_actbl(text):
    body = re.search(r"(?m)^\s*actbl\s*=\s*\{(.*?)\};", text, re.S)
    if not body:
        raise ValueError("Incomplete actbl")
    result = {}
    for line in body[1].splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        row = re.fullmatch(
            r"""'([\w-]+)'\s*:\s*\[((?:[0-9A-F],){22}[0-9A-F])(?:,"[^"]*")?\],?\s*(?://.*)?""",
            line, re.ASCII)
        if not row or row[1] in result:
            raise ValueError("Unexpected actbl row or duplicate tag")
        result[row[1]] = tuple(int(value, 16) for value in row[2].split(","))
    if not result:
        raise ValueError("Empty actbl")
    return result


def active_pages(candidates, song, actbl):
    active = [e for e in candidates if e["tag"] in actbl
              and actbl[e["tag"]][0] & INFINITAS]
    # Never break a tie by page order, a newer AC suffix or chart similarity.
    if len(active) != 1:
        return active or candidates
    tag = active[0]["tag"]
    row = actbl[tag]
    levels = song.get("SP", {})
    if not levels:
        return candidates
    differences = {}
    for diff, level in levels.items():
        column = SP_COLUMNS.get(diff)
        if not column or not row[column] or not row[column + 1] & INFINITAS:
            return candidates
        if str(row[column]) != str(level):
            differences[diff] = (level, row[column])
    if differences:
        print("SP level differences (musictable, actbl)", tag, differences)
        if len(differences) == len(levels):
            return candidates
    return active


def artist_key(name):
    return "".join(normalize(name or "").split())


def cached_sp(tag, title):
    """Unknown pages and incomplete parses cannot rule out a candidate."""
    from import_textage_html import extract_all, sp_source
    for directory in (ROOT / "data/textage_cache", ROOT):
        path = directory / (tag + ".html")
        if not path.is_file():
            continue
        try:
            text = decode(path.read_bytes())[0]
            charts = extract_all(text)
            header, body = sp_source(text)
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            continue
        if charts and all(normalize(c["song"]) == title and all(c["checks"].values())
                          for c in charts.values()):
            # extract_all may skip malformed sections. Only a single explicit
            # ANOTHER branch establishes that NORMAL/HYPER are absent.
            only_another = (set(charts) == {"ANOTHER"} and
                            not re.search(r"if\s*\(\s*kuro\s*\)\s*\{\s*$", header) and
                            re.fullmatch(r"if\s*\(\s*a\s*\)\s*\{[^{}]*\}\s*;?", body) and
                            len(re.findall(r"\bif\s*\(\s*k\s*\)", text)) == 1)
            return set(charts), bool(only_another)
    return None


def narrow(candidates, song, metadata):
    # The JS row ID and flag are not SP or edition markers. Suffixes such
    # as _cs, dd or l alone do not identify an INFINITAS page.
    wanted = artist_key(song.get("artist"))
    required = set(song.get("SP", {})) & {"NORMAL", "HYPER", "ANOTHER"}
    possible = []
    for entry in candidates:
        tag = entry["tag"]
        title, artist = metadata[tag]
        actual = artist_key(artist)
        if wanted and actual and wanted not in actual and actual not in wanted:
            continue
        if title.endswith("†") and required:
            continue
        charts = cached_sp(tag, title) if required else None
        if charts is not None and not required.issubset(charts[0]):
            if charts[1]:
                continue
            return candidates
        possible.append((entry, (not wanted or wanted == actual),
                         charts is not None))
    if len(possible) == 1:
        entry, exact_artist, sp_known = possible[0]
        if exact_artist and (sp_known or wanted):
            return [entry]
    return candidates


def build(rows, music, metadata=None, remaining=None, actbl=None):
    exact = defaultdict(list)
    variants = defaultdict(list)
    for title, entry in rows:
        exact[title].append(entry)
        for form in aliases(title):
            variants[form].append(entry)
    dagger_pages = {e["tag"] for title, entries in exact.items()
                    if title.endswith("†") for e in entries}
    counts = Counter(map(normalize, music))
    index = {k: v[0] for k, v in exact.items() if len(v) == 1 and counts[k] <= 1}
    ambiguous = missing = 0
    for title in music:
        key = normalize(title)
        candidates = exact.get(key) or list({
            entry["tag"]: entry for form in aliases(title) for entry in variants.get(form, ())
        }.values())
        if key not in exact and key in TITLE_PAGES:
            target, tag, directory = TITLE_PAGES[key]
            version = VERSIONS.get(music[title].get("version"))
            # uәn has an INFINITAS debut and a Pinky Crush page.
            compatible = version == directory or (key == "uen" and version == "0")
            candidates = [e for e in exact.get(target, ()) if compatible
                          and (e["tag"], e["version_dir"]) == (tag, directory)]
        if key == "almagest":
            candidates = [e for e in candidates if (e["version_dir"], e["tag"]) == ("17", "almagest")]
        if key not in exact and not key.endswith("†"):
            candidates = [entry for entry in candidates if entry["tag"] not in dagger_pages]
        if len(candidates) > 1 and counts[key] == 1:
            version = music[title].get("version")
            dirs = ("1", "s") if version == "1st&substream" else (VERSIONS.get(version),)
            compatible = [entry for entry in candidates if entry["version_dir"] in dirs]
            if len(compatible) == 1:
                candidates = compatible
            elif actbl is not None and len(compatible) > 1:
                candidates = active_pages(compatible, music[title], actbl)
            elif metadata and len(compatible) > 1:
                candidates = narrow(compatible, music[title], metadata)
        if remaining is not None and (len(candidates) != 1 or counts[key] > 1):
            tags = [e["tag"] for e in candidates]
            artists = dict.fromkeys(metadata[tag][1] for tag in tags)
            remaining.append(dict(title=title, version=music[title].get("version"),
                                  artist=" / ".join(artists), tags=tags))
        if not candidates:
            missing += 1
        elif len(candidates) != 1 or counts[key] > 1:
            ambiguous += 1
        else:
            index[key] = candidates[0]
    print("unique titles", len(exact), "index keys", len(index),
          "music ambiguous", ambiguous, "missing", missing)
    return index


def verify(index, music):
    if index.get("a") != dict(tag="a_amuro", version_dir="7",
                              url="https://textage.cc/score/7/a_amuro.html"):
        raise ValueError("A URL mismatch")
    for key, item in index.items():
        if normalize(key) != key or item["url"] != (
                f"https://textage.cc/score/{item['version_dir']}/{item['tag']}.html"):
            raise ValueError("Invalid lookup")
    hits = sum(normalize(title) in index for title in music)
    print(f"resolved {hits}/{len(music)} ({hits/len(music):.2%})")
    for title in EXAMPLES:
        print(title, index[normalize(title)]["url"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-index", action="store_true")
    args = parser.parse_args()
    text, encoding = decode((ROOT / "titletbl.js").read_bytes())
    metadata, remaining = {}, []
    rows = list(parse(text, metadata))
    print(encoding, "tags", len(rows))
    music = ChartResolver(ROOT).musics
    if not music:
        raise ValueError("Missing musictable")
    report = TARGET.with_name("textage_ambiguous_remaining.json")
    originals = {p: p.read_bytes() if p.exists() else None for p in (TARGET, report)}
    actbl = parse_actbl(decode((ROOT / "actbl.js").read_bytes())[0])
    index = build(rows, music, metadata, remaining, actbl)
    verify(index, music)
    if args.write_index:
        payload = (json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        compact = json.dumps(remaining, ensure_ascii=False, separators=(",", ":")).encode()
        with TemporaryDirectory(dir=TARGET.parent) as directory:
            for path, data, expected in ((TARGET, payload, index), (report, compact, remaining)):
                tmp = Path(directory) / path.name
                tmp.write_bytes(data)
                if json.loads(tmp.read_bytes()) != expected:
                    raise ValueError("Staging failure")
            for path, original in originals.items():
                if (path.read_bytes() if path.exists() else None) != original:
                    raise ValueError("Concurrent edit")
            for path in originals:
                (Path(directory) / path.name).replace(path)
        if TARGET.read_bytes() != payload or report.read_bytes() != compact:
            raise OSError("Readback failed")
        print("PASS: index readback")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
