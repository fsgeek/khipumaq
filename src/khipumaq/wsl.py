"""The Windows side of a WSL machine, read through /mnt/c.

Claude Code, Claude Desktop's Cowork, and Codex on Windows keep their
transcripts under the Windows user profile, where a Linux install cannot run
hooks. On WSL the sweep reads them directly instead: same record formats,
recorded with the Windows path and the Windows machine id, because that is the
machine they came from.
"""

import re
import shutil
import subprocess
from pathlib import Path

INTEROP = Path("/proc/sys/fs/binfmt_misc/WSLInterop")
# systemd's PATH has no Windows directories, so the nightly sweep finds cmd.exe and reg.exe here.
SYSTEM32_DIRS = (Path("/mnt/c/WINDOWS/system32"), Path("/mnt/c/Windows/System32"))


def windows_exe(name):
    """A Windows executable on PATH, else in system32 under /mnt/c, else the bare name."""
    return shutil.which(name) or next((str(d / name) for d in SYSTEM32_DIRS if (d / name).exists()), name)


def _run(*argv):
    # Windows executables resolve relative paths against a Windows cwd.
    if argv[0].endswith(".exe"):
        argv = (windows_exe(argv[0]), *argv[1:])
    return subprocess.run(argv, capture_output=True, text=True, cwd="/mnt/c", timeout=30).stdout.strip()


def on_wsl():
    return INTEROP.exists()


def windows_profile():
    """The Windows user profile as a WSL path, or None when not on WSL."""
    if not on_wsl():
        return None
    try:
        profile = _run("cmd.exe", "/c", "echo %USERPROFILE%")
        path = Path(_run("wslpath", "-u", profile)) if profile else None
    except (OSError, subprocess.SubprocessError):
        return None
    return path if path and path.is_dir() else None


def windows_machine_id():
    """Windows' MachineGuid, un-hyphenated like /etc/machine-id."""
    out = _run("reg.exe", "query", r"HKLM\SOFTWARE\Microsoft\Cryptography", "/v", "MachineGuid")
    m = re.search(r"MachineGuid\s+REG_SZ\s+([0-9a-fA-F-]+)", out)
    return m.group(1).replace("-", "").lower() if m else None


def windows_path(path):
    """/mnt/c/Users/x/f.jsonl -> C:\\Users\\x\\f.jsonl"""
    m = re.match(r"/mnt/([a-z])/(.*)", str(path))
    return f"{m.group(1).upper()}:\\" + m.group(2).replace("/", "\\") if m else str(path)


def sources(profile):
    """(claude_root, codex_root, label) for each Windows transcript tree.
    Cowork keeps one Claude Code projects tree per task; its directory names
    are session paths, so the location, not the name, gives the label."""
    yield profile / ".claude" / "projects", profile / ".codex" / "sessions", None
    cowork = profile / "AppData" / "Roaming" / "Claude" / "local-agent-mode-sessions"
    for projects in sorted(cowork.glob("**/.claude/projects")):
        yield projects, None, "cowork"
