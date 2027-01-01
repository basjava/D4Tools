"""Check Gitee Releases and perform in-app self-updates for D4Tools."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

GITEE_OWNER = "basjava"
GITEE_REPO = "D4Tools"
RELEASES_API = f"https://gitee.com/api/v5/repos/{GITEE_OWNER}/{GITEE_REPO}/releases/latest"
RELEASES_PAGE = f"https://gitee.com/{GITEE_OWNER}/{GITEE_REPO}/releases"
UPDATE_POLL_INTERVAL_SECONDS = 180
DOWNLOAD_CHUNK_BYTES = 64 * 1024
MIN_EXE_BYTES = 1_000_000

_PYI_ENV_KEYS = frozenset({
    "_MEIPASS",
    "_MEIPASS2",
    "_PYI_ARCHIVE_FILE",
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
    "TCL_LIBRARY",
    "TK_LIBRARY",
    "PYTHONPATH",
    "PYTHONHOME",
})


class UpdateCancelledError(Exception):
    """Raised when the user cancels an in-progress update download."""


def parse_version(text):
    """Return ``(major, minor, patch)`` from tags like ``v0.7.1`` / ``0.7.1-preview.1``."""
    raw = str(text or "").strip().lstrip("vV")
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", raw)
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_newer(latest, current):
    """True when ``latest`` is a higher ``major.minor.patch`` than ``current``."""
    left = parse_version(latest)
    right = parse_version(current)
    if left is None or right is None:
        return False
    return left > right


def select_exe_asset(assets):
    """Pick the downloadable Windows EXE asset from a Gitee release payload.

    Prefers an exact ``D4Tools.exe`` attachment and falls back to the first
    ``.exe`` attachment with an HTTP(S) download URL.
    """
    if not isinstance(assets, list):
        return None, None
    fallback = None
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        if not url.startswith(("https://", "http://")):
            continue
        lower = name.lower()
        if lower == "d4tools.exe":
            return name, url
        if fallback is None and (lower.endswith(".exe") or url.lower().split("?", 1)[0].endswith(".exe")):
            fallback = (name or "D4Tools.exe", url)
    return fallback if fallback is not None else (None, None)


def check_latest_release(current_version, timeout=10):
    """Return a status dict for the latest Gitee release.

    Keys: ``status`` in {``update``, ``current``, ``error``}, plus optional
    ``latest``, ``tag``, ``url``, ``download_url``, ``asset_name``, ``notes``,
    ``message``.
    """
    request = Request(
        RELEASES_API,
        headers={
            "User-Agent": f"D4Tools/{current_version}",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
        logging.info("Update check failed: %s", exc)
        return {"status": "error", "message": str(exc), "url": RELEASES_PAGE}

    if not isinstance(payload, dict):
        return {"status": "error", "message": "invalid release payload", "url": RELEASES_PAGE}

    tag = str(payload.get("tag_name") or "").strip()
    default_url = f"{RELEASES_PAGE}/tag/{tag}" if tag else RELEASES_PAGE
    url = str(payload.get("html_url") or default_url).strip() or RELEASES_PAGE
    if not tag:
        return {"status": "error", "message": "missing tag_name", "url": url}

    asset_name, download_url = select_exe_asset(payload.get("assets"))
    notes = str(payload.get("body") or "").strip()
    latest = tag.lstrip("vV")
    if is_newer(tag, current_version):
        return {
            "status": "update",
            "latest": latest,
            "tag": tag,
            "url": url,
            "download_url": download_url,
            "asset_name": asset_name,
            "notes": notes,
        }
    return {
        "status": "current",
        "latest": latest,
        "tag": tag,
        "url": url,
        "download_url": download_url,
        "asset_name": asset_name,
        "notes": notes,
    }


def is_frozen_exe():
    """True when running from a packaged Windows ``.exe`` (PyInstaller)."""
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return False
    return Path(sys.executable).suffix.lower() == ".exe"


def current_exe_path():
    """Return the resolved path of the running packaged EXE, or ``None``."""
    if not is_frozen_exe():
        return None
    return Path(sys.executable).resolve()


def is_dir_writable(directory):
    """Return True if the current process can create and remove a file in *directory*."""
    directory = Path(directory)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        fd, probe = tempfile.mkstemp(prefix=".d4tools-write-", suffix=".tmp", dir=str(directory))
        os.close(fd)
        os.unlink(probe)
        return True
    except OSError:
        return False


def download_release_exe(
    download_url,
    dest_path,
    *,
    current_version="0.0.0",
    progress_cb=None,
    cancel_event=None,
    timeout=30,
    min_bytes=MIN_EXE_BYTES,
):
    """Download and verify a Windows PE executable to *dest_path*.

    Calls ``progress_cb(downloaded_bytes, total_bytes, speed_bps)`` while
    streaming. Raises :class:`UpdateCancelledError` if *cancel_event* is set,
    or :class:`ValueError` / :class:`OSError` on invalid/incomplete downloads.
    """
    if not download_url or not str(download_url).startswith(("https://", "http://")):
        raise ValueError("Invalid download URL")

    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_name(dest_path.name + ".part")
    request = Request(
        download_url,
        headers={
            "User-Agent": f"D4Tools/{current_version}",
            "Accept": "*/*",
            "Cache-Control": "no-cache",
        },
    )

    started = time.monotonic()
    last_report = 0.0
    downloaded = 0
    total = 0
    header_magic = bytearray()

    try:
        with urlopen(request, timeout=timeout) as response:
            content_type = str(response.headers.get("Content-Type") or "").lower()
            if content_type.startswith(("text/html", "application/json", "text/plain")):
                raise ValueError(f"Unexpected content type: {content_type}")
            raw_len = response.headers.get("Content-Length")
            if raw_len and str(raw_len).strip().isdigit():
                total = int(str(raw_len).strip())

            with part_path.open("wb") as handle:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCancelledError("Download cancelled")
                    chunk = response.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    if len(header_magic) < 2:
                        header_magic.extend(chunk[: 2 - len(header_magic)])
                    handle.write(chunk)
                    downloaded += len(chunk)
                    now = time.monotonic()
                    if progress_cb is not None and (now - last_report >= 0.1 or (total and downloaded >= total)):
                        elapsed = max(now - started, 0.05)
                        progress_cb(downloaded, total, downloaded / elapsed)
                        last_report = now

        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("Download cancelled")
        if bytes(header_magic[:2]) != b"MZ":
            raise ValueError("Downloaded file is not a valid Windows executable")
        if total > 0 and downloaded != total:
            raise ValueError(f"Incomplete download ({downloaded}/{total} bytes)")
        if downloaded < min_bytes:
            raise ValueError(f"Downloaded file is unexpectedly small ({downloaded} bytes)")

        os.replace(part_path, dest_path)
        if progress_cb is not None:
            elapsed = max(time.monotonic() - started, 0.05)
            progress_cb(downloaded, total or downloaded, downloaded / elapsed)
        return dest_path
    except Exception:
        try:
            if part_path.exists():
                part_path.unlink()
        except OSError:
            pass
        raise


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _clean_subprocess_env(base_env=None):
    """Strip PyInstaller bootstrap variables so relaunched EXEs start cleanly."""
    env = dict(os.environ if base_env is None else base_env)
    for key in list(env):
        if key in _PYI_ENV_KEYS or key.startswith("_PYI_"):
            env.pop(key, None)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and "PATH" in env:
        norm_mei = os.path.normcase(os.path.normpath(str(meipass)))
        parts = [
            entry for entry in env["PATH"].split(os.pathsep)
            if os.path.normcase(os.path.normpath(entry)) != norm_mei
        ]
        env["PATH"] = os.pathsep.join(parts)
    return env


def build_updater_script(staged_exe, target_exe, pid, backup_path, log_path):
    """Build a PowerShell script that replaces *target_exe* after *pid* exits."""
    return f"""$ErrorActionPreference = 'Stop'
$PidToWait = {int(pid)}
$Source = {_ps_quote(Path(staged_exe).resolve())}
$Target = {_ps_quote(Path(target_exe).resolve())}
$Backup = {_ps_quote(Path(backup_path).resolve())}
$LogFile = {_ps_quote(Path(log_path).resolve())}
$ScriptPath = $MyInvocation.MyCommand.Path

function Write-Log([string]$Message) {{
    try {{
        $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        Add-Content -LiteralPath $LogFile -Value "[$ts] $Message" -Encoding UTF8
    }} catch {{}}
}}

Write-Log "Updater started (pid=$PidToWait, source=$Source, target=$Target)"

for ($i = 0; $i -lt 60; $i++) {{
    $proc = Get-Process -Id $PidToWait -ErrorAction SilentlyContinue
    if (-not $proc) {{ break }}
    Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 500

$expectedSize = (Get-Item -LiteralPath $Source).Length
$copied = $false
for ($attempt = 1; $attempt -le 60; $attempt++) {{
    try {{
        if (Test-Path -LiteralPath $Target) {{
            Copy-Item -LiteralPath $Target -Destination $Backup -Force -ErrorAction SilentlyContinue
        }}
        Copy-Item -LiteralPath $Source -Destination $Target -Force
        $actualSize = (Get-Item -LiteralPath $Target).Length
        if ($actualSize -eq $expectedSize) {{
            $copied = $true
            break
        }}
    }} catch {{
        Write-Log "Attempt $attempt failed: $($_.Exception.Message)"
    }}
    Start-Sleep -Milliseconds 500
}}

if (-not $copied) {{
    Write-Log "ERROR: Could not replace $Target after 60 attempts."
    if (Test-Path -LiteralPath $Backup) {{
        try {{ Copy-Item -LiteralPath $Backup -Destination $Target -Force }} catch {{}}
    }}
    exit 1
}}

Write-Log "Replaced $Target successfully ($expectedSize bytes)."
Remove-Item -LiteralPath $Backup -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $Source -Force -ErrorAction SilentlyContinue

$workDir = Split-Path -LiteralPath $Target -Parent
try {{
    Start-Process -FilePath $Target -WorkingDirectory $workDir
    Write-Log "Relaunched $Target"
}} catch {{
    Write-Log "ERROR: Failed to relaunch $Target : $($_.Exception.Message)"
    exit 1
}} finally {{
    Remove-Item -LiteralPath $ScriptPath -Force -ErrorAction SilentlyContinue
}}
"""


def launch_self_updater(staged_exe, target_exe, *, pid=None, work_dir=None):
    """Spawn a detached hidden PowerShell updater that replaces *target_exe* and relaunches it."""
    staged_exe = Path(staged_exe).resolve()
    target_exe = Path(target_exe).resolve()
    if not staged_exe.is_file():
        raise FileNotFoundError(f"Staged update EXE not found: {staged_exe}")

    staging_dir = Path(work_dir).resolve() if work_dir is not None else staged_exe.parent
    staging_dir.mkdir(parents=True, exist_ok=True)
    pid = os.getpid() if pid is None else int(pid)
    script_path = staging_dir / f"apply-update-{pid}.ps1"
    backup_path = staging_dir / "D4Tools.exe.bak"
    log_path = staging_dir.parent / "updater.log"

    script_text = build_updater_script(staged_exe, target_exe, pid, backup_path, log_path)
    script_path.write_text(script_text, encoding="utf-8-sig")

    flags = 0
    if sys.platform == "win32":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script_path),
        ],
        cwd=str(staging_dir),
        env=_clean_subprocess_env(),
        creationflags=flags,
        close_fds=True,
    )
    return script_path


def launch_executable(exe_path):
    """Launch a standalone executable in its own working directory with a clean env."""
    exe_path = Path(exe_path).resolve()
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [str(exe_path)],
        cwd=str(exe_path.parent),
        env=_clean_subprocess_env(),
        creationflags=flags,
        close_fds=True,
    )


def cleanup_stale_updates(update_dir, max_age_seconds=120):
    """Best-effort removal of old temporary update artifacts."""
    update_dir = Path(update_dir)
    if not update_dir.is_dir():
        return
    cutoff = time.time() - max_age_seconds
    for path in update_dir.iterdir():
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".part", ".ps1", ".bak", ".exe"}:
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass
