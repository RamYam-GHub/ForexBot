"""Per-account MT5 terminal copies.

The MetaTrader5 Python package talks to ONE terminal per process, and a terminal is logged into ONE
account. So each member account that trades live gets its own slim copy of the installed terminal,
started in portable mode (its own settings, history and login inside the copy's folder).
Copied: terminal64.exe, the broker server list and licence, default profiles and sounds.
NOT copied: saved logins (they live in the installer's AppData, never in the program folder), MetaEditor,
the strategy tester and downloaded price history.
"""
import logging
import shutil
from pathlib import Path

import psutil

log = logging.getLogger("terminals")

_FILES = ["terminal64.exe", "Terminal.ico"]
_CONFIG_FILES = ["servers.dat", "terminal.lic"]
_DIRS = ["Profiles", "Sounds"]
# Algo Trading switched on (orders from Python are refused otherwise); stays on when the account changes
_COMMON_INI = "[Experts]\r\nAllowDllImport=0\r\nEnabled=1\r\nAccount=0\r\nProfile=0\r\nChart=0\r\nApi=0\r\n"


def find_installed_terminal(configured: str | None) -> Path | None:
    """MT5_PATH from .env, else a running terminal64.exe, else the default install folders."""
    if configured and Path(configured).is_file():
        return Path(configured)
    for p in psutil.process_iter(["name", "exe"]):
        try:
            if (p.info["name"] or "").lower() == "terminal64.exe" and p.info["exe"]:
                exe = Path(p.info["exe"])
                if "terminals" not in exe.parts:          # not one of our own copies
                    return exe
        except (psutil.Error, OSError):
            continue
    for base in (r"C:\Program Files\MetaTrader 5", r"E:\Program Files\MetaTrader 5", r"D:\Program Files\MetaTrader 5"):
        exe = Path(base) / "terminal64.exe"
        if exe.is_file():
            return exe
    return None


def ensure_copy(source_exe: Path, dest_dir: Path) -> Path:
    """Create (or refresh) the terminal copy in dest_dir and return its terminal64.exe."""
    src = source_exe.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    exe = dest_dir / "terminal64.exe"
    for f in _FILES:
        s = src / f
        if s.is_file() and (not (dest_dir / f).exists() or (dest_dir / f).stat().st_size != s.stat().st_size):
            if f == "terminal64.exe" and terminal_pids(dest_dir):
                continue                                   # running: can't overwrite, keep the current copy
            shutil.copy2(s, dest_dir / f)
    (dest_dir / "Config").mkdir(exist_ok=True)
    for f in _CONFIG_FILES:
        s = src / "Config" / f
        if s.is_file():
            shutil.copy2(s, dest_dir / "Config" / f)
    ini = dest_dir / "Config" / "common.ini"
    if not ini.exists():
        ini.write_text(_COMMON_INI, encoding="utf-16")
    for d in _DIRS:
        if (src / d).is_dir() and not (dest_dir / d).exists():
            shutil.copytree(src / d, dest_dir / d)
    if not exe.is_file():
        raise RuntimeError(f"Could not create the MT5 terminal copy in {dest_dir}")
    return exe


def terminal_pids(folder: Path) -> list[int]:
    folder = folder.resolve()
    out = []
    for p in psutil.process_iter(["name", "exe"]):
        try:
            if (p.info["name"] or "").lower() == "terminal64.exe" and p.info["exe"] \
                    and Path(p.info["exe"]).resolve().parent == folder:
                out.append(p.pid)
        except (psutil.Error, OSError):
            continue
    return out


def stop_terminal(folder: Path) -> None:
    for pid in terminal_pids(folder):
        try:
            p = psutil.Process(pid)
            p.terminate()
            p.wait(10)
        except psutil.TimeoutExpired:
            p.kill()
        except psutil.Error:
            pass


def remove_copy(folder: Path) -> None:
    stop_terminal(folder)
    shutil.rmtree(folder, ignore_errors=True)
