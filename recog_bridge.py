from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from app_paths import runtime_root
import sys
import json
from threading import Event, Thread
from time import monotonic

import numpy as np


@dataclass(frozen=True)
class RecogSnapshot:
    playmode: str | None = None
    difficulty: str | None = None
    level: str | int | None = None
    songname: str | None = None
    is_sp: bool = False
    error: str | None = None
    selecting: bool = False


def normalize_difficulty(raw: str | None) -> str | None:
    s = (raw or "").strip().upper()
    return {"B": "BEGINNER", "N": "NORMAL", "H": "HYPER", "A": "ANOTHER",
            "X": "LEGGENDARIA", "L": "LEGGENDARIA", "LEG": "LEGGENDARIA"}.get(s, s or None)


def _validate_frame(frame: object) -> np.ndarray | None:
    if (not isinstance(frame, np.ndarray) or frame.ndim != 3
            or frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8):
        return None
    return frame


class SpRecognitionBridge:
    def __init__(self, project_root: Path | None = None, infnotebook_dir: str = "infnotebook"):
        root = runtime_root(project_root)
        path = str((root / infnotebook_dir).resolve())
        if path not in sys.path:
            sys.path.insert(0, path)
        self.last_valid_sp: RecogSnapshot | None = None
        self.errors: list[str] = []

        self._regions = None
        self._previous = None
        self._snapshot = None
        self._stable = None
        self._settle_at = 0.0
        self._retry_at = 0.0
        self._invalidate = Event()

    def invalidate(self):
        # The GUI may signal while the worker is inside OCR.
        self._invalidate.set()

    def poll_changed(self, frame, on_row_change=None):
        """Compare against the last recognized frame, never retaining the full image."""
        valid = _validate_frame(frame) is not None
        if self._invalidate.is_set() or not valid:
            self._invalidate.clear()
            self._previous = self._snapshot = self._stable = None
        if not valid:
            return self.poll(frame)
        if self._regions is None:
            from select_recognizer import ROOT
            rects = json.loads((ROOT / "select_rects_1080p.json").read_text(encoding="utf-8"))
            self._regions = [rects[key] for key in ("sp_badge", "selected_row")]
            self._title_rect = rects["selected_row_subrects"]["song_title"]
            self._level_rect = rects["selected_row_subrects"]["level_badge"]
        crops = [frame[y:b, x:r] for x, y, r, b in self._regions]
        # Keep a stable reference so gradual scrolling also accumulates.
        x, y, r, b = self._title_rect
        from select_recognizer import title_ink, dim_ink, color_masks
        title = crops[1][y:b, x:r, :3]
        mask = title_ink(title)
        if np.count_nonzero(mask) < 24:
            mask = mask | dim_ink(title)
        x, y, r, b = self._level_rect
        badge_rgb = crops[1][y:b, x:r, :3]
        levels = np.stack(list(color_masks(badge_rgb).values()))
        if not levels.any():
            levels = np.stack(list(color_masks(badge_rgb, dim=True).values()))
        badge = crops[0][:, :, :3]
        cyan = (badge[:, :, 0] < 80) & (badge[:, :, 1:].min(axis=2) > 180)
        first = self._previous is None
        row_changed = False
        same = False
        now = monotonic()
        if not first:
            delta = np.count_nonzero(mask != self._title_mask)
            area = np.count_nonzero(mask | self._title_mask)
            row_changed = delta >= max(24, .32 * area)
            if area >= 24:
                same = (not row_changed and np.count_nonzero(cyan != self._cyan) < 40
                        and np.count_nonzero(levels != self._levels) < 32)
            else:
                # With no usable lettering, keep retrying on changed input.
                same = all(np.array_equal(a, b) for a, b in zip(crops, self._previous))
        if row_changed and on_row_change is not None:
            on_row_change()
        if first or row_changed:
            self._retry_at = 0.0
        elif now < self._retry_at and self._snapshot is not None:
            return self._snapshot, False
        force = False
        if not same:
            self._snapshot = None
            self._title_mask, self._levels, self._cyan = mask, levels, cyan
            self._previous = [a.copy() for a in crops]
            self._stable = None if first else 0
            self._settle_at = now + (0.5 if mask.any() else 0.16)
        elif self._stable is not None:
            self._stable += 1
            if now >= self._settle_at or (self._stable >= 2 and not mask.any()):
                force = True
                self._stable = None
        last = self._snapshot
        if (same and not force and last and last.is_sp and last.songname
                and last.difficulty and last.level and not last.error):
            return last, False
        self._snapshot = None
        previous_song = self.last_valid_sp
        observation, updated = self.poll(frame)
        # Start the delay after the blocking OCR call finishes.
        if observation.is_sp and observation.level is not None and not observation.songname:
            self._retry_at = monotonic() + 0.5
        else:
            self._retry_at = 0.0
        if row_changed and observation.is_sp:
            # A moving row may still read as the old title. Recheck that case
            # on the first stationary frame; reuse a newly recognized chart.
            if observation != previous_song:
                self._snapshot = observation
            return RecogSnapshot(playmode="SP", is_sp=True, selecting=True,
                                 error=observation.error), False
        self._snapshot = observation
        return observation, updated

    def poll(self, np_value_informations: np.ndarray | None) -> tuple[RecogSnapshot, bool]:
        """Return this frame's observation and whether last_valid_sp was updated."""
        self.errors.clear()
        frame = _validate_frame(np_value_informations)
        if frame is None:
            return RecogSnapshot(error="invalid_frame_shape"), False

        try:
            from select_recognizer import recognize_select_image

            result = recognize_select_image(frame)
            mode = result["playmode"]
            if mode != "SP" or not result["is_sp"]:
                return RecogSnapshot(playmode=mode), False

            song = (result["songname"] or "").strip() or None
            error = result.get("error", "ocr_error") if result.get("method") == "ocr_error" else None
            if error:
                self.errors.append(error)
            snapshot = RecogSnapshot(
                playmode=mode,
                difficulty=normalize_difficulty(result["difficulty"]),
                level=result["level"],
                songname=song,
                is_sp=True,
                error=error,
            )
        except Exception as exc:
            error = f"select_recognizer: {type(exc).__name__}"
            self.errors.append(error)
            return RecogSnapshot(error=error), False

        # Accepted snapshots always share mode=SP, is_sp=True and error=None.
        if error or not song or snapshot == self.last_valid_sp:
            return snapshot, False
        self.last_valid_sp = snapshot
        return snapshot, True

class CaptureWorker(Thread):
    """Single in-flight request. Create and release the GL context on this thread."""
    def __init__(self, provider, bridge, deliver, on_row_change=None):
        super().__init__(name="overlay-recognition")
        self.provider = provider
        self.bridge = bridge
        self.deliver = deliver
        self.on_row_change = on_row_change
        self.request = Event()
        self.stopping = Event()

    def stop(self):
        self.stopping.set()
        self.request.set()
        self.join()

    def run(self):
        try:
            while self.request.wait():
                self.request.clear()
                if self.stopping.is_set():
                    break
                try:
                    frame = self.provider()
                    status = getattr(self.provider, "status", "")
                    result = None
                    if frame is not None and not self.stopping.is_set():
                        result = self.bridge.poll_changed(frame, self.on_row_change)
                    elif frame is None:
                        self.bridge.invalidate()
                    del frame
                except Exception as exc:
                    result = (RecogSnapshot(error=type(exc).__name__), False)
                    status = ""
                if not self.stopping.is_set():
                    self.deliver(result, status)
        finally:
            close = getattr(self.provider, "close", None)
            if close is not None:
                close()
