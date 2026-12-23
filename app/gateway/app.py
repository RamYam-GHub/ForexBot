"""Multi-member gateway: logins, members, admin, and a proxy to each member's own trading worker.

Run:  uvicorn app.gateway.app:app --host 0.0.0.0 --port 8010 --proxy-headers
"""
import io
import json
import logging
import os
import secrets
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx
from dotenv import dotenv_values
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.gateway import security as sec
from app.gateway import terminals
from app.gateway.db import Database, now_iso
from app.gateway.security import RateLimiter, SecretBox, ValidationError
from app.gateway.workers import WorkerManager
from app.models import BotSettings
from app.notifier import TelegramNotifier, esc
from app.storage import BotStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("gateway")
logging.getLogger("httpx").setLevel(logging.WARNING)

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "static"
ENV = {**{k: v for k, v in dotenv_values(ROOT / ".env").items() if v is not None}, **os.environ}
DATA = Path(ENV.get("DATA_DIR", "data"))
DATA = (DATA if DATA.is_absolute() else ROOT / DATA).resolve()
PHOTOS = DATA / "photos"
PORT = int(ENV.get("PORT", "8010"))
SESSION_COOKIE = "fb_session"
SESSION_LIFETIME = timedelta(days=7)
SESSION_IDLE = timedelta(hours=12)
MAX_BODY = 6 * 1024 * 1024
MAX_PHOTO = 3 * 1024 * 1024

db = Database(DATA / "app.db")
box = SecretBox(DATA / "secret.key")
workers = WorkerManager(db, box, DATA, ENV, PORT)
admin_alerts = TelegramNotifier(ENV.get("TELEGRAM_BOT_TOKEN", ""), ENV.get("TELEGRAM_CHAT_ID", ""))
login_ip_limit = RateLimiter(20, 900)       # failed logins per IP / 15 min
login_email_limit = RateLimiter(5, 900)     # failed logins per email / 15 min
register_limit = RateLimiter(5, 3600)       # registrations per IP / hour
pool = ThreadPoolExecutor(max_workers=8)
aclient = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=3), limits=httpx.Limits(keepalive_expiry=2))


@asynccontextmanager
async def lifespan(_: FastAPI):
    PHOTOS.mkdir(parents=True, exist_ok=True)
    db.purge_sessions()
    workers.start_all()
    yield
    workers.shutdown()
    await aclient.aclose()


app = FastAPI(title="Forex Bot", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# =====================================================================================  security middleware
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'none'")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
NO_CSRF = {"/auth/login", "/auth/register"}


def _host_of(request: Request) -> str:
    return (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/internal/"):
        return await call_next(request)          # gateway <-> worker traffic (checked in the route)
    if request.method in UNSAFE:
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > MAX_BODY:
            return JSONResponse({"detail": "Request too large"}, status_code=413)
        origin = request.headers.get("origin")
        if origin and origin != "null" and urlparse(origin).netloc.lower() != _host_of(request):
            return JSONResponse({"detail": "Cross-site request blocked"}, status_code=403)
        if origin == "null":
            return JSONResponse({"detail": "Cross-site request blocked"}, status_code=403)
    response = await call_next(request)
    h = response.headers
    h["Content-Security-Policy"] = CSP
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "same-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    h["Cross-Origin-Opener-Policy"] = "same-origin"
    if request.url.scheme == "https":
        h["Strict-Transport-Security"] = "max-age=31536000"
    if path.startswith(("/auth/", "/me", "/admin/", "/api/", "/media/")) and "cache-control" not in h:
        h["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ValidationError)
async def validation_error(_: Request, exc: ValidationError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# =====================================================================================  sessions / auth
def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


class Ctx:
    def __init__(self, user: dict, session: dict | None, token_hash: str | None):
        self.user, self.session, self.token_hash = user, session, token_hash

    @property
    def uid(self) -> int:
        return self.user["id"]

    @property
    def is_admin(self) -> bool:
        return self.user["role"] == "admin"


def _session_user(request: Request) -> Ctx | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) > 200:
        return None
    th = sec.token_hash(token)
    s = db.session(th)
    if not s:
        return None
    now = datetime.now(timezone.utc)
    if datetime.fromisoformat(s["expires_at"]) < now or now - datetime.fromisoformat(s["last_seen"]) > SESSION_IDLE:
        db.delete_session(th)
        return None
    u = db.user(s["user_id"])
    if not u or u["status"] == "inactive":
        db.delete_session(th)
        return None
    if now - datetime.fromisoformat(s["last_seen"]) > timedelta(minutes=1):
        db.touch_session(th)
    return Ctx(u, s, th)


def current(request: Request) -> Ctx:
    ctx = _session_user(request)
    if not ctx:
        raise HTTPException(401, "Please log in")
    if request.method in UNSAFE and request.url.path not in NO_CSRF:
        sent = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(sent.encode(), ctx.session["csrf"].encode()):
            raise HTTPException(403, "Security check failed: reload the page and try again")
    return ctx


PENDING_MSG = ("Your account is awaiting admin approval. You can look around, "
               "but actions are disabled until an administrator approves it.")


def active(ctx: Ctx = Depends(current)) -> Ctx:
    if ctx.user["status"] != "active":
        raise HTTPException(403, PENDING_MSG)
    return ctx


def admin(ctx: Ctx = Depends(active)) -> Ctx:
    if not ctx.is_admin:
        raise HTTPException(403, "Administrators only")
    return ctx


def _photo_url(u: dict) -> str | None:
    return f"/media/photo/{u['id']}?v={u['photo'][:8]}" if u.get("photo") else None


def _me(u: dict, csrf: str | None = None) -> dict:
    out = {k: u[k] for k in ("id", "name", "email", "phone", "role", "status", "telegram_chat_id", "created_at",
                             "approved_at", "last_login")}
    out["photo_url"] = _photo_url(u)
    if csrf:
        out["csrf"] = csrf
    return out


def _set_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=int(SESSION_LIFETIME.total_seconds()), httponly=True,
                        samesite="lax", secure=request.url.scheme == "https", path="/")


class RegisterReq(BaseModel):
    name: str = Field(max_length=200)
    email: str = Field(max_length=300)
    phone: str = Field(max_length=40)
    password: str = Field(max_length=200)


class LoginReq(BaseModel):
    email: str = Field(max_length=300)
    password: str = Field(max_length=200)


@app.post("/auth/register")
def register(req: RegisterReq, request: Request):
    ip = _ip(request)
    wait = register_limit.blocked(ip)
    if wait:
        raise HTTPException(429, f"Too many registrations from this address. Try again in {int(wait // 60) + 1} min.")
    name, email, phone = sec.clean_name(req.name), sec.clean_email(req.email), sec.clean_phone(req.phone)
    sec.check_password_strength(req.password, email)
    register_limit.hit(ip)
    if db.user_by_email(email):
        raise HTTPException(409, "An account with this email already exists. Log in instead.")
    uid = db.create_user(name, email, phone, sec.hash_password(req.password))
    db.audit(uid, "register", uid, email, ip)
    admin_alerts.send(f"🆕 <b>New member registration</b>\n{esc(name)} · {esc(email)} · {esc(phone)}\n"
                      f"Approve it in the Admin dashboard.")
    return {"ok": True, "message": "Registration received. An administrator must approve your account before you "
                                   "can trade. You can log in now to see your status."}


@app.post("/auth/login")
def login(req: LoginReq, request: Request, response: Response):
    ip = _ip(request)
    email = (req.email or "").strip().lower()[:254]
    wait = max(login_ip_limit.blocked(ip), login_email_limit.blocked(email))
    if wait:
        raise HTTPException(429, f"Too many failed attempts. Try again in {int(wait // 60) + 1} min.")
    u = db.user_by_email(email)
    if not u:
        sec.burn_password_check(req.password)
    if not u or not sec.verify_password(req.password, u["password_hash"]):
        login_ip_limit.hit(ip)
        login_email_limit.hit(email)
        db.audit(u["id"] if u else None, "login_failed", u["id"] if u else None, email, ip)
        raise HTTPException(401, "Wrong email or password")
    if u["status"] == "inactive":
        db.audit(u["id"], "login_blocked_inactive", u["id"], "", ip)
        raise HTTPException(403, "Your account is inactive. Contact the administrator.")
    login_email_limit.reset(email)
    old = request.cookies.get(SESSION_COOKIE)
    if old:
        db.delete_session(sec.token_hash(old))           # no session fixation: always a fresh token
    token, csrf = sec.new_token(), sec.new_token()
    db.create_session(sec.token_hash(token), u["id"], csrf, ip, request.headers.get("user-agent"), SESSION_LIFETIME)
    db.update_user(u["id"], last_login=now_iso())
    db.audit(u["id"], "login", u["id"], "", ip)
    _set_cookie(request, response, token)
    return {"ok": True, "user": _me(db.user(u["id"]), csrf)}


@app.post("/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.delete_session(sec.token_hash(token))
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/auth/me")
def me(ctx: Ctx = Depends(current)):
    return _me(ctx.user, ctx.session["csrf"])


# =====================================================================================  profile
class ProfileReq(BaseModel):
    name: str = Field(max_length=200)
    phone: str = Field(max_length=40)
    telegram_chat_id: str = Field("", max_length=40)


class EmailReq(BaseModel):
    email: str = Field(max_length=300)
    password: str = Field(max_length=200)


class PasswordReq(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@app.put("/me/profile")
def update_profile(req: ProfileReq, request: Request, ctx: Ctx = Depends(active)):
    chat = sec.clean_chat_id(req.telegram_chat_id)
    db.update_user(ctx.uid, name=sec.clean_name(req.name), phone=sec.clean_phone(req.phone), telegram_chat_id=chat)
    db.audit(ctx.uid, "profile_update", ctx.uid, "", _ip(request))
    if chat != ctx.user["telegram_chat_id"]:
        workers.restart(ctx.uid)                       # the worker picks up the new Telegram chat
    return _me(db.user(ctx.uid))


@app.put("/me/email")
def update_email(req: EmailReq, request: Request, ctx: Ctx = Depends(active)):
    email = sec.clean_email(req.email)
    full = db.user(ctx.uid, private=True)
    if not sec.verify_password(req.password, full["password_hash"]):
        raise HTTPException(400, "Current password is wrong")
    other = db.user_by_email(email)
    if other and other["id"] != ctx.uid:
        raise HTTPException(409, "That email is already used by another account")
    db.update_user(ctx.uid, email=email)
    db.audit(ctx.uid, "email_change", ctx.uid, f"{ctx.user['email']} -> {email}", _ip(request))
    return _me(db.user(ctx.uid))


@app.post("/me/password")
def change_password(req: PasswordReq, request: Request, ctx: Ctx = Depends(active)):
    full = db.user(ctx.uid, private=True)
    if not sec.verify_password(req.current_password, full["password_hash"]):
        raise HTTPException(400, "Current password is wrong")
    sec.check_password_strength(req.new_password, full["email"])
    if req.new_password == req.current_password:
        raise HTTPException(400, "The new password must be different from the current one")
    db.update_user(ctx.uid, password_hash=sec.hash_password(req.new_password))
    db.delete_user_sessions(ctx.uid, keep=ctx.token_hash)   # sign out every other device
    db.audit(ctx.uid, "password_change", ctx.uid, "", _ip(request))
    return {"ok": True, "message": "Password changed. Other devices were signed out."}


# ---------- photos ----------
def _save_photo(uid: int, raw: bytes) -> str:
    from PIL import Image, UnidentifiedImageError
    if len(raw) > MAX_PHOTO:
        raise HTTPException(413, "Photo must be at most 3 MB")
    Image.MAX_IMAGE_PIXELS = 40_000_000
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in ("JPEG", "PNG", "WEBP", "GIF"):
                raise HTTPException(400, "Upload a JPG, PNG, WEBP or GIF image")
            probe.verify()
        img = Image.open(io.BytesIO(raw))
        img.seek(0)
        img = img.convert("RGB")                     # re-encoded: no metadata, scripts or trailing data survive
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(400, "That file is not a valid image") from None
    side = min(img.size)
    img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                    (img.width + side) // 2, (img.height + side) // 2)).resize((320, 320))
    name = secrets.token_hex(16) + ".jpg"
    PHOTOS.mkdir(parents=True, exist_ok=True)
    img.save(PHOTOS / name, "JPEG", quality=88)
    old = db.user(uid)["photo"]
    db.update_user(uid, photo=name)
    _remove_photo_file(old)
    return name


def _remove_photo_file(name: str | None) -> None:
    if name and all(c in "0123456789abcdef." for c in name) and name.endswith(".jpg"):
        (PHOTOS / name).unlink(missing_ok=True)


@app.post("/me/photo")
async def upload_photo(request: Request, file: UploadFile = File(...), ctx: Ctx = Depends(active)):
    raw = await file.read(MAX_PHOTO + 1)
    _save_photo(ctx.uid, raw)
    db.audit(ctx.uid, "photo_upload", ctx.uid, "", _ip(request))
    return _me(db.user(ctx.uid))


@app.delete("/me/photo")
def delete_photo(request: Request, ctx: Ctx = Depends(active)):
    _remove_photo_file(ctx.user["photo"])
    db.update_user(ctx.uid, photo=None)
    db.audit(ctx.uid, "photo_delete", ctx.uid, "", _ip(request))
    return _me(db.user(ctx.uid))


@app.get("/media/photo/{uid}")
def photo(uid: int, ctx: Ctx = Depends(current)):
    if uid != ctx.uid and not (ctx.is_admin and ctx.user["status"] == "active"):
        raise HTTPException(404, "Not found")
    u = db.user(uid)
    if not u or not u["photo"] or not (PHOTOS / u["photo"]).is_file():
        raise HTTPException(404, "No photo")
    return FileResponse(PHOTOS / u["photo"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


# =====================================================================================  trading accounts
class AccountReq(BaseModel):
    label: str = Field(max_length=100)
    mt5_login: str | int | None = None
    mt5_server: str | None = Field(None, max_length=100)
    mt5_password: str | None = Field(None, max_length=200)


class ActivateReq(BaseModel):
    confirm: bool = False


def _account_view(a: dict, uid: int) -> dict:
    w = workers.get(uid)
    out = {k: a[k] for k in ("id", "label", "kind", "mt5_login", "mt5_server", "is_active", "created_at")}
    out["is_active"] = bool(out["is_active"])
    out["uses_installed_terminal"] = bool(a.get("terminal_path"))
    out["service"] = w.public() if (w and w.account_id == a["id"]) else None
    return out


@app.get("/me/accounts")
def my_accounts(ctx: Ctx = Depends(current)):
    return [_account_view(a, ctx.uid) for a in db.accounts(ctx.uid)]


def _check_unique_mt5(login: int, server: str, except_id: int | None = None) -> None:
    hit = db.one("SELECT id FROM accounts WHERE kind = 'mt5' AND mt5_login = ? AND lower(mt5_server) = lower(?)",
                 (login, server))
    if hit and hit["id"] != except_id:
        raise HTTPException(409, "This MT5 account is already registered in the app")


@app.post("/me/accounts")
def add_account(req: AccountReq, request: Request, ctx: Ctx = Depends(active)):
    label = sec.clean_label(req.label)
    login, server = sec.clean_mt5_login(req.mt5_login), sec.clean_server(req.mt5_server or "")
    if not req.mt5_password or len(req.mt5_password) < 4:
        raise HTTPException(400, "Enter the MT5 account password")
    _check_unique_mt5(login, server)
    if len(db.accounts(ctx.uid)) >= 10:
        raise HTTPException(400, "At most 10 accounts per member")
    aid = db.add_account(ctx.uid, label, "mt5", login, server, box.encrypt(req.mt5_password))
    db.audit(ctx.uid, "account_add", ctx.uid, f"{label} {login}@{server}", _ip(request))
    return _account_view(db.account(aid), ctx.uid)


@app.put("/me/accounts/{aid}")
def edit_account(aid: int, req: AccountReq, request: Request, ctx: Ctx = Depends(active)):
    a = db.account(aid, ctx.uid, private=True)
    if not a:
        raise HTTPException(404, "Account not found")
    fields = {"label": sec.clean_label(req.label)}
    creds_changed = False
    if a["kind"] == "mt5":
        login, server = sec.clean_mt5_login(req.mt5_login), sec.clean_server(req.mt5_server or "")
        _check_unique_mt5(login, server, aid)
        if (login, server) != (a["mt5_login"], a["mt5_server"]):
            fields.update(mt5_login=login, mt5_server=server)
            creds_changed = True
        if req.mt5_password:
            fields["mt5_password_enc"] = box.encrypt(req.mt5_password)
            creds_changed = True
        if a["terminal_path"] and creds_changed and a["is_active"]:
            pass  # admin's installed terminal: the worker reconnects with the new login below
    db.update_account(aid, **fields)
    db.audit(ctx.uid, "account_edit", ctx.uid, f"{aid} {'credentials ' if creds_changed else ''}updated", _ip(request))
    if creds_changed and a["is_active"]:
        workers.restart(ctx.uid)
    return _account_view(db.account(aid), ctx.uid)


@app.delete("/me/accounts/{aid}")
def delete_account(aid: int, request: Request, ctx: Ctx = Depends(active)):
    a = db.account(aid, ctx.uid)
    if not a:
        raise HTTPException(404, "Account not found")
    if a["is_active"]:
        raise HTTPException(400, "This is your active account. Activate another account first.")
    if a["kind"] == "paper":
        raise HTTPException(400, "The paper account can't be deleted")
    db.delete_account(aid)
    if not a["terminal_path"]:
        terminals.remove_copy(workers.terminal_dir(aid))
    (workers.member_dir(ctx.uid) / f"paper_{aid}.json").unlink(missing_ok=True)
    db.audit(ctx.uid, "account_delete", ctx.uid, f"{a['label']} {a['mt5_login']}", _ip(request))
    return {"ok": True}


def _stop_all_bots_file(uid: int) -> int:
    path = workers.member_dir(uid) / "bots.json"
    if not path.exists():
        return 0
    store = BotStore(path)
    n = 0
    for b in store.list():
        if b.enabled:
            store.set_enabled(b.id, False)
            n += 1
    return n


def switch_account(uid: int, aid: int) -> dict:
    workers.stop(uid, "switching account")
    stopped = _stop_all_bots_file(uid)           # never carry running bots over to another (real-money) account
    db.set_active_account(uid, aid)
    with workers._lock:
        workers.workers.pop(uid, None)
    workers.ensure(uid)
    return {"bots_stopped": stopped}


@app.post("/me/accounts/{aid}/activate")
def activate_account(aid: int, req: ActivateReq, request: Request, ctx: Ctx = Depends(active)):
    a = db.account(aid, ctx.uid)
    if not a:
        raise HTTPException(404, "Account not found")
    if a["is_active"]:
        return {"ok": True, "message": "Already active"}
    if not req.confirm:
        raise HTTPException(400, "Confirm the switch")
    r = switch_account(ctx.uid, aid)
    db.audit(ctx.uid, "account_activate", ctx.uid, f"{a['label']} ({a['kind']})", _ip(request))
    return {"ok": True, **r, "message": f"\"{a['label']}\" is now your active account. "
                                        f"{r['bots_stopped']} running bot(s) were stopped: start them again when ready."}


@app.get("/me/service")
def my_service(ctx: Ctx = Depends(current)):
    w = workers.get(ctx.uid)
    acct = db.active_account(ctx.uid)
    return {"service": w.public() if w else None,
            "account": _account_view(acct, ctx.uid) if acct else None,
            "feed_ok": workers.feed_worker() is not None}


@app.post("/me/service/restart")
def restart_service(request: Request, ctx: Ctx = Depends(active)):
    w = workers.restart(ctx.uid)
    db.audit(ctx.uid, "service_restart", ctx.uid, "", _ip(request))
    return {"ok": True, "service": w.public() if w else None}


# =====================================================================================  proxy to the member's worker
_HOP = {"content-length", "transfer-encoding", "connection", "content-encoding"}


ADMIN_ONLY_API = ("advisor", "recommendations", "ideas", "settings", "limits", "manual")   # Advisor, Settings, ideas, limits, chart orders


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy(path: str, request: Request, ctx: Ctx = Depends(active)):
    if path.startswith("internal") or ".." in path or "\\" in path:
        raise HTTPException(404, "Not found")
    if not ctx.is_admin and path.split("/", 1)[0] in ADMIN_ONLY_API:
        raise HTTPException(403, "This feature is available to administrators only")
    w = workers.get(ctx.uid)
    if not w or not w.proc or w.proc.poll() is not None or not w.port:
        msg = {"starting": "Your trading service is starting. Try again in a few seconds."}.get(
            w.status if w else "", "Your trading service is not running. Open Accounts to check its status.")
        raise HTTPException(503, msg)
    headers = {"X-API-Key": w.key}
    if request.headers.get("content-type"):
        headers["Content-Type"] = request.headers["content-type"]
    req = aclient.build_request(request.method, f"{w.url}/api/{path}", params=request.query_params,
                                content=await request.body(), headers=headers)
    try:
        r = await aclient.send(req, stream=True)
    except httpx.HTTPError:
        raise HTTPException(503, "Your trading service is not responding. It may be restarting.") from None
    out_headers = {k: v for k, v in r.headers.items() if k.lower() not in _HOP}
    return StreamingResponse(r.aiter_raw(), status_code=r.status_code, headers=out_headers,
                             background=BackgroundTask(r.aclose))


# ---------- market-data feed for paper accounts (worker -> gateway -> admin's live worker) ----------
_FEED_PATHS = ("symbol/", "tick/", "bars", "bars_range", "forming")


@app.get("/internal/feed/{path:path}")
async def feed_proxy(path: str, request: Request):
    if _ip(request) not in ("127.0.0.1", "::1"):
        raise HTTPException(404, "Not found")
    if not secrets.compare_digest(request.headers.get("x-feed-key", "").encode(), workers.feed_key.encode()):
        raise HTTPException(401, "Invalid feed key")
    if not path.startswith(_FEED_PATHS) or ".." in path:
        raise HTTPException(404, "Not found")
    w = workers.feed_worker()
    if not w:
        raise HTTPException(503, "No live price feed: the admin's MT5 account is not running")
    url, hdr = f"{w.url}/api/internal/{path}", {"X-Feed-Key": w.feed_key}
    try:
        try:
            r = await aclient.get(url, params=request.query_params, headers=hdr, timeout=30)
        except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError):
            # stale keep-alive connection closed by the worker at the same moment: retry once
            r = await aclient.get(url, params=request.query_params, headers=hdr, timeout=30)
    except httpx.HTTPError:
        raise HTTPException(503, "Price feed not responding") from None
    return Response(r.content, status_code=r.status_code, media_type="application/json")


# =====================================================================================  admin
class AdminUserReq(BaseModel):
    name: str = Field(max_length=200)
    email: str = Field(max_length=300)
    phone: str = Field(max_length=40)
    telegram_chat_id: str = Field("", max_length=40)
    role: str = Field("member", pattern="^(member|admin)$")


class AdminPasswordReq(BaseModel):
    new_password: str = Field(max_length=200)


class DeleteReq(BaseModel):
    confirm_email: str = Field(max_length=300)


class CloneReq(BaseModel):
    source_user_id: int
    bot_ids: list[str] = Field(min_length=1, max_length=100)
    target_user_ids: list[int] = Field(min_length=1, max_length=200)


def _target(uid: int) -> dict:
    u = db.user(uid)
    if not u:
        raise HTTPException(404, "Member not found")
    return u


def _guard_self(ctx: Ctx, uid: int, what: str) -> None:
    if uid == ctx.uid:
        raise HTTPException(400, f"You can't {what} your own account")


def _bots_of(uid: int) -> list[dict]:
    w = workers.get(uid)
    if w and w.status == "running":
        try:
            r = workers.call(uid, "GET", "/api/bots", timeout=10)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    path = workers.member_dir(uid) / "bots.json"
    return [b.model_dump() for b in BotStore(path).list()] if path.exists() else []


def _report(uid: int, days: int) -> dict:
    """One member's numbers for the admin dashboard (live from their worker when it runs)."""
    u = db.user(uid)
    acct = db.active_account(uid)
    w = workers.get(uid)
    bots = _bots_of(uid)
    strategies: dict[str, dict] = {}
    for b in bots:
        s = strategies.setdefault(b["strategy"], {"bots": 0, "running": 0})
        s["bots"] += 1
        s["running"] += 1 if b.get("enabled") else 0
    rep = {"user_id": uid, "name": u["name"], "email": u["email"], "status": u["status"], "role": u["role"],
           "photo_url": _photo_url(u), "account": {"label": acct["label"], "kind": acct["kind"],
                                                   "login": acct["mt5_login"]} if acct else None,
           "service": w.public() if w else None, "bots": len(bots),
           "running_bots": sum(1 for b in bots if b.get("enabled")), "strategies": strategies,
           "online": False, "open_orders": None, "floating_pl": None, "closed_orders": None, "net_pl": None,
           "win_rate_pct": None, "profit_factor": None, "balance": None, "equity": None, "currency": "",
           "by_bot": []}
    if not (w and w.status in ("running", "error") and w.proc and w.proc.poll() is None):
        return rep
    try:
        st = workers.call(uid, "GET", "/api/status", timeout=10)
        if st.status_code == 200:
            a = st.json()["account"]
            rep.update(balance=a.get("balance"), equity=a.get("equity"), currency=a.get("currency", ""), online=True)
        pos = workers.call(uid, "GET", "/api/positions", timeout=10)
        if pos.status_code == 200:
            p = pos.json()
            rep.update(open_orders=len(p), floating_pl=round(sum(x.get("profit", 0) for x in p), 2))
        hist = workers.call(uid, "GET", "/api/history", params={"days": days}, timeout=60)
        if hist.status_code == 200:
            h = hist.json()
            s = h.get("summary", {})
            rep.update(closed_orders=s.get("trades", 0), net_pl=s.get("net_profit", 0),
                       win_rate_pct=s.get("win_rate_pct"), profit_factor=s.get("profit_factor"),
                       by_bot=h.get("by_bot", []))
    except Exception as e:
        rep["error"] = str(e)
    return rep


_report_cache: dict[tuple, tuple[float, dict]] = {}


def _cached_report(uid: int, days: int, max_age: float = 30) -> dict:
    k = (uid, days)
    hit = _report_cache.get(k)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    r = _report(uid, days)
    _report_cache[k] = (time.time(), r)
    return r


def _warnings(res: dict) -> list[dict]:
    out = []
    sysr = res["system"]
    if sysr["percent"] >= 90:
        out.append({"level": "critical", "text": f"RAM is {sysr['percent']}% used: workers or MT5 terminals may "
                                                 f"crash. Deactivate idle accounts or add memory."})
    elif sysr["percent"] >= 80:
        out.append({"level": "warning", "text": f"RAM is {sysr['percent']}% used. Each live account needs about "
                                                f"300-500 MB more."})
    live = [w for w in res["workers"] if w["kind"] == "mt5" and w["total_mb"]]
    per_live = (sum(w["total_mb"] for w in live) / len(live)) if live else 450
    if sysr["available_mb"] < per_live * 1.5:
        out.append({"level": "warning", "text": f"Only {sysr['available_mb']} MB RAM free: probably not enough to "
                                                f"start another live account (~{int(per_live)} MB each)."})
    if sysr["disk_free_gb"] < 2:
        out.append({"level": "warning", "text": f"Only {sysr['disk_free_gb']} GB disk free (each terminal copy "
                                                f"uses ~300 MB plus price history)."})
    for w in res["workers"]:
        u = db.user(w["user_id"])
        who = u["name"] if u else f"user {w['user_id']}"
        if w["status"] in ("error", "crashed", "failed"):
            out.append({"level": "critical" if w["status"] == "failed" else "warning",
                        "text": f"{who} · {w['label']}: {w['status']}: {(w['error'] or '')[:200]}"})
        elif w["error"]:
            out.append({"level": "warning", "text": f"{who} · {w['label']}: {w['error'][:200]}"})
    if any(w["kind"] == "paper" for w in res["workers"]) and not workers.feed_worker():
        out.append({"level": "warning", "text": "No live price feed: paper accounts can't get prices until an "
                                                "admin's MT5 account is active and running."})
    pending = len(db.users("pending"))
    if pending:
        out.append({"level": "info", "text": f"{pending} member(s) waiting for approval."})
    return out


@app.get("/admin/overview")
def admin_overview(ctx: Ctx = Depends(admin)):
    users = db.users()
    res = workers.resources()
    names = {u["id"]: u["name"] for u in users}
    for w in res["workers"]:
        w["name"] = names.get(w["user_id"], "?")
    feed = workers.feed_worker()
    return {"counts": {"total": len(users), "pending": sum(u["status"] == "pending" for u in users),
                       "active": sum(u["status"] == "active" for u in users),
                       "inactive": sum(u["status"] == "inactive" for u in users),
                       "admins": sum(u["role"] == "admin" for u in users),
                       "running_services": sum(w["status"] == "running" for w in res["workers"]),
                       "live_accounts": sum(w["kind"] == "mt5" for w in res["workers"])},
            "resources": res, "warnings": _warnings(res),
            "feed": {"ok": bool(feed), "user": names.get(feed.user_id) if feed else None,
                     "account": feed.label if feed else None},
            "installed_terminal": str(workers.installed_terminal) if workers.installed_terminal else None,
            "time": now_iso()}


@app.get("/admin/users")
def admin_users(status: str | None = None, ctx: Ctx = Depends(admin)):
    if status and status not in ("pending", "active", "inactive"):
        raise HTTPException(400, "Bad status")
    out = []
    for u in db.users(status):
        w = workers.get(u["id"])
        out.append({**_me(u), "accounts": len(db.accounts(u["id"])),
                    "active_account": (lambda a: {"label": a["label"], "kind": a["kind"]} if a else None)(
                        db.active_account(u["id"])),
                    "service": w.public() if w else None})
    return out


@app.get("/admin/users/{uid}")
def admin_user(uid: int, days: int = 30, ctx: Ctx = Depends(admin)):
    u = _target(uid)
    override = workers.limits()["members"].get(str(uid))
    return {"user": _me(u), "accounts": [_account_view(a, uid) for a in db.accounts(uid)],
            "limits": {"max_open_positions": workers.max_positions_for(uid), "override": override},
            "report": _cached_report(uid, max(1, min(days, 3650)), 10), "audit": db.audit_log(30, uid)}


@app.put("/admin/users/{uid}")
def admin_edit_user(uid: int, req: AdminUserReq, request: Request, ctx: Ctx = Depends(admin)):
    u = _target(uid)
    email = sec.clean_email(req.email)
    other = db.user_by_email(email)
    if other and other["id"] != uid:
        raise HTTPException(409, "That email is already used by another account")
    if uid == ctx.uid and req.role != "admin":
        raise HTTPException(400, "You can't remove your own admin role")
    chat = sec.clean_chat_id(req.telegram_chat_id)
    db.update_user(uid, name=sec.clean_name(req.name), email=email, phone=sec.clean_phone(req.phone),
                   telegram_chat_id=chat, role=req.role)
    db.audit(ctx.uid, "admin_edit_user", uid, f"role={req.role}", _ip(request))
    if (chat != u["telegram_chat_id"] or req.role != u["role"]) and u["status"] == "active":
        workers.restart(uid)
    return _me(db.user(uid))


class LimitReq(BaseModel):
    max_open_positions: int | None = Field(None, ge=1, le=500)   # None = back to the default


@app.get("/admin/limits")
def admin_limits(ctx: Ctx = Depends(admin)):
    lim = workers.limits()
    return {"default": lim["default"] or workers.env_max_positions(), "default_from": "admin" if lim["default"] else ".env",
            "env_default": workers.env_max_positions(), "members": lim["members"]}


@app.put("/admin/limits")
def admin_set_limits(req: LimitReq, request: Request, ctx: Ctx = Depends(admin)):
    """Default max open positions for every account (members with their own value keep it). Applied live."""
    workers.save_limits(default=req.max_open_positions)
    errors = workers.push_limits()
    db.audit(ctx.uid, "admin_limits", None, f"max_open_positions default={req.max_open_positions or '.env'}", _ip(request))
    return {**admin_limits(ctx), "errors": {str(k): v for k, v in errors.items()}}


@app.put("/admin/users/{uid}/limits")
def admin_set_user_limits(uid: int, req: LimitReq, request: Request, ctx: Ctx = Depends(admin)):
    """This member's own max open positions (None = use the default). Applied live."""
    _target(uid)
    workers.save_limits(member=(uid, req.max_open_positions))
    errors = workers.push_limits([uid])
    db.audit(ctx.uid, "admin_user_limits", uid, f"max_open_positions={req.max_open_positions or 'default'}", _ip(request))
    return {"max_open_positions": workers.max_positions_for(uid), "override": req.max_open_positions,
            "error": errors.get(uid)}


def _ensure_paper(uid: int) -> None:
    if not db.accounts(uid):
        db.add_account(uid, "Paper (real prices)", "paper", active=True)
    elif not db.active_account(uid):
        db.set_active_account(uid, db.accounts(uid)[0]["id"])


@app.post("/admin/users/{uid}/approve")
def admin_approve(uid: int, request: Request, ctx: Ctx = Depends(admin)):
    u = _target(uid)
    if u["status"] != "pending":
        raise HTTPException(400, "This member is not waiting for approval")
    db.update_user(uid, status="active", approved_at=now_iso(), approved_by=ctx.uid)
    _ensure_paper(uid)
    workers.ensure(uid)
    db.audit(ctx.uid, "approve", uid, "", _ip(request))
    return _me(db.user(uid))


@app.post("/admin/users/{uid}/activate")
def admin_activate(uid: int, request: Request, ctx: Ctx = Depends(admin)):
    u = _target(uid)
    db.update_user(uid, status="active", **({} if u["approved_at"] else {"approved_at": now_iso(), "approved_by": ctx.uid}))
    _ensure_paper(uid)
    workers.ensure(uid)
    db.audit(ctx.uid, "activate", uid, "", _ip(request))
    return _me(db.user(uid))


@app.post("/admin/users/{uid}/deactivate")
def admin_deactivate(uid: int, request: Request, ctx: Ctx = Depends(admin)):
    _guard_self(ctx, uid, "deactivate")
    _target(uid)
    workers.forget(uid)                              # bots stop; broker keeps SL/TP of open positions
    db.update_user(uid, status="inactive")
    db.delete_user_sessions(uid)                     # signed out everywhere, can't log in
    db.audit(ctx.uid, "deactivate", uid, "", _ip(request))
    return _me(db.user(uid))


@app.post("/admin/users/{uid}/password")
def admin_set_password(uid: int, req: AdminPasswordReq, request: Request, ctx: Ctx = Depends(admin)):
    u = _target(uid)
    sec.check_password_strength(req.new_password, u["email"])
    db.update_user(uid, password_hash=sec.hash_password(req.new_password))
    if uid != ctx.uid:
        db.delete_user_sessions(uid)
    db.audit(ctx.uid, "admin_password_reset", uid, "", _ip(request))
    return {"ok": True}


@app.delete("/admin/users/{uid}")
def admin_delete(uid: int, req: DeleteReq, request: Request, ctx: Ctx = Depends(admin)):
    _guard_self(ctx, uid, "delete")
    u = _target(uid)
    if req.confirm_email.strip().lower() != u["email"]:
        raise HTTPException(400, "Type the member's email exactly to confirm")
    workers.forget(uid)
    for a in db.accounts(uid):
        if a["kind"] == "mt5" and not a["terminal_path"]:
            terminals.remove_copy(workers.terminal_dir(a["id"]))
    _remove_photo_file(u["photo"])
    member_dir = workers.member_dir(uid)
    if member_dir.is_dir() and member_dir.parent == DATA / "members":
        shutil.rmtree(member_dir, ignore_errors=True)
    db.delete_user(uid)
    db.audit(ctx.uid, "delete_user", None, f"{u['name']} <{u['email']}> (id {uid})", _ip(request))
    return {"ok": True}


@app.post("/admin/users/{uid}/photo")
async def admin_upload_photo(uid: int, request: Request, file: UploadFile = File(...), ctx: Ctx = Depends(admin)):
    _target(uid)
    _save_photo(uid, await file.read(MAX_PHOTO + 1))
    db.audit(ctx.uid, "admin_photo_upload", uid, "", _ip(request))
    return _me(db.user(uid))


@app.delete("/admin/users/{uid}/photo")
def admin_delete_photo(uid: int, request: Request, ctx: Ctx = Depends(admin)):
    u = _target(uid)
    _remove_photo_file(u["photo"])
    db.update_user(uid, photo=None)
    db.audit(ctx.uid, "admin_photo_delete", uid, "", _ip(request))
    return _me(db.user(uid))


@app.post("/admin/users/{uid}/service/restart")
def admin_restart(uid: int, request: Request, ctx: Ctx = Depends(admin)):
    _target(uid)
    w = workers.restart(uid)
    db.audit(ctx.uid, "admin_service_restart", uid, "", _ip(request))
    return {"ok": True, "service": w.public() if w else None}


@app.get("/admin/users/{uid}/bots")
def admin_user_bots(uid: int, ctx: Ctx = Depends(admin)):
    _target(uid)
    return _bots_of(uid)


@app.get("/admin/users/{uid}/positions")
def admin_user_positions(uid: int, ctx: Ctx = Depends(admin)):
    _target(uid)
    try:
        r = workers.call(uid, "GET", "/api/positions", timeout=15)
    except Exception as e:
        raise HTTPException(503, str(e)) from None
    return JSONResponse(r.json(), status_code=r.status_code)


@app.get("/admin/users/{uid}/history")
def admin_user_history(uid: int, days: int = 30, ctx: Ctx = Depends(admin)):
    _target(uid)
    try:
        r = workers.call(uid, "GET", "/api/history", params={"days": max(1, min(days, 3650))}, timeout=60)
    except Exception as e:
        raise HTTPException(503, str(e)) from None
    return JSONResponse(r.json(), status_code=r.status_code)


@app.get("/admin/reports")
def admin_reports(days: int = 30, ctx: Ctx = Depends(admin)):
    days = max(1, min(days, 3650))
    users = [u for u in db.users() if u["status"] != "pending"]
    rows = list(pool.map(lambda u: _cached_report(u["id"], days), users))
    strat: dict[str, dict] = {}
    for r in rows:
        for name, s in r["strategies"].items():
            t = strat.setdefault(name, {"strategy": name, "members": 0, "bots": 0, "running": 0})
            t["members"] += 1
            t["bots"] += s["bots"]
            t["running"] += s["running"]
    num = lambda k: round(sum(r[k] or 0 for r in rows), 2)
    return {"days": days, "rows": rows, "strategies": sorted(strat.values(), key=lambda x: -x["bots"]),
            "totals": {"members": len(rows), "bots": num("bots"), "running_bots": num("running_bots"),
                       "open_orders": num("open_orders"), "closed_orders": num("closed_orders"),
                       "floating_pl": num("floating_pl"), "net_pl": num("net_pl")}}


@app.post("/admin/clone")
def admin_clone(req: CloneReq, request: Request, ctx: Ctx = Depends(admin)):
    _target(req.source_user_id)
    src = {b["id"]: b for b in _bots_of(req.source_user_id)}
    picked = [src[i] for i in req.bot_ids if i in src]
    if not picked:
        raise HTTPException(400, "None of the selected bots exist")
    fields = BotSettings.model_fields.keys()
    results = []
    for tid in dict.fromkeys(req.target_user_ids):
        t = db.user(tid)
        if not t or t["status"] == "pending":
            results.append({"user_id": tid, "ok": False, "error": "Member not found or not approved"})
            continue
        if tid == req.source_user_id:
            results.append({"user_id": tid, "name": t["name"], "ok": False, "error": "Same member as the source"})
            continue
        existing = {b["name"] for b in _bots_of(tid)}
        made, errors = [], []
        for b in picked:
            s = {k: b[k] for k in fields if k in b}
            name, n = s["name"], 2
            while name in existing:
                name = f"{s['name']} #{n}"[:80]
                n += 1
            s["name"] = name
            existing.add(name)
            try:
                settings = BotSettings(**s)
                w = workers.get(tid)
                if w and w.status in ("running", "error") and w.proc and w.proc.poll() is None:
                    r = workers.call(tid, "POST", "/api/bots", json=settings.model_dump(), timeout=15)
                    if r.status_code != 200:
                        raise RuntimeError(r.json().get("detail", r.text))
                else:   # worker not running: safe to write the member's file directly
                    path = workers.member_dir(tid) / "bots.json"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    BotStore(path).create(settings)
                made.append(name)
            except Exception as e:
                errors.append(f"{b['name']}: {e}")
        results.append({"user_id": tid, "name": t["name"], "ok": not errors, "created": made, "errors": errors})
        db.audit(ctx.uid, "clone_bots", tid, f"from user {req.source_user_id}: {', '.join(made)}", _ip(request))
    for k in [k for k in _report_cache if k[0] in req.target_user_ids]:
        _report_cache.pop(k, None)
    return {"results": results}


@app.get("/admin/audit")
def admin_audit(limit: int = 200, ctx: Ctx = Depends(admin)):
    return db.audit_log(max(1, min(limit, 1000)))


# =====================================================================================  pages
PUBLIC_PAGES = {"/login": "login.html", "/register": "register.html"}
MEMBER_PAGES = {"/": "index.html", "/chart": "chart.html", "/strategies": "strategies.html", "/history": "history.html", "/news": "news.html",
                "/profile": "profile.html", "/accounts": "accounts.html"}
ADMIN_PAGES = {"/admin": "admin.html", "/advisor": "advisor.html", "/settings": "settings.html"}


def _page(name: str, ctx: Ctx | None) -> HTMLResponse:
    html = (STATIC / name).read_text(encoding="utf-8")
    me_json = json.dumps(_me(ctx.user, ctx.session["csrf"]) if ctx else None).replace("<", "\\u003c")
    html = html.replace("<head>", f"<head>\n<script>window.FB_ME = {me_json};</script>", 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


def _serve(request: Request, path: str):
    ctx = _session_user(request)
    if path in PUBLIC_PAGES:
        if ctx:
            return RedirectResponse("/", status_code=303)
        return _page(PUBLIC_PAGES[path], None)
    if not ctx:
        nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?next={quote(nxt, safe='/')}", status_code=303)
    if path in ADMIN_PAGES:
        if not (ctx.is_admin and ctx.user["status"] == "active"):
            return RedirectResponse("/", status_code=303)
        return _page(ADMIN_PAGES[path], ctx)
    return _page(MEMBER_PAGES[path], ctx)


def _page_route(path: str):
    def route(request: Request):
        return _serve(request, path)
    return route


for _p in [*PUBLIC_PAGES, *MEMBER_PAGES, *ADMIN_PAGES]:
    app.add_api_route(_p, _page_route(_p), methods=["GET"], include_in_schema=False)
