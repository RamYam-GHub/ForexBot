"""One trading worker process per member: the existing engine (app.main) with that member's data folder
and active account. The gateway starts, health-checks, restarts and stops them, and is the only thing
that talks to them (127.0.0.1 + a random per-worker API key)."""
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import psutil

from app.gateway import terminals
from app.gateway.db import Database
from app.gateway.security import SecretBox

log = logging.getLogger("workers")
ROOT = Path(__file__).resolve().parents[2]

# Only these variables are inherited from the gateway: never the admin's .env secrets.
_SYSTEM_ENV = {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "APPDATA",
               "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMPUTERNAME",
               "USERNAME", "HOMEDRIVE", "HOMEPATH", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
               "COMSPEC", "VIRTUAL_ENV", "HOME", "LANG", "TZ", "PUBLIC", "ALLUSERSPROFILE", "COMMONPROGRAMFILES"}
MAX_RESTARTS = 3            # within RESTART_WINDOW seconds, then the worker is left "failed"
RESTART_WINDOW = 600
START_TIMEOUT = 90          # seconds a worker may take to answer its first health check


@dataclass
class Worker:
    user_id: int
    account_id: int
    kind: str                       # paper | mt5
    label: str
    port: int = 0
    key: str = ""
    feed_key: str = ""
    proc: subprocess.Popen | None = None
    ps: psutil.Process | None = None
    status: str = "starting"        # starting | running | error | crashed | failed | stopped
    error: str | None = None
    started_at: float = 0.0
    restarts: list = field(default_factory=list)
    health: dict = field(default_factory=dict)
    terminal_dir: Path | None = None
    log_path: Path | None = None
    cpu_procs: dict = field(default_factory=dict)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def public(self) -> dict:
        return {"user_id": self.user_id, "account_id": self.account_id, "kind": self.kind, "label": self.label,
                "status": self.status, "error": self.error, "pid": self.proc.pid if self.proc else None,
                "uptime_s": int(time.time() - self.started_at) if self.started_at and self.status == "running" else 0,
                "restarts": len(self.restarts), "health": {k: v for k, v in self.health.items() if k != "pid"}}


def _tree(ps: psutil.Process | None) -> list[psutil.Process]:
    """The worker process and its children: on Windows the venv's python.exe is a launcher that runs the real
    interpreter as a child, so memory, CPU and kills must cover the whole tree."""
    if not ps:
        return []
    try:
        return [ps, *ps.children(recursive=True)]
    except psutil.Error:
        return [ps]


def _kill_tree(ps: psutil.Process | None) -> None:
    for p in reversed(_tree(ps)):
        try:
            p.kill()
        except psutil.Error:
            pass


_MT5_HINTS = {
    "-10005": "The MT5 terminal did not finish logging in. Check the login number, password and server name, "
              "and that the server is reachable.",
    "-10004": "Lost connection to the MT5 terminal.",
    "-10003": "The MT5 terminal could not be started.",
    "-6": "MT5 rejected the login: wrong login number, password or server.",
    "-2": "MT5 rejected the login details (invalid parameters).",
}


def friendly_error(err: str | None) -> str | None:
    """Plain-language explanation in front of a raw MT5 error such as "(-10005, 'IPC timeout')"."""
    if not err:
        return err
    for code, hint in _MT5_HINTS.items():
        if f"({code}," in err:
            return f"{hint} [{err}]"
    return err


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class WorkerManager:
    def __init__(self, db: Database, box: SecretBox, data_dir: Path, env: dict, gateway_port: int):
        self.db, self.box, self.data_dir, self.env, self.gateway_port = db, box, data_dir, env, gateway_port
        self.feed_key = secrets.token_urlsafe(24)       # member paper workers -> gateway feed proxy
        self.workers: dict[int, Worker] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._pids_file = data_dir / "workers.json"
        self._limits_file = data_dir / "limits.json"     # admin-set trading limits (Admin page)
        self._http = httpx.Client(timeout=httpx.Timeout(30, connect=3), limits=httpx.Limits(keepalive_expiry=2))
        self.installed_terminal = terminals.find_installed_terminal(env.get("MT5_PATH"))

    # ---------- paths ----------
    def member_dir(self, uid: int) -> Path:
        return self.data_dir / "members" / str(int(uid))

    def terminal_dir(self, aid: int) -> Path:
        return self.data_dir / "terminals" / f"acct_{int(aid)}"

    # ---------- lifecycle ----------
    def start_all(self) -> None:
        self._kill_orphans()
        admins_first = sorted(self.db.users("active"), key=lambda u: u["role"] != "admin")
        for u in admins_first:
            self.ensure(u["id"])
        threading.Thread(target=self._monitor, name="worker-monitor", daemon=True).start()

    def shutdown(self) -> None:
        self._stop.set()
        for uid in list(self.workers):
            self.stop(uid, "gateway shutting down", stop_terminal=False)

    def ensure(self, uid: int) -> Worker | None:
        """Start the member's worker if they are active and have an active account; else make sure it's stopped."""
        u = self.db.user(uid)
        acct = self.db.active_account(uid) if u else None
        with self._lock:
            w = self.workers.get(uid)
            if not u or u["status"] != "active" or not acct:
                if w:
                    self.stop(uid, "member not active")
                return None
            if w and w.account_id == acct["id"] and w.status not in ("stopped", "failed"):
                return w
            if w:
                self.stop(uid, "account changed")
            w = Worker(uid, acct["id"], acct["kind"], acct["label"])
            self.workers[uid] = w
        threading.Thread(target=self._spawn, args=(w, acct, u), name=f"spawn-{uid}", daemon=True).start()
        return w

    def restart(self, uid: int) -> Worker | None:
        self.stop(uid, "restart requested")
        with self._lock:
            self.workers.pop(uid, None)
        return self.ensure(uid)

    def stop(self, uid: int, reason: str = "", stop_terminal: bool = True) -> None:
        with self._lock:
            w = self.workers.get(uid)
        if not w:
            return
        w.status, w.error = "stopped", reason or None
        # remember the whole tree first: once the launcher exits its children can't be looked up any more
        tree = {p.pid: p for p in [*_tree(w.ps), *w.cpu_procs.values()]}
        if w.proc and w.proc.poll() is None:
            try:
                self._http.post(f"{w.url}/api/internal/shutdown", headers={"X-API-Key": w.key}, timeout=3)
                w.proc.wait(10)
            except Exception:
                pass
        for p in tree.values():
            try:
                if p.is_running():
                    p.kill()
            except psutil.Error:
                pass
        if stop_terminal and w.terminal_dir and w.terminal_dir.parent == self.data_dir / "terminals":
            terminals.stop_terminal(w.terminal_dir)          # our own copy: free its RAM
        self._save_pids()
        log.info("worker for user %s stopped (%s)", uid, reason)

    def forget(self, uid: int) -> None:
        self.stop(uid, "removed")
        with self._lock:
            self.workers.pop(uid, None)

    def _spawn(self, w: Worker, acct: dict, user: dict) -> None:
        try:
            env = self._worker_env(w, acct, user)
        except Exception as e:
            w.status, w.error = "failed", str(e)
            log.error("worker for user %s not started: %s", w.user_id, e)
            return
        logs = self.data_dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        w.log_path = logs / f"worker_{w.user_id}.log"
        w.port, w.started_at, w.status, w.error, w.health = int(env["PORT"]), time.time(), "starting", None, {}
        cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", env["PORT"],
               "--log-level", "warning"]
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with open(w.log_path, "ab") as out:
            out.write(f"\n===== start {time.strftime('%Y-%m-%d %H:%M:%S')} account {acct['id']} ({acct['kind']}) =====\n"
                      .encode())
            w.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT,
                                      stdin=subprocess.DEVNULL, creationflags=flags)
        try:
            w.ps = psutil.Process(w.proc.pid)
            w.cpu_procs = {}
        except psutil.Error:
            w.ps = None
        self._save_pids()
        log.info("worker for user %s started: pid %s port %s (%s)", w.user_id, w.proc.pid, w.port, acct["kind"])

    def _worker_env(self, w: Worker, acct: dict, user: dict) -> dict:
        e = self.env
        is_admin = user["role"] == "admin"
        member_dir = self.member_dir(w.user_id)
        member_dir.mkdir(parents=True, exist_ok=True)
        w.key, w.feed_key = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        env = {k: v for k, v in os.environ.items() if k.upper() in _SYSTEM_ENV}
        env.update({
            "FB_WORKER": "1", "FB_PARENT_PID": str(os.getpid()), "PORT": str(_free_port()), "PYTHONUNBUFFERED": "1",
            "API_KEY": w.key, "FEED_KEY": w.feed_key, "DATA_DIR": str(member_dir),
            "POLL_SECONDS": e.get("POLL_SECONDS", "5"), "MAX_DAILY_LOSS_PCT": e.get("MAX_DAILY_LOSS_PCT", "3"),
            "MAX_OPEN_POSITIONS": str(self.max_positions_for(w.user_id)), "ADVISOR_HOURS": e.get("ADVISOR_HOURS", "6") if is_admin else "0",
            "MT5_SERVER_TZ": e.get("MT5_SERVER_TZ", "ny+7"),
            "TELEGRAM_BOT_TOKEN": e.get("TELEGRAM_BOT_TOKEN", "") if user["telegram_chat_id"] else "",
            "TELEGRAM_CHAT_ID": user["telegram_chat_id"] or "",
            "TELEGRAM_NOTIFY_TRAILING": e.get("TELEGRAM_NOTIFY_TRAILING", "false"),
            "TELEGRAM_NOTIFY_ERRORS": e.get("TELEGRAM_NOTIFY_ERRORS", "true"),
            # one Telegram command listener per bot token: only the admin's worker answers commands
            "TELEGRAM_COMMANDS": e.get("TELEGRAM_COMMANDS", "true") if is_admin else "false",
            "TELEGRAM_ALLOWED_USER_IDS": e.get("TELEGRAM_ALLOWED_USER_IDS", "") if is_admin else "",
            "ANTHROPIC_API_KEY": e.get("ANTHROPIC_API_KEY", "") if is_admin or e.get("MEMBERS_ASSISTANT") == "1" else "",
        })
        if acct["kind"] == "paper":
            env.update({"BROKER": "feedpaper", "FEED_URL": f"http://127.0.0.1:{self.gateway_port}/internal/feed",
                        "PAPER_STATE_FILE": str(member_dir / f"paper_{acct['id']}.json")})
            env["FEED_KEY"] = self.feed_key   # the paper broker sends this to the gateway's feed proxy
            w.feed_key = ""                   # a paper worker is never itself a feed
        else:
            if acct["terminal_path"]:
                exe, portable = Path(acct["terminal_path"]), False
                w.terminal_dir = exe.parent
            else:
                if not self.installed_terminal:
                    raise RuntimeError("MetaTrader 5 is not installed on this server (set MT5_PATH in .env)")
                w.terminal_dir = self.terminal_dir(acct["id"])
                exe, portable = terminals.ensure_copy(self.installed_terminal, w.terminal_dir), True
            env.update({"BROKER": "mt5", "MT5_LOGIN": str(acct["mt5_login"]), "MT5_SERVER": acct["mt5_server"],
                        "MT5_PASSWORD": self.box.decrypt(acct["mt5_password_enc"]), "MT5_PATH": str(exe),
                        "MT5_PORTABLE": "true" if portable else "false"})
        return env

    # ---------- health ----------
    def _monitor(self) -> None:
        while not self._stop.wait(5):
            for w in list(self.workers.values()):
                try:
                    self._check(w)
                except Exception as e:  # never let the monitor die
                    log.exception("monitor: %s", e)

    def _check(self, w: Worker) -> None:
        if w.status in ("stopped", "failed") or not w.proc:
            return
        if w.proc.poll() is not None:
            for p in list(w.cpu_procs.values()):
                try:
                    if p.is_running():
                        p.kill()
                except psutil.Error:
                    pass
            w.cpu_procs.clear()
            w.status, w.error = "crashed", f"Worker exited (code {w.proc.returncode}). " + self.log_tail(w, 3)
            now = time.time()
            w.restarts = [t for t in w.restarts if now - t < RESTART_WINDOW]
            if len(w.restarts) >= MAX_RESTARTS:
                w.status = "failed"
                w.error = f"Stopped after {MAX_RESTARTS} crashes in {RESTART_WINDOW // 60} min. " + (w.error or "")
                return
            w.restarts.append(now)
            log.warning("worker for user %s crashed; restarting", w.user_id)
            u, acct = self.db.user(w.user_id), self.db.active_account(w.user_id)
            if u and acct and u["status"] == "active":
                threading.Thread(target=self._spawn, args=(w, acct, u), daemon=True).start()
            return
        for p in _tree(w.ps):                       # track the child interpreter for stop / RAM
            w.cpu_procs.setdefault(p.pid, p)
        try:
            r = self._http.get(f"{w.url}/api/internal/health", headers={"X-API-Key": w.key}, timeout=5)
            h = r.json() if r.status_code == 200 else {}
        except Exception:
            h = {}
        if not h:
            if time.time() - w.started_at > START_TIMEOUT:
                w.status, w.error = "error", "Worker is not responding"
            return
        w.health = h
        if h.get("connect_error"):
            w.status, w.error = "error", friendly_error(h["connect_error"]) + " Fix it on the Accounts page, then restart."
        elif not h.get("connected"):
            w.status, w.error = "error", h.get("error") or "Broker not connected"
        elif h.get("terminal") and not h["terminal"].get("trade_allowed"):
            w.status, w.error = "running", "Algo Trading is disabled in this account's MT5 terminal: orders are refused"
        else:
            w.status, w.error = "running", None

    def log_tail(self, w: Worker, n: int = 20) -> str:
        try:
            lines = w.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-n:])
        except (OSError, AttributeError):
            return ""

    # ---------- admin-set limits ----------
    def limits(self) -> dict:
        """{"default": n | None, "members": {uid(str): n}}; default None = MAX_OPEN_POSITIONS from .env."""
        try:
            d = json.loads(self._limits_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        return {"default": d.get("default"), "members": {str(k): int(v) for k, v in (d.get("members") or {}).items()}}

    def env_max_positions(self) -> int:
        try:
            return max(1, int(self.env.get("MAX_OPEN_POSITIONS", "5")))
        except ValueError:
            return 5

    def max_positions_for(self, uid: int) -> int:
        lim = self.limits()
        return int(lim["members"].get(str(int(uid))) or lim["default"] or self.env_max_positions())

    def save_limits(self, default: int | None = ..., member: tuple[int, int | None] | None = None) -> dict:
        with self._lock:
            lim = self.limits()
            if default is not ...:
                lim["default"] = default
            if member is not None:
                uid, n = member
                if n is None:
                    lim["members"].pop(str(int(uid)), None)
                else:
                    lim["members"][str(int(uid))] = int(n)
            self._limits_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._limits_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(lim, indent=2), encoding="utf-8")
            tmp.replace(self._limits_file)
            return lim

    def push_limits(self, uids=None) -> dict:
        """Apply the current limits to running services now (no restart). Returns {uid: error} for failures."""
        errors = {}
        for uid in list(uids if uids is not None else self.workers):
            w = self.workers.get(uid)
            if not w or w.status != "running":
                continue                      # picks the value up from its environment when it starts
            try:
                r = self.call(uid, "PUT", "/api/limits", json={"max_open_positions": self.max_positions_for(uid)},
                              timeout=10)
                if r.status_code != 200:
                    errors[uid] = f"HTTP {r.status_code}"
            except Exception as e:  # noqa: BLE001
                errors[uid] = str(e)
        return errors

    # ---------- requests to workers ----------
    def get(self, uid: int) -> Worker | None:
        return self.workers.get(uid)

    def feed_worker(self) -> Worker | None:
        """The market-data source for paper accounts: an active admin's running live (MT5) worker."""
        for w in self.workers.values():
            if w.kind == "mt5" and w.status == "running" and w.feed_key:
                u = self.db.user(w.user_id)
                if u and u["role"] == "admin":
                    return w
        return None

    def call(self, uid: int, method: str, path: str, **kw) -> httpx.Response:
        w = self.workers.get(uid)
        if not w or not w.proc or w.proc.poll() is not None or not w.port:
            raise RuntimeError("Trading service for this member is not running")
        return self._http.request(method, f"{w.url}{path}", headers={"X-API-Key": w.key}, **kw)

    # ---------- resources ----------
    def resources(self) -> dict:
        vm = psutil.virtual_memory()
        mb = 1024 * 1024
        rows, total_workers_mb = [], 0.0
        term_by_dir: dict[Path, list[psutil.Process]] = {}
        for p in psutil.process_iter(["name", "exe", "memory_info"]):
            try:
                if (p.info["name"] or "").lower() == "terminal64.exe" and p.info["exe"]:
                    term_by_dir.setdefault(Path(p.info["exe"]).resolve().parent, []).append(p)
            except (psutil.Error, OSError):
                continue
        for w in self.workers.values():
            py_mb = cpu = 0.0
            if w.ps and w.proc and w.proc.poll() is None:
                for p in _tree(w.ps):
                    try:
                        cached = w.cpu_procs.setdefault(p.pid, p)   # same object -> meaningful cpu_percent deltas
                        py_mb += cached.memory_info().rss / mb
                        cpu += cached.cpu_percent(None)
                    except psutil.Error:
                        w.cpu_procs.pop(p.pid, None)
            t_mb = 0.0
            if w.terminal_dir:
                for tp in term_by_dir.get(w.terminal_dir.resolve(), []):
                    try:
                        t_mb += tp.memory_info().rss / mb
                    except psutil.Error:
                        pass
            total_workers_mb += py_mb + t_mb
            rows.append({**w.public(), "python_mb": round(py_mb), "terminal_mb": round(t_mb),
                         "total_mb": round(py_mb + t_mb), "cpu_pct": round(cpu, 1)})
        me = psutil.Process()
        disk = psutil.disk_usage(str(self.data_dir))
        return {"system": {"total_mb": round(vm.total / mb), "used_mb": round(vm.used / mb),
                           "available_mb": round(vm.available / mb), "percent": vm.percent,
                           "cpu_pct": psutil.cpu_percent(None), "disk_free_gb": round(disk.free / 1024 ** 3, 1)},
                "gateway_mb": round(me.memory_info().rss / mb), "workers_mb": round(total_workers_mb),
                "workers": rows}

    # ---------- orphan cleanup ----------
    def _save_pids(self) -> None:
        data = {}
        for uid, w in self.workers.items():
            if w.proc and w.proc.poll() is None:
                try:
                    data[str(uid)] = {"pid": w.proc.pid, "created": psutil.Process(w.proc.pid).create_time()}
                except psutil.Error:
                    pass
        try:
            self._pids_file.write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass

    def _kill_orphans(self) -> None:
        try:
            data = json.loads(self._pids_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for v in data.values():
            try:
                p = psutil.Process(v["pid"])
                if abs(p.create_time() - v["created"]) < 1 and "app.main:app" in " ".join(p.cmdline()):
                    _kill_tree(p)
                    log.warning("killed orphan worker pid %s", v["pid"])
            except (psutil.Error, KeyError, TypeError):
                continue
