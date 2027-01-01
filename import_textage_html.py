"""Offline SP chart decoder. Does not execute HTML/JS."""
import argparse
from html import unescape
import tempfile
import json
from pathlib import Path
import re
import string

ROOT = Path(__file__).resolve().parent
ALPHABET = string.ascii_uppercase + string.ascii_lowercase + string.digits + "+/"
LANES = ("scratch", "k1", "k2", "k3", "k4", "k5", "k6", "k7")
EXPECTED = dict(zip(LANES, (44, 210, 120, 210, 124, 195, 153, 204)))
PERIOD = {"B": 192, "Q": 96, "O": 48, "X": 24, "Z": 12,
          "S": 64, "T": 32, "U": 16, "C": 192, "R": 96, "P": 48}


def read_source():
    for directory in (ROOT, ROOT / "data/textage_cache"):
        path = directory / "a_amuro.html"
        if path.is_file():
            raw = path.read_bytes()
            for encoding in ("utf-8-sig", "shift_jis", "cp932"):
                try:
                    return path, raw.decode(encoding), encoding
                except UnicodeDecodeError:
                    continue
            raise ValueError("Unsupported encoding")
    raise FileNotFoundError("a_amuro.html")


def array_slots(array):
    # JS [,"01",] has length 2. Each additional comma creates a hole.
    parts = array.rstrip().removesuffix(",").split(",")
    if parts[0].strip() not in ("", "null", "undefined", '""', "''", "0"):
        parts.insert(0, "")
    return parts


def measure_extent(body, declared):
    size = declared
    for literal in re.findall(r"\bsp\s*=\s*\[((?:sp\s*\[\s*\d+\s*\]|[^\[\]])*)\]", body):
        for index, token in enumerate(array_slots(literal)):
            if token.strip() not in ("", "null", "undefined", '""', "''"):
                size = max(size, index)
    for index in re.findall(r"\b(?:sp|c1)\s*\[\s*(\d+)\s*\]\s*=\s*(?!\s|null|undefined|[\"'][\"']|\[\s*\])", body):
        size = max(size, int(index))
    if not 1 <= size <= 4096:
        raise ValueError("Invalid measure count")
    return size


def expand(array, base, size):
    parts = array_slots(array)
    bars = [None]
    for part in parts[1:size + 1]:
        token = part.strip()
        ref = re.fullmatch(r"sp\[(\d+)\]", token)
        if ref:
            index = int(ref[1])
            bars.append(base[index] if 0 < index < len(base) else None)
        elif not token or token in ('""', "''", "null", "undefined", "0"):
            bars.append(None)
        elif re.fullmatch(r'"[#@A-Za-z0-9+/_-]+"', token):
            bars.append(token[1:-1])
        else:
            raise ValueError(f"Unsupported bar: {token}")
    # Sparse literals may omit silent trailing bars, or start empty.
    return bars + [None] * (size + 1 - len(bars))


def count_bar(bar, length=384):
    counts = [0] * 8
    if not bar:
        return counts
    if not bar.startswith("#"):
        if bar.startswith("x"):
            if not re.fullmatch(r"x[0-9a-fA-F]{3}(?:@?[0-9a-fA-F]{2})+", bar):
                raise ValueError("Invalid sparse hex measure")
            bar = bar[4:]
        if not re.fullmatch(r"(?:@?[0-9a-fA-F]{2})*", bar):
            raise ValueError("Invalid hex measure")
        for mask in bytes.fromhex(re.sub(r"@..", "", bar)):
            for lane in range(8):
                counts[lane] += (mask >> lane) & 1
        return counts

    pos = 1
    scratch = False

    def take(width):
        nonlocal pos
        data = bar[pos:pos + width]
        if len(data) != width or any(ch not in ALPHABET for ch in data):
            raise ValueError(f"Invalid or truncated data: {bar}")
        pos += width
        return data

    while pos < len(bar):
        op = bar[pos]
        pos += 1
        if op == "-":
            scratch = True
        elif op == "_":
            suffix = take(len(bar) - pos)
            if len(suffix) % 2:
                raise ValueError("Invalid scratch offset")
            counts[0] += max(1, len(suffix) // 2)
        elif op in "CcRrPpBbQqOoXxZSsTtU":
            period = PERIOD[op.upper()]
            start = period // 2 if op.islower() else 0
            slots = len(range(start, length, period))
            if op in "CcRrPp":
                key = "0" if scratch else take(1)
                if key not in "01234567":
                    raise ValueError("Invalid repeat lane")
                if scratch or key != "0":
                    counts[int(key)] += slots
                continue
            # bms2jsh.js consumes whole sextets even for a partial last group.
            group = 6 if scratch else 2
            width = (length + group * period - 1) // (group * period)
            # JS substring clips at EOF. Only unused trailing padding may be absent.
            available = min(width, len(bar) - pos)
            if available * group < slots:
                raise ValueError(f"Invalid or truncated data: {bar}")
            data = take(available)
            for i in range(slots):
                value = ALPHABET.index(data[i // group])
                if scratch:
                    counts[0] += (value >> (5 - i % 6)) & 1
                else:
                    lane = (value >> (3 if i % 2 == 0 else 0)) & 7
                    if lane:
                        counts[lane] += 1
        elif op in "1234567":
            take(2)
            counts[int(op)] += 1
        elif op in "89":
            mask = ALPHABET.index(take(3)[0])
            counts[1] += int(op == "9")
            for lane in range(2, 8):
                counts[lane] += (mask >> (lane - 2)) & 1
        else:
            raise ValueError(f"Unsupported opcode {op} in {bar}")
    return counts


def measure_lengths(header, size, *, pickup=False):
    offset = int(pickup)
    header = re.sub(r"\bmeasure\b", str(size - offset), header)
    default = 384
    values = [0] * (size + 1)
    pattern = (r"\bLNDEF\s*=\s*(\d+)|"
               r"for\s*\(\s*(?:var\s+)?(\w+)\s*=\s*(\d+)\s*;\s*\2\s*(<=?)\s*(\d+)"
               r"\s*;\s*(?:\2\+\+|\+\+\2)\s*\)\s*\{?\s*ln\s*\[\s*\2\s*\]\s*=\s*(\d+|LNDEF)|"
               r"((?:\bln\s*\[\s*\d+\s*\]\s*=\s*)+)(\d+|LNDEF)")
    for m in re.finditer(pattern, header):
        if m[1]:
            default = int(m[1])
            continue
        if m[2]:
            indices = range(int(m[3]), min(size + 1, int(m[5]) + int(m[4] == "<=")))
        else:
            indices = map(int, re.findall(r"\d+", m[7]))
        token = m[6] or m[8]
        for i in indices:
            i += offset
            if 1 <= i <= size:
                values[i] = default if token == "LNDEF" else int(token)
    lengths = [n or default for n in values]
    if not all(0 < n <= 65536 for n in lengths):
        raise ValueError("Invalid measure length")
    return lengths


def tempo_events(text, size):
    text = re.sub(r"\bmeasure\b", str(size), text)
    events = {}
    pattern = (r"((?:\btc\s*\[\s*\d+\s*\]\s*=\s*)+)"
               r"(\[[^\]]*\]|tc\s*\[\s*\d+\s*\])")
    for targets, data in re.findall(pattern, text):
        if data.startswith("tc"):
            source = int(re.search(r"\d+", data)[0])
            if source not in events:
                raise ValueError("Invalid tempo reference")
            changes = events[source]
        else:
            changes = []
            for token in data[1:-1].rstrip().rstrip(",").split(","):
                if not token.strip():
                    continue
                match = re.fullmatch(r"""\s*(["']?)([ 0-9]{3})(\d+(?:\.\d+)?)\1\s*""", token)
                if not match or not match[2].strip().isdigit() or int(match[2]) <= 0:
                    raise ValueError("Unsupported tempo event")
                changes.append((float(match[3]), float(match[2])))
            changes.sort(key=lambda item: item[0])
        for index in map(int, re.findall(r"\d+", targets)):
            if 1 <= index <= size:
                events[index] = changes
    return events


def measure_bpms(text, size, initial=None, all_tempos=None):
    # The density graph uses the closing BPM. Preserve intra-bar extrema separately.
    events = tempo_events(text, size)
    if not events.get(1) and initial is None:
        raise ValueError("Missing initial tempo")
    tempo = initial
    series = []
    for index in range(1, size + 1):
        for _, tempo in events.get(index, ()):
            if all_tempos is not None:
                all_tempos.append(tempo)
        series.append(tempo)
    return series


def sp_source(text, branch=0):
    # Match the closing brace of if(k) independently of the following DP syntax.
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script\s*>", text, re.I | re.S)
    js = "\n".join(scripts) if scripts else text
    tokens = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//[^\r\n]*|/\*.*?\*/"""
    js = re.sub(tokens, lambda m: " " if m[0].startswith("/") else m[0], js, flags=re.S)
    code = re.sub(tokens, lambda m: " " * len(m[0]), js, flags=re.S)
    starts = list(re.finditer(r"\bif\s*\(\s*k\s*\)\s*\{", code))
    start = starts[branch] if branch < len(starts) else None
    if not start:
        raise ValueError("Missing SP if(k) branch")
    depth = 1
    for brace in re.compile(r"[{}]").finditer(code, start.end()):
        depth += 1 if brace[0] == "{" else -1
        if not depth:
            return js[:start.start()], js[start.end():brace.start()].strip()
    raise ValueError("Unclosed SP branch")


def charge_number(match):
    # Only literal positive sums and ratios, never evaluate JavaScript.
    total = 0
    for term in match[1].split("+"):
        n, divider, d = term.partition("/")
        if divider and not int(d):
            raise ValueError("Invalid charge denominator")
        total += int(n) / int(d) if divider else int(n)
    return str(total)


def decode_measures(body, base, size, lengths=None, inherited=None, save_charges=None):
    """Read array literals and indexed assignments without executing JavaScript."""
    size = measure_extent(body, size)
    bars = list(base or [])
    charges = list(inherited or [])
    bars.extend([None] * (size + 1 - len(bars)))
    charges.extend([None] * (size + 1 - len(charges)))
    body = re.sub(r"\b(sp|c1)\s*\[\s*(\d+)\s*\]", r"\1[\2]", body)
    # Only bind a literal when the JS explicitly assigns that array to sp.
    # Never infer SP from an unused variable or execute the source.
    aliases = {}
    for statement in body.split(";"):
        statement = statement.strip()
        # Some charts clear one unused slot beyond the last measure.
        if not statement:
            continue
        # Display hints do not add notes. An empty slot zero is a sentinel.
        if re.fullmatch(r'(?:sp\[0\]\s*=\s*""|hcn\s*=\s*[01]|'
                        r'(?:sc32(?:base)?\[\d+\]\s*=\s*)+\d+)', statement):
            continue
        if re.fullmatch(r"(?:var\s+)?c1\s*=\s*(?:\[\s*\]|new\s+Array\(\s*\))", statement):
            charges = [None] * (size + 1)
            continue
        array = re.fullmatch(
            r"(?:(?:var|let|const)\s+)?(\w+)\s*=\s*(?:\[(.*?)\]|new\s+Array\s*\((.*?)\))",
            statement, re.S)
        if array:
            name, literal, args = array.groups()
            if name != "sp" and (name in ("c1", "dp") or not re.search(
                    r"\bsp\s*=\s*" + re.escape(name) + r"\s*(?:;|$)", body)):
                raise ValueError("Unsupported SP array")
            if args is not None:
                literal = "" if args.strip().isdigit() else args
            values = expand(literal, bars, size)
            if name == "sp":
                bars = values
            else:
                aliases[name] = values
            continue
        bind = re.fullmatch(r"(?:var\s+)?sp\s*=\s*(\w+)", statement)
        if bind and bind[1] in aliases:
            bars = aliases[bind[1]]
            continue
        *targets, value = map(str.strip, statement.split("="))
        if not targets:
            raise ValueError("Unsupported SP statement")
        for target in reversed(targets):
            ref = re.fullmatch(r"(sp|c1)\[\s*(\d+)\s*\]", target)
            if ref and int(ref[2]) > size and value in ('""', "''", "null", "undefined", "[]"):
                continue
            if not ref or not 1 <= int(ref[2]) <= size:
                raise ValueError("Invalid SP assignment")
            values = bars if ref[1] == "sp" else charges
            source = re.fullmatch(ref[1] + r"\[\s*(\d+)\s*\]", value)
            if value in ("null", "undefined") or (values is bars and value == "0"):
                item = None
            elif source:
                index = int(source[1])
                item = values[index] if 0 < index <= size else None
            else:
                if values is charges and ("+" in value or "/" in value):
                    value = re.sub(r"(?<=[\[,])\s*(\d+(?:\s*[+/]\s*\d+)+)\s*(?=[,\]])",
                                   charge_number, value)
                item = json.loads(value)
                if not isinstance(item, str if values is bars else list):
                    raise ValueError("Invalid measure literal")
            values[int(ref[2])] = item
            value = target

    if save_charges is not None:
        save_charges[:] = charges
    rows = [count_bar(bar, lengths[i] if lengths and i < len(lengths) else 384)
            for i, bar in enumerate(bars[1:], 1)]
    for row, events in zip(rows, charges[1:]):
        for event in events or ():
            if (not isinstance(event, list) or len(event) not in (2, 3, 4)
                    or not all(type(n) is int or (i in (1, 2) and type(n) is float
                           and 0 <= n < float("inf")) for i, n in enumerate(event))):
                raise ValueError("Unsupported charge note")
            code = event[0]
            lanes = (code,) if code < 10 else divmod(code, 10)
            flags = event[3] if len(event) == 4 else 3
            if not 0 <= flags <= 7 or any(not 0 <= lane <= 7 for lane in lanes):
                raise ValueError("Invalid charge lane or flags")
            # Bits 0/1 mark the head/tail. Bit 2 only changes the sprite.
            for lane in lanes:
                row[lane] += (flags & 3).bit_count()
    return bars, rows


# Difficulty-specific settings can appear before if(k) or after notes=.
SETTING = re.compile(
    r'\s*(?:(?:bpm\s*=\s*(?:"[^"]*"|\x27[^\x27]*\x27|\d+(?:\.\d+)?)|'
    r'(?:measure|LNDEF)\s*=\s*\d+|tc\s*=\s*\[\s*\]|'
    r'(?:(?:tc|ln)\s*\[\s*(?:\d+|measure)\s*\]\s*=\s*)+'
    r'(?:\[[^\]]*\]|\d+|LNDEF|tc\s*\[\s*\d+\s*\]))\s*;\s*)+')


def chart_timing(bars, initial, tempos, hcn, include_notes):
    notes, holds, changes = [], [], []
    time = 0
    active = {}
    bpm = initial
    compressed = False
    for i, (bar, charges, length, _) in enumerate(bars, 1):
        # Textage c1 and tc offsets use 128 units per four beats.
        segments = [(0, time, bpm)]
        for offset, tempo in tempos.get(i, ()):
            tick = offset*3
            last, start_time, rate = segments[-1]
            segments.append((tick, start_time+(tick-last)*60/(96*rate), tempo))
        def at(tick):
            offset, start_time, rate = next(x for x in reversed(segments) if x[0]<=tick)
            return start_time+(tick-offset)*60/(96*rate)
        bpm = segments[-1][2]
        for _, instant, rate in segments:
            if changes and changes[-1][0] == instant:
                changes.pop()
            changes.append((instant, rate))
        bar = bar or ""
        if bar.startswith("#"):
            compressed = True
            bar = ""
        if not include_notes:
            bar = ""
        sparse = bar.startswith("x")
        tokens = re.findall(r"@?..", bar[4:] if sparse else bar)
        slots = int(bar[1:4], 16) if sparse else len(tokens)
        pos = 0
        for token in tokens:
            if token.startswith("@"):
                pos += int(token[1:], 16)
                continue
            mask = int(token, 16)
            notes.extend((at(pos*length/slots), lane)
                         for lane in range(8) if mask & (1 << lane))
            pos += 1
        for event in charges or ():
            code, start = event[:2]
            end = start+(event[2] if len(event)>2 else 14)
            flags = event[3] if len(event)>3 else 3
            for lane in ((code,) if code<10 else divmod(code,10)):
                if flags & 1:
                    active[lane] = at(start*3)
                    notes.append((active[lane], lane))
                if flags & 2:
                    tail = at(end*3)
                    notes.append((tail, lane))
                    head = active.pop(lane, None)
                    if head is not None and tail > head:
                        holds.append(dict(start=head, end=tail, lane=lane,
                                          kind="BSS" if lane == 0 else "HCN" if hcn else "CN"))
        time = at(length)
    if compressed:
        notes = []
    result = dict(charges=holds, duration=time)
    if include_notes:
        result.update(notes=notes, bpm_changes=changes)
    return result


def extract_all(text, *, radar=False):
    """Decode SP only. l is Light (NORMAL), not LEGGENDARIA."""
    header, rest = sp_source(text)
    # XT is a triplet subdivision in charge positions and lengths.
    if re.search(r"\bXT\s*=\s*16/3\s*;", header):
        def triplet(m):
            ticks = int(m[2])*16/3
            if m[1]:
                ticks = int(m[1])-ticks
            return str(ticks-int(m[3] or 0))
        rest = re.sub(r"(?<=[,\[])(?:(\d+)-)?(\d+)\*XT(?:-(\d+))?(?=[,\]])", triplet, rest)
    # Some pages put a separate kuro SP/DP pair before the regular charts.
    standalone = re.search(r"\bif\s*\(\s*kuro\s*\)\s*\{([^{}]*)$", header)
    leg_settings = ""
    if standalone:
        leg_settings = re.sub(r"^\s*hcn\s*=\s*1\s*;", "", standalone[1]).strip()
        if leg_settings and not SETTING.fullmatch(leg_settings):
            raise ValueError("Unsupported kuro settings")
        header = header[:standalone.start()]
        special = re.fullmatch(r"if\s*\(\s*a\s*\)\s*\{([^{}]*)\}", rest)
        if not special:
            raise ValueError("Unsupported kuro SP branch")
        _, regular = sp_source(text, 1)
        rest = regular + "\nif(leg){" + special[1] + "}"

    overrides = {}
    # Keep non-Light timing out of NORMAL, including loop-based ln assignments.
    non_light = []
    def collect_non_light(m):
        non_light.append(m[1])
        return ""
    header = re.sub(r"\bif\s*\(\s*!\s*l\s*\)\s*\{([^{}]*)\}", collect_non_light, header)
    def collect_settings(m):
        if not SETTING.fullmatch(m[2]):
            return m[0]
        overrides[m[1]] = overrides.get(m[1], "") + m[2]
        return ""
    # Some pages encode a single ANOTHER length override without braces.
    header = re.sub(r'if\s*\(\s*a\s*&&\s*s\.charAt\(5\)\s*!=\s*"0"\s*\)\s*'
                    r'(ln\[\d+\]\s*=\s*\d+;)', r'if(a){\1}', header)
    header = re.sub(r"\bif\s*\(\s*(l|a|kuro|g)\s*\)\s*\{([^{}]*)\}",
                    collect_settings, header)

    def field(name, pattern):
        found = re.search(r"(?<![\w$.])" + name + r"\s*=\s*(" + pattern + r")\s*[,;]", header)
        if not found:
            raise ValueError(f"Missing or invalid {name}")
        return found[1]

    quoted = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'"""
    title = unescape(re.sub(r"""\\(['"\\/])""", r"\1", field("title", quoted)[1:-1])).strip()
    if not title:
        raise ValueError("Empty title")
    bpm = field("bpm", quoted + r"|\d+(?:\.\d+)?").strip("'\"")
    # X sets both a and kuro in bms2jsh. Do not count the common chart's
    # extra trailing bar when the ANOTHER branch declares a shorter range.
    measure = field("measure", r"(?:\(\s*a\s*\)|a)\s*\?\s*\d+\s*:\s*\d+|\d+")
    sizes = [int(n) for n in re.findall(r"\d+", measure)]
    if not all(1 <= n <= 4096 for n in sizes):
        raise ValueError("Invalid measure count")
    # A rendered pickup b(0) occupies its own slot. Shift both array
    # references and indexed overrides into the decoder's 1-based space.
    # A range starting at zero can render an inline first bar without sp[0].
    pickup = bool(re.search(r"\bb\(\s*0\s*,\s*\d+\s*\)", text)
                  and re.search(r"\bln\[\s*0\s*\]\s*=", header)
                  and re.search(r'\bsp\s*=\s*\[\s*"[^"]+"', rest))
    if pickup or (re.search(r"\bb\(\s*0\s*\)", text) and "sp[0]" in rest):
        rest = re.sub(r"\b(sp|c1)\[(\d+)\]",
                      lambda m: f"{m[1]}[{int(m[2])+1}]", rest)
        rest = re.sub(r"\bsp\s*=\s*\[", "sp=[,", rest)
        sizes = [n + 1 for n in sizes]
    extent = measure_extent(regular if standalone else rest, max(sizes))
    limits = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", bpm)]
    if not limits:
        raise ValueError("Invalid bpm")
    names = {"l": "NORMAL", "a": "ANOTHER", "leg": "LEGGENDARIA",
             "leggendaria": "LEGGENDARIA", "kuro": "LEGGENDARIA"}
    charts = {}
    states = {}
    timing = {}
    default_limits = limits
    # Only explicit difficulty selectors; x is also used for bar numbers.
    rest = re.sub(r"""if\s*\(\s*(?:X|char2\s*===?\s*["']X["']|a\s*&&\s*kuro)\s*\)""",
                  "if(kuro)", rest)
    rest = re.sub(r"'([#@A-Za-z0-9+/_-]+)'", r'"\1"', rest)
    record = re.compile(r"(?:var\s+)?notes\s*=\s*(\d+)\s*[,;]\s*(.*)", re.S)
    # A nested kuro block provides its own chart inside ANOTHER.
    rest = re.sub(r"(if\s*\(\s*a\s*\)\s*\{[^{}]*)if\s*\(\s*kuro\s*\)\s*\{([^{}]*)\}\s*\}",
                  r"\1}if(nested_kuro){\2}", rest)
    names.update(nested_kuro="LEGGENDARIA", g="BEGINNER", pty="PARTY")
    rest = re.sub(r"(if\s*\(\s*l\s*\)\s*\{[^{}]*)if\s*\(\s*g\s*\)\s*\{([^{}]*)\}\s*\}",
                  r"\1}if(g){\2}", rest)
    sections = re.split(r"\bif\s*\(\s*(\w+)\s*\)\s*\{", rest)
    for i in range(0, len(sections), 2):
        diff = "HYPER" if i == 0 else names.get(sections[i-1].lower())
        body = sections[i].strip()
        if i:
            body = body.rstrip(";").rstrip()
            if not diff or not body.endswith("}"):
                continue
            body = body[:-1].strip()
        match = record.fullmatch(body)
        if not body and not i:
            continue  # ANOTHER-only pages have no common HYPER chart.
        if not match or diff in charts:
            continue
        declared = int(match[1])
        # X selects ANOTHER plus kuro. A separate outer kuro branch starts clean.
        condition = sections[i-1].lower() if i else ""
        parent = "ANOTHER" if condition in ("nested_kuro", "kuro") and "ANOTHER" in states else "HYPER"
        if condition == "pty":
            parent = "BEGINNER"
        if condition == "g":
            parent = "NORMAL"
        if standalone and condition == "leg":
            parent = None
        base, inherited = states.get(parent, ([], []))
        payload = match[2]
        settings = overrides.get("kuro" if diff == "LEGGENDARIA" else condition, "")
        if diff in ("HYPER", "ANOTHER", "LEGGENDARIA") and parent not in timing:
            settings = "".join(non_light) + settings
        if standalone and condition == "leg":
            settings = leg_settings + settings
        prefix = SETTING.match(payload)
        if prefix:
            settings += prefix[0]
            payload = payload[prefix.end():]
        declared_size = sizes[0] if diff in ("ANOTHER", "LEGGENDARIA") else sizes[-1]
        size = declared_size if len(sizes) == 2 else extent
        local = re.findall(r"\bmeasure\s*=\s*(\d+)", settings)
        if local:
            size = declared_size = int(local[-1])
        elif parent in ("NORMAL", "ANOTHER", "BEGINNER") and parent in charts:
            size = declared_size = charts[parent]["measures"]
        elif overrides or re.search(r"\bmeasure\s*=", rest):
            # A longer sibling must not inflate this chart's trailing bars.
            size = measure_extent(payload, declared_size)
        if not 1 <= size <= 4096:
            continue
        timing_parent = None if non_light and diff == "NORMAL" else parent
        context, limits = timing.get(timing_parent, (header, default_limits))
        context += "\n" + settings
        bpm_values = re.findall(r"\bbpm\s*=\s*([^;]+)", settings)
        if bpm_values:
            limits = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", bpm_values[-1])]
            if not limits:
                continue
        lengths = measure_lengths(context, size, pickup=pickup)
        tempos = []
        tempo_source = re.split(r"\btc\s*=\s*\[\s*\]\s*;", context)[-1]
        series = measure_bpms(tempo_source, size, limits[0], tempos)
        tempos.extend(series)
        timing[diff] = context, limits
        charges = []
        try:
            body = re.sub(r"\[\s*measure\s*\]", f"[{size}]", payload)
            bars, rows = decode_measures(body, base, size, lengths, inherited, charges)
        except ValueError:
            # A broken optional difficulty need not invalidate its siblings.
            continue
        states[diff] = bars, charges
        rows = rows[:size]
        lanes = dict(zip(LANES, map(sum, zip(*rows))))
        density = list(map(sum, rows))
        scratch = [row[0] for row in rows]
        total = sum(lanes.values())
        if declared and not total:
            continue
        checks = {
            "length": len(series) == len(density) == len(scratch) == size,
            "bpm": min(tempos) > 0 and max(tempos) < float("inf"),
            "stack": all(0 <= s <= d for s, d in zip(scratch, density)),
            "total": total == sum(density),
            "scratch": sum(scratch) == lanes["scratch"],
        }
        if title == "A" and diff == "ANOTHER":
            checks["lanes"] = lanes == EXPECTED
        charts[diff] = dict(song=title, chart="SP " + diff, declared=declared,
            declared_measures=declared_size, declared_notes_match=total == declared,
            declared_bpm_match=(min(tempos), max(tempos)) == (min(limits), max(limits)),
            bpm=(f"{min(tempos):g}~{max(tempos):g}" if min(tempos) != max(tempos) else f"{series[0]:g}"), measures=size, bpm_series=series,
            scratch_notes=lanes["scratch"], total_notes=total, lane_counts=lanes,
            density=density, scratch_density=scratch, density_sum=sum(density),
            scratch_sum=sum(scratch), peak=max(density),
            peak_bars=[i for i, n in enumerate(density, 1) if n == max(density)],
            checks=checks)
        if radar or any(charges):
            charts[diff].update(chart_timing(
                zip(bars[1:], charges[1:], lengths[1:], series), limits[0],
                tempo_events(tempo_source, size), bool(re.search(r"\bhcn\s*=\s*1", context)), radar))
    if not charts:
        raise ValueError("No SP data")
    return charts


def extract(text):
    return extract_all(text)["ANOTHER"]


def write_db(result, path=ROOT / "data/song_db.json", *, songname=None, for_display=False):
    charts = {"ANOTHER": result} if "checks" in result else result
    if not charts or not all(all(r["checks"].values()) for r in charts.values()):
        raise ValueError("Chart verification failed")
    # Offline imports retain strict declaration checks. The overlay can use
    # internally consistent series even when the page's counters are stale.
    if not for_display and any(not c.get("declared_notes_match", True)
                               and c.get("declared_measures") == c["measures"] for c in charts.values()):
        raise ValueError("Declared notes mismatch")
    title = songname or next(iter(charts.values()))["song"]
    write_batch({title: charts}, path)


def write_batch(batch, path=ROOT / "data/song_db.json"):
    original = path.read_bytes() if path.exists() else None
    db = json.loads(original.decode("utf-8")) if original is not None else {}
    for title, charts in batch.items():
        if not charts or not all(all(c["checks"].values()) for c in charts.values()):
            raise ValueError(f"Chart verification failed: {title}")
        sp = db.setdefault(title, {}).setdefault("SP", {})
        for diff, chart in charts.items():
            entry = sp.setdefault(diff, {})
            for key in ("bpm", "total_notes", "scratch_notes", "lane_counts",
                        "density", "scratch_density", "bpm_series"):
                entry[key] = chart[key]
            for key in ("charges", "duration"):
                if key in chart:
                    entry[key] = chart[key]
                else:
                    entry.pop(key, None)
    payload = (json.dumps(db, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(payload)
        if json.loads(tmp.read_bytes()) != db or (path.read_bytes() if path.exists() else None) != original:
            raise ValueError("Staging failed or DB changed")
        if original != payload:
            tmp.replace(path)
        if path.read_bytes() != payload:
            raise IOError("DB readback failed")
    finally:
        tmp.unlink(missing_ok=True)


def failed_batch(tags):
    from chart_resolver import ChartResolver
    from textage_auto_fetcher import decode, matches_title, normalize

    index = json.loads((ROOT / "data/textage_index.json").read_bytes())
    songs = ChartResolver().musics
    batch = {}
    for tag in tags:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", tag):
            raise ValueError("Invalid tag")
        path = ROOT / "data/textage_cache" / f"failed_{tag}.html"
        charts = extract_all(decode(path.read_bytes()))
        title, = [name for name in songs if index.get(normalize(name), {}).get("tag") == tag]
        if title in batch or not all(matches_title(c["song"], normalize(title), index)
                                     and all(c["checks"].values()) for c in charts.values()):
            raise ValueError(f"Invalid or duplicate chart page: {tag}")
        batch[title] = charts
        print(title, {d: c["total_notes"] for d, c in charts.items()})
    print(len(batch), "songs", sum(map(len, batch.values())), "verified SP charts")
    return batch


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-db", action="store_true")
    parser.add_argument("--failed-tags", nargs="+", help="Local failed HTML tags to merge together")
    args = parser.parse_args()
    if args.failed_tags:
        batch = failed_batch(args.failed_tags)
        if args.write_db:
            write_batch(batch)
            print("PASS: DB readback")
        raise SystemExit(0)
    path, text, encoding = read_source()
    result = extract_all(text)
    print(path.name, encoding)
    for diff, chart in result.items():
        print(diff, "declared", chart["declared"], "total", chart["total_notes"],
              "scratch", chart["scratch_notes"], "bars", chart["measures"], chart["checks"])
    if not all(all(r["checks"].values()) for r in result.values()):
        raise SystemExit("FAIL: count mismatch")
    if args.write_db:
        write_db(result)
        print("PASS: DB readback")
    print("PASS: all chart checks")
