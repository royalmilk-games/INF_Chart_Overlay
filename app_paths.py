from pathlib import Path
import sys


def runtime_root(root=None):
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(root) if root is not None else Path(__file__).resolve().parent
