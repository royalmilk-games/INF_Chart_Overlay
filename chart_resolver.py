"""SP charts keyed by song_db[title]["SP"][difficulty]. Rates use percent units."""
from dataclasses import dataclass
import gzip
import json
from pathlib import Path
import song_identity as identity
from app_paths import runtime_root
import pickle
import unicodedata
from math import isfinite


@dataclass(frozen=True)
class ChartData:
    songname: str
    playmode: str = "SP"
    difficulty: str = ""
    level: int | None = None
    version: str | None = None
    bpm: str | None = None
    total_notes: int | None = None
    scratch_notes: int | None = None
    chord_notes: int | None = None
    lane_counts: dict[str, int] | None = None
    density: list[int] | None = None
    notes_radar: dict[str, float] | None = None
    clear_rate: dict[str, float] | None = None
    rival_score: dict | None = None
    score_class: dict | None = None
    source: str = "unknown"
    scratch_density: list[int] | None = None
    bpm_series: list[float] | None = None
    charges: list[dict] | None = None
    duration: float | None = None
    cpi: dict[str, float | str | None] | None = None


class _TableReader(pickle.Unpickler):
    def find_class(self, module, name):
        raise pickle.UnpicklingError("Only plain music data is supported")


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _level(value):
    return int(value) if str(value) in {str(i) for i in range(1, 13)} else None


CPI_KEYS = ("easy", "normal", "hard", "exhard", "fc")


def _title_key(title):
    return unicodedata.normalize("NFKC", title).strip().casefold()


def _cpi_value(value):
    if isinstance(value, str):
        return value.strip() or None
    if type(value) in (int, float):
        try:
            return float(value) if isfinite(value) else None
        except OverflowError:
            return None
    return None


class ChartResolver:
    def __init__(self, project_root=None, infnotebook_dir="infnotebook"):
        root = runtime_root(project_root)
        try:
            cpi_path = root / "data/cpi_cache.json"
            if not cpi_path.exists():
                cpi_path = root / "data/cpi_reference.json"
            self.cpi_cache = _mapping(json.loads(cpi_path.read_text("utf-8-sig")))
        except (OSError, ValueError):
            import bug_logger
            bug_logger.record("chart")
            self.cpi_cache = {}
        self.cpi_titles = {}
        for title in self.cpi_cache:
            key = _title_key(title)
            # Ambiguous aliases require an exact title.
            self.cpi_titles[key] = None if key in self.cpi_titles else title
        try:
            self.db = _mapping(json.loads((root / "data/song_db.json").read_text("utf-8")))
        except (OSError, ValueError):
            import bug_logger
            bug_logger.record("chart")
            self.db = {}
        try:
            with gzip.open(root / infnotebook_dir / "resources/musictable1.2.res", "rb") as f:
                self.musics = _mapping(_mapping(_TableReader(f).load()).get("musics"))
        except (OSError, EOFError, pickle.UnpicklingError, ValueError):
            import bug_logger
            bug_logger.record("chart")
            self.musics = {}

    def _cpi(self, title, diff):
        if title not in self.cpi_cache:
            title = self.cpi_titles.get(_title_key(title))
        song = _mapping(self.cpi_cache.get(title))
        entry = _mapping(_mapping(song.get("SP", song)).get(diff))
        if not any(k in entry for k in CPI_KEYS):
            return None
        return {k: _cpi_value(entry.get(k)) for k in CPI_KEYS}

    def resolve(self, songname: str, playmode: str = "SP", difficulty: str = "",
                level: int | str | None = None) -> ChartData:
        mode, diff = playmode.upper(), difficulty.upper()
        if diff in ("X", "L", "SPL"):
            diff = "LEGGENDARIA"
        if mode != "SP":
            return ChartData(songname, mode, diff)
        song = _mapping(self.db.get(songname))
        entry = _mapping(song.get(mode)).get(diff)
        title = songname
        if diff == "LEGGENDARIA":
            title = songname.removesuffix("†").rstrip()
            other = title if title != songname else title + "†"
            alternate = _mapping(self.db.get(other))
            leg = _mapping(alternate.get(mode)).get(diff)
            if not _mapping(entry).get("density") and _mapping(leg).get("density"):
                song, entry = alternate, leg
        if not _mapping(entry).get("density"):
            leg_mode = diff == "LEGGENDARIA"
            base = identity.base_title(songname) if leg_mode else songname
            hits = identity.candidates(base, self.db, leg_mode)
            options = [n for n in hits if _mapping(_mapping(self.db[n]).get(mode)).get(diff)]
            if base in self.db and _mapping(self.db[base].get(mode)).get(diff):
                options = [base]
            if len(options) == 1:
                candidate = self.db[options[0]]
                replacement = candidate[mode][diff]
                if not entry or _mapping(replacement).get("density"):
                    song, entry = candidate, replacement
                    title = identity.base_title(options[0]) if leg_mode else options[0]
        chart = _mapping(entry)
        music = _mapping(self.musics.get(title))
        table_level = _mapping(music.get(mode)).get(diff)
        resolved_level = _level(level) or _level(chart.get("level")) or _level(table_level)
        source = "song_db" if isinstance(entry, dict) else (
            "musictable_only" if music else "unknown")
        return ChartData(
            songname, mode, diff,
            level=resolved_level,
            cpi=self._cpi(title, diff) if resolved_level == 12 else None,
            version=song.get("version") or music.get("version"),
            bpm=chart.get("bpm"), total_notes=chart.get("total_notes"),
            scratch_notes=chart.get("scratch_notes"), chord_notes=chart.get("chord_notes"),
            lane_counts=chart.get("lane_counts"), density=chart.get("density"),
            notes_radar=chart.get("notes_radar"), clear_rate=chart.get("clear_rate"),
            rival_score=chart.get("rival_score"), score_class=chart.get("score_class"),
            charges=chart.get("charges"), duration=chart.get("duration"),
            scratch_density=chart.get("scratch_density"), bpm_series=chart.get("bpm_series"),
            source=source,
        )
