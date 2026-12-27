from pathlib import Path
import sys


def resource_path(root, relative):
    """Prefer installed assets, then PyInstaller's bundled read-only copy."""
    path = Path(root) / relative
    if not path.is_file() and getattr(sys, "frozen", False):
        bundle = Path(getattr(sys, "_MEIPASS", runtime_root() / "_internal"))
        fallback = bundle / relative
        if fallback.is_file():
            return fallback
    return path


def runtime_root(root=None):
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(root) if root is not None else Path(__file__).resolve().parent
