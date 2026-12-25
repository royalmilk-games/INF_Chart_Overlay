"""GitHub release checks and staged Windows onedir updates."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen
from zipfile import ZipFile

from packaging.version import Version, InvalidVersion

VERSION = "1.2.1"
DISPLAY_VERSION = VERSION
DEFAULTS = dict(check_on_startup=True, include_prerelease=False, github_repo="royalmilk-games/INF_Chart_Overlay")
EXE = "INF_Chart_Overlay.exe"
LIMIT = 512 * 1024 * 1024


def options(cfg):
    section = cfg.get("update")
    settings = {**DEFAULTS, **(section if isinstance(section, dict) else {})}
    if not settings["github_repo"]:
        settings["github_repo"] = DEFAULTS["github_repo"]
    return settings


class UpdateInfo(tuple):
    """Keep (version, asset) indexing and unpacking for existing callers."""
    def __new__(cls, version, asset, body=""):
        info = super().__new__(cls, (version, asset))
        text = body if isinstance(body, str) else ""
        info.release_notes = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        return info


def choose(releases, repo, prerelease=False, current=VERSION):
    best = Version(current)
    selected = None
    for release in releases:
        if release.get("draft"):
            continue
        try:
            version = Version(re.sub(r"^ver(?=[0-9])", "", str(release.get("tag_name")), flags=re.I))
        except InvalidVersion:
            continue
        if version <= best or (not prerelease and (version.is_prerelease or release.get("prerelease"))):
            continue
        assets = [a for a in release.get("assets", [])
                  if a.get("name", "").lower().endswith(".zip")
                  and a.get("browser_download_url", "").startswith(
                      f"https://github.com/{repo}/releases/download/")]
        named = [a for a in assets if a["name"].lower().startswith("inf_chart_overlay")]
        assets = named or assets
        best = version
        selected = UpdateInfo(str(version), assets[0] if len(assets) == 1 else None, release.get("body"))
    return selected


def check(cfg, manual=False):
    settings = options(cfg)
    repo = settings["github_repo"]
    if not manual and settings["check_on_startup"] is not True:
        return None
    if not repo:
        return None
    if not isinstance(repo, str) or not re.fullmatch(r"[a-zA-Z0-9-]+/[\w-][\w.-]*", repo, re.ASCII):
        raise ValueError("invalid repository")
    url = f"https://api.github.com/repos/{repo}/releases?per_page=100"
    with urlopen(Request(url, headers={"Accept": "application/vnd.github+json"}), timeout=5) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("response size")
    return choose(json.loads(raw), repo, settings["include_prerelease"] is True)


def unpack(archive, target):
    with ZipFile(archive) as z:
        entries = z.infolist()
        if len(entries) > 30000 or sum(i.file_size for i in entries) > 2 * LIMIT:
            raise ValueError("archive size")
        roots = []
        for info in entries:
            parts = info.filename.rstrip("/").split("/")
            if (any(p in ("", ".", "..") or p.endswith((" ", ".")) or
                    re.search(r'[\\:*?"<>|\x00-\x1f]', p) or Path(p).is_reserved() for p in parts)
                    or stat.S_ISLNK(info.external_attr >> 16)):
                raise ValueError("unsafe archive")
            if parts[-1] == EXE and len(parts) <= 2:
                roots.append(parts[:-1])
        if len(roots) != 1:
            raise ValueError("missing or duplicate application")
        root, = roots
        for info in entries:
            parts = info.filename.split("/")
            if info.is_dir() or parts[:len(root)] != root:
                continue
            rel = parts[len(root):]
            if rel != [EXE] and not (len(rel) > 1 and rel[0] == "_internal"):
                continue
            path = target.joinpath(*rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    with (target / EXE).open("rb") as f:
        if f.read(2) != b"MZ":
            raise ValueError("invalid executable")
        f.seek(60)
        f.seek(int.from_bytes(f.read(4), "little"))
        if f.read(4) != b"PE\0\0":
            raise ValueError("invalid PE header")
    internal = target / "_internal"
    if not (internal / "base_library.zip").is_file() or not list(internal.glob("python3??.dll")):
        raise ValueError("incomplete runtime")
    with ZipFile(internal / "base_library.zip") as library:
        if not library.namelist():
            raise ValueError("empty runtime")


def prepare(asset):
    if not getattr(sys, "frozen", False) or Path(sys.executable).name != EXE:
        raise RuntimeError("distribution only")
    with tempfile.TemporaryDirectory(prefix="inf-release-") as tmp:
        archive = Path(tmp) / "release.zip"
        digest = hashlib.sha256()
        with urlopen(asset["browser_download_url"], timeout=5) as src, archive.open("xb") as dst:
            if not src.geturl().startswith("https://"):
                raise ValueError("insecure download")
            while chunk := src.read(256 * 1024):
                if dst.tell() + len(chunk) > LIMIT:
                    raise ValueError("download size")
                digest.update(chunk)
                dst.write(chunk)
        if asset.get("digest") and asset["digest"] != "sha256:" + digest.hexdigest():
            raise ValueError("digest mismatch")
        if archive.stat().st_size != asset["size"]:
            raise ValueError("incomplete download")
        payload = Path(tmp) / "payload"
        unpack(archive, payload)
        base = Path(sys.executable).parent
        stage = Path(tempfile.mkdtemp(prefix=".inf-update-", dir=base))
        try:
            shutil.copytree(payload, stage / "new")
            start_helper(stage)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise


# Paths are environment values, never interpolated into PowerShell source.
HELPER = r"""
$ErrorActionPreference = 'Stop'
$stage = $env:INF_UPDATE_STAGE
$base = Split-Path -Parent $stage
$old = Join-Path $stage 'previous'
$new = Join-Path $stage 'new'
$exe = 'INF_Chart_Overlay.exe'
$parent = Get-Process -Id ([int]$env:INF_UPDATE_PID)
[void][IO.Directory]::CreateDirectory($old)
[IO.File]::WriteAllText((Join-Path $stage 'ready'), 'ready')
if (!$parent.WaitForExit(120000)) { exit 1 }
$installed = @()
try {
    foreach ($name in @($exe, '_internal')) {
        Move-Item -LiteralPath (Join-Path $base $name) -Destination $old
    }
    foreach ($name in @('_internal', $exe)) {
        Move-Item -LiteralPath (Join-Path $new $name) -Destination $base
        $installed += $name
    }
    Start-Process -FilePath (Join-Path $base $exe) -WorkingDirectory $base
} catch {
    foreach ($name in $installed) {
        Move-Item -LiteralPath (Join-Path $base $name) -Destination $new
    }
    foreach ($name in @('_internal', $exe)) {
        $saved = Join-Path $old $name
        if (Test-Path -LiteralPath $saved) { Move-Item -LiteralPath $saved -Destination $base }
    }
    Start-Process -FilePath (Join-Path $base $exe) -WorkingDirectory $base
}
"""


def start_helper(stage):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    proc = subprocess.Popen([str(shell), "-NoProfile", "-NonInteractive", "-Command", HELPER],
                            cwd=stage, creationflags=subprocess.CREATE_NO_WINDOW,
                            env={**os.environ, "INF_UPDATE_STAGE": str(stage),
                                 "INF_UPDATE_PID": str(os.getpid())})
    deadline = time.monotonic() + 5
    while not (stage / "ready").is_file():
        if proc.poll() is not None:
            raise RuntimeError("helper failed")
        if time.monotonic() > deadline:
            proc.kill()
            proc.wait()
            raise TimeoutError()
        time.sleep(.05)

