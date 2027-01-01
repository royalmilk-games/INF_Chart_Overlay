"""Local diagnostics. Never serialize exception text, source lines or frame locals."""
import json
import ntpath
import re
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

_lock = threading.RLock()
_root = None
_limit = 512 * 1024
_modules = set("overlay_app launch_overlay spout_capture recog_bridge select_recognizer ocr_worker notes_radar notes_radar_sync official_music_sync chart_resolver textage_auto_fetcher updater obs_server".split())
_events = set("startup capture recognition ocr chart radar official obs update mismatch".split())


def configure(root):
    global _root
    with _lock:
        _root = Path(root) if root is not None else None


def _location(filename, line):
    path = ntpath.normcase(ntpath.normpath(filename))
    base = ntpath.normcase(str(_root)).rstrip("\\")
    if path.startswith(base + "\\") or not ntpath.isabs(path):
        prefix = "<APP_DIR>"
    elif re.match(r"^[a-z]:\\users\\", path):
        prefix = "<USER_DIR>"
    else:
        prefix = "<SYSTEM>"
    module = ntpath.basename(path).removesuffix(".py")
    return f"{prefix}/{module if module in _modules else 'external'}:{line}"


def _exception_kind(exc, event):
    if exc is None:
        return event
    # Only use registered exception classes, never untrusted instance text.
    for cls in type(exc).__mro__:
        module, name = cls.__module__, cls.__name__
        if (module in _modules or module in sys.stdlib_module_names or
                module in {"cv2", "numpy", "OpenGL.error", "SpoutGL", "json.decoder",
                           "urllib.error", "http.client", "PIL", "PIL.Image"}):
            if module in sys.modules and vars(sys.modules[module]).get(name) is cls:
                return f"{module}.{name}"
    return "builtins.Exception"


def record(event, exc=None):
    with _lock:
        if _root is None or event not in _events:
            return
        try:
            cfg = json.loads((_root / "config.json").read_text("utf-8-sig"))
            if cfg.get("bug_log_consent") is not True:
                return
            import obs_server
            from updater import VERSION
            enabled, port = obs_server.options(cfg)
            capture = cfg.get("capture")
            display = cfg.get("display")
            items = display.get("selected_items") if isinstance(display, dict) else None
            legacy = cfg.get("right_panel")
            loop = display.get("auto_loop") if isinstance(display, dict) else None
            if legacy in ("cpi", "radar"):
                items = ["notes_radar" if legacy == "radar" else "clear_rate"]
            elif items is None and isinstance(loop, dict) and loop.get("enabled") is True:
                items = ["clear_rate", "rival_score", "score_class"]
            panel = [k for k in ("clear_rate", "notes_radar", "rival_score", "score_class")
                     if isinstance(items, list) and k in items]
            if not any(k in panel for k in ("clear_rate", "notes_radar")):
                panel.insert(0, "clear_rate")
            exc = exc if exc is not None else sys.exception()
            frames = traceback.walk_tb(exc.__traceback__) if exc else traceback.walk_stack(sys._getframe(1))
            trace = [_location(f.f_code.co_filename, n) for f, n in frames]
            if not exc:
                trace.reverse()
            kind = _exception_kind(exc, event)
            os_info = list(sys.getwindowsversion()[:3]) if sys.platform == "win32" else []
            data = dict(time=datetime.now().astimezone().isoformat(timespec="seconds"),
                        version=VERSION, os=sys.platform, release=os_info,
                        capture="BitBlt" if isinstance(capture, dict) and capture.get("mode") == "bitblt" else "Spout",
                        obs=bool(enabled), port=int(port), side="2P" if cfg.get("play_side") == "2P" else "1P",
                        panel=panel, event=event, error=kind, traceback=trace[-24:])
            payload = (json.dumps(data) + "\n").encode()
            path = _root / "logs" / "inf_chart_overlay_error.log"
            path.parent.mkdir(exist_ok=True)
            if path.exists() and path.stat().st_size + len(payload) > _limit:
                path.replace(path.with_suffix(".log.1"))
            with path.open("ab") as stream:
                stream.write(payload)
        except Exception:
            # Diagnostics must never interrupt capture or startup.
            return
