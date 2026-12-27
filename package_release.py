from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED


def excluded(relative):
    path = Path(relative.lower() if isinstance(relative, str) else str(relative).lower())
    return (any(part in {"logs", "cache", ".cache", "__pycache__"} or part.endswith("_cache")
                for part in path.parts)
            or path.name in {"config.json", "infinitas_music_official.html",
                             "infinitas_official_meta.json", "make_promo_x.py"}
            or path.name.endswith((".mp4", ".mkv", ".log", ".pyc", ".pyo", "_cache.json")))


def package(folder, destination):
    folder = Path(folder).resolve()
    if Path(destination).resolve().is_relative_to(folder):
        raise ValueError("Choose a destination outside the distribution")
    with ZipFile(destination, "x", ZIP_DEFLATED) as archive:
        for path in folder.rglob("*"):
            relative = path.relative_to(folder)
            if excluded(relative):
                continue
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(folder):
                if relative.parts[0] in ("_internal", "INF_Chart_Overlay.exe"):
                    archive.write(path, Path(folder.name) / relative)

if __name__ == "__main__":
    import sys
    package(*sys.argv[1:])
