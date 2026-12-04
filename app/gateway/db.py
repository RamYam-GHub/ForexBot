"""SQLite store for members, sessions, trading accounts and the audit log.

Every query uses ? placeholders: user input is never formatted into SQL text.
"""
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE,
  phone TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'admin')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'active', 'inactive')),
  photo TEXT,
  telegram_chat_id TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  approved_at TEXT,
  approved_by INTEGER,
  last_login TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  ip TEXT,
  user_agent TEXT
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('paper', 'mt5')),
  mt5_login INTEGER,
  mt5_server TEXT,
  mt5_password_enc TEXT,
  terminal_path TEXT,          -- set = use this installed terminal instead of a per-account copy
  is_active INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE (user_id, kind, mt5_login, mt5_server)
);
CREATE INDEX IF NOT EXISTS accounts_user ON accounts(user_id);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  time TEXT NOT NULL,
  actor_id INTEGER,
  action TEXT NOT NULL,
  target_user_id INTEGER,
  detail TEXT NOT NULL DEFAULT '',
  ip TEXT
);
CREATE INDEX IF NOT EXISTS audit_time ON audit(time);
"""

USER_PUBLIC = "id, name, email, phone, role, status, photo, telegram_chat_id, created_at, approved_at, last_login"
ACCOUNT_PUBLIC = "id, user_id, label, kind, mt5_login, mt5_server, terminal_path, is_active, created_at"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._con.execute("PRAGMA journal_mode=WAL")
            self._con.execute("PRAGMA foreign_keys=ON")
            self._con.executescript(SCHEMA)

    # ---------- low level ----------
    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._con.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def run(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cur = self._con.execute(sql, args)
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def tx(self, statements: list[tuple[str, tuple]]) -> None:
        with self._lock:
            self._con.execute("BEGIN IMMEDIATE")
            try:
                for sql, args in statements:
                    self._con.execute(sql, args)
                self._con.execute("COMMIT")
            except Exception:
                self._con.execute("ROLLBACK")
                raise

    # ---------- users ----------
    def user_count(self) -> int:
        return self.one("SELECT COUNT(*) AS n FROM users")["n"]

    def create_user(self, name, email, phone, password_hash, role="member", status="pending") -> int:
        return self.run("INSERT INTO users (name, email, phone, password_hash, role, status, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (name, email, phone, password_hash, role, status, now_iso()))

    def user_by_email(self, email: str) -> dict | None:
        return self.one("SELECT * FROM users WHERE email = ?", (email,))

    def user(self, uid: int, private: bool = False) -> dict | None:
        cols = "*" if private else USER_PUBLIC
        return self.one(f"SELECT {cols} FROM users WHERE id = ?", (uid,))

    def users(self, status: str | None = None) -> list[dict]:
        if status:
            return self.q(f"SELECT {USER_PUBLIC} FROM users WHERE status = ? ORDER BY created_at DESC", (status,))
        return self.q(f"SELECT {USER_PUBLIC} FROM users ORDER BY created_at DESC")

    _EDITABLE = {"name", "email", "phone", "telegram_chat_id", "role", "status", "photo", "password_hash",
                 "approved_at", "approved_by", "last_login"}

    def update_user(self, uid: int, **fields) -> None:
        bad = set(fields) - self._EDITABLE
        if bad:
            raise ValueError(f"not editable: {bad}")
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)   # column names come from the allow-list above
        self.run(f"UPDATE users SET {cols} WHERE id = ?", (*fields.values(), uid))

    def delete_user(self, uid: int) -> None:
        self.tx([("DELETE FROM sessions WHERE user_id = ?", (uid,)),
                 ("DELETE FROM accounts WHERE user_id = ?", (uid,)),
                 ("DELETE FROM users WHERE id = ?", (uid,))])

    def admin_count(self) -> int:
        return self.one("SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND status = 'active'")["n"]

    # ---------- sessions ----------
    def create_session(self, token_hash, uid, csrf, ip, ua, lifetime: timedelta) -> None:
        now = datetime.now(timezone.utc)
        self.run("INSERT INTO sessions (token_hash, user_id, csrf, created_at, last_seen, expires_at, ip, user_agent) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (token_hash, uid, csrf, now.isoformat(), now.isoformat(), (now + lifetime).isoformat(),
                  (ip or "")[:64], (ua or "")[:300]))

    def session(self, token_hash: str) -> dict | None:
        return self.one("SELECT * FROM sessions WHERE token_hash = ?", (token_hash,))

    def touch_session(self, token_hash: str) -> None:
        self.run("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now_iso(), token_hash))

    def delete_session(self, token_hash: str) -> None:
        self.run("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def delete_user_sessions(self, uid: int, keep: str | None = None) -> None:
        if keep:
            self.run("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (uid, keep))
        else:
            self.run("DELETE FROM sessions WHERE user_id = ?", (uid,))

    def purge_sessions(self) -> None:
        self.run("DELETE FROM sessions WHERE expires_at < ?", (now_iso(),))

    # ---------- accounts ----------
    def accounts(self, uid: int) -> list[dict]:
        return self.q(f"SELECT {ACCOUNT_PUBLIC} FROM accounts WHERE user_id = ? ORDER BY kind DESC, id", (uid,))

    def account(self, aid: int, uid: int | None = None, private: bool = False) -> dict | None:
        cols = "*" if private else ACCOUNT_PUBLIC
        if uid is None:
            return self.one(f"SELECT {cols} FROM accounts WHERE id = ?", (aid,))
        return self.one(f"SELECT {cols} FROM accounts WHERE id = ? AND user_id = ?", (aid, uid))

    def active_account(self, uid: int) -> dict | None:
        return self.one("SELECT * FROM accounts WHERE user_id = ? AND is_active = 1", (uid,))

    def add_account(self, uid, label, kind, login=None, server=None, password_enc=None, terminal_path=None,
                    active=False) -> int:
        aid = self.run("INSERT INTO accounts (user_id, label, kind, mt5_login, mt5_server, mt5_password_enc, "
                       "terminal_path, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                       (uid, label, kind, login, server, password_enc, terminal_path, now_iso()))
        if active:
            self.set_active_account(uid, aid)
        return aid

    _ACC_EDITABLE = {"label", "mt5_login", "mt5_server", "mt5_password_enc"}

    def update_account(self, aid: int, **fields) -> None:
        bad = set(fields) - self._ACC_EDITABLE
        if bad:
            raise ValueError(f"not editable: {bad}")
        if fields:
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.run(f"UPDATE accounts SET {cols} WHERE id = ?", (*fields.values(), aid))

    def set_active_account(self, uid: int, aid: int) -> None:
        # one active account per member, switched atomically
        self.tx([("UPDATE accounts SET is_active = 0 WHERE user_id = ?", (uid,)),
                 ("UPDATE accounts SET is_active = 1 WHERE id = ? AND user_id = ?", (aid, uid))])

    def delete_account(self, aid: int) -> None:
        self.run("DELETE FROM accounts WHERE id = ?", (aid,))

    # ---------- audit ----------
    def audit(self, actor_id, action, target_user_id=None, detail="", ip=None) -> None:
        self.run("INSERT INTO audit (time, actor_id, action, target_user_id, detail, ip) VALUES (?, ?, ?, ?, ?, ?)",
                 (now_iso(), actor_id, action, target_user_id, str(detail)[:1000], (ip or "")[:64]))

    def audit_log(self, limit: int = 200, user_id: int | None = None) -> list[dict]:
        sql = ("SELECT a.*, u.name AS actor_name, t.name AS target_name FROM audit a "
               "LEFT JOIN users u ON u.id = a.actor_id LEFT JOIN users t ON t.id = a.target_user_id ")
        if user_id:
            return self.q(sql + "WHERE a.actor_id = ? OR a.target_user_id = ? ORDER BY a.id DESC LIMIT ?",
                          (user_id, user_id, limit))
        return self.q(sql + "ORDER BY a.id DESC LIMIT ?", (limit,))
