"""Passwords, tokens, input validation, rate limiting and encryption of stored broker passwords."""
import hashlib
import hmac
import re
import secrets
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

# ---------- passwords (scrypt, stdlib) ----------
_N, _R, _P = 2 ** 14, 8, 1


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=64 * 1024 * 1024, dklen=len(dk) // 2)
        return hmac.compare_digest(got.hex(), dk)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def burn_password_check(pw: str) -> None:
    """Same cost as a real check, so login timing does not reveal whether an email exists."""
    verify_password(pw, _DUMMY_HASH)


# ---------- tokens ----------
def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------- validation ----------
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                      r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
PHONE_RE = re.compile(r"^\+?[0-9 ()\-]{7,20}$")
NAME_RE = re.compile(r"^[^\x00-\x1f\x7f<>\"`{}\\]{2,80}$")
LABEL_RE = re.compile(r"^[^\x00-\x1f\x7f<>\"`{}\\]{1,40}$")
SERVER_RE = re.compile(r"^[A-Za-z0-9._\- ]{2,64}$")
CHAT_ID_RE = re.compile(r"^-?\d{3,20}$")


class ValidationError(ValueError):
    pass


def clean_email(v: str) -> str:
    v = (v or "").strip().lower()
    if len(v) > 254 or not EMAIL_RE.match(v):
        raise ValidationError("Enter a valid email address")
    return v


def clean_name(v: str) -> str:
    v = re.sub(r"\s+", " ", (v or "").strip())
    if not NAME_RE.match(v):
        raise ValidationError("Name must be 2-80 characters, without < > \" ` { } or \\")
    return v


def clean_phone(v: str) -> str:
    v = (v or "").strip()
    if not PHONE_RE.match(v) or sum(c.isdigit() for c in v) < 7:
        raise ValidationError("Enter a valid contact number (7-15 digits, optional +, spaces, - and brackets)")
    return v


def clean_chat_id(v: str | None) -> str:
    v = (v or "").strip()
    if v and not CHAT_ID_RE.match(v):
        raise ValidationError("Telegram chat ID must be a number (e.g. 123456789, or -100... for a group)")
    return v


def clean_label(v: str) -> str:
    v = (v or "").strip()
    if not LABEL_RE.match(v):
        raise ValidationError("Account name must be 1-40 characters, without < > \" ` { } or \\")
    return v


def clean_server(v: str) -> str:
    v = (v or "").strip()
    if not SERVER_RE.match(v):
        raise ValidationError("Server must be the MT5 server name, e.g. VantageMarkets-Demo")
    return v


def clean_mt5_login(v) -> int:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        raise ValidationError("MT5 login must be a number") from None
    if not 1 <= n <= 10 ** 12:
        raise ValidationError("MT5 login must be a number")
    return n


def check_password_strength(pw: str, email: str = "") -> None:
    if not isinstance(pw, str) or len(pw) < 8:
        raise ValidationError("Password must be at least 8 characters")
    if len(pw) > 128:
        raise ValidationError("Password must be at most 128 characters")
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        raise ValidationError("Password must contain at least one letter and one number")
    if email and pw.lower() == email.lower():
        raise ValidationError("Password must not be your email address")


# ---------- rate limiting (in memory) ----------
class RateLimiter:
    """At most `limit` hits per `window` seconds per key."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        hits = [t for t in self._hits.get(key, []) if now - t < self.window]
        self._hits[key] = hits
        return hits

    def blocked(self, key: str) -> float:
        """Seconds until the key may try again (0 = allowed)."""
        now = time.time()
        with self._lock:
            hits = self._recent(key, now)
            if len(hits) < self.limit:
                return 0
            return max(1.0, self.window - (now - hits[0]))

    def hit(self, key: str) -> None:
        with self._lock:
            self._recent(key, time.time()).append(time.time())
            if len(self._hits) > 50_000:  # bound memory
                self._hits.clear()

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


# ---------- encryption of stored MT5 passwords ----------
class SecretBox:
    def __init__(self, key_file: Path):
        if key_file.exists():
            key = key_file.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            key_file.parent.mkdir(parents=True, exist_ok=True)
            key_file.write_bytes(key)
        self._f = Fernet(key)

    def encrypt(self, text: str) -> str:
        return self._f.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._f.decrypt(token.encode()).decode()
        except InvalidToken:
            raise RuntimeError("Stored password can't be decrypted (data/secret.key changed?)") from None
