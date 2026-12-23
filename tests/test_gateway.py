"""Gateway: registration, approval, sessions, CSRF, isolation between members, admin rights, input security.
Trading workers are not started here (WorkerManager.ensure is stubbed)."""
import io
import os
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="fb_gw_"))
os.environ.update({"DATA_DIR": str(_TMP), "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "", "MT5_PATH": ""})

from fastapi.testclient import TestClient  # noqa: E402

import app.gateway.app as gw  # noqa: E402
from app.gateway import security as sec  # noqa: E402

PW = "Secret123"


@pytest.fixture(autouse=True)
def _no_workers(monkeypatch):
    monkeypatch.setattr(gw.workers, "start_all", lambda: None)
    monkeypatch.setattr(gw.workers, "ensure", lambda uid: None)
    monkeypatch.setattr(gw.workers, "restart", lambda uid: None)
    monkeypatch.setattr(gw.workers, "forget", lambda uid: None)
    for lim in (gw.login_ip_limit, gw.login_email_limit, gw.register_limit):
        lim._hits.clear()


def client() -> TestClient:
    return TestClient(gw.app, base_url="http://testserver")


def register(c, email, name="Test User", phone="+91 98765 43210", password=PW):
    return c.post("/auth/register", json={"name": name, "email": email, "phone": phone, "password": password})


def login(c, email, password=PW):
    r = c.post("/auth/login", json={"email": email, "password": password})
    if r.status_code == 200:
        c.headers["X-CSRF-Token"] = r.json()["user"]["csrf"]
    return r


def make_admin(email="admin@example.com"):
    uid = gw.db.create_user("Admin", email, "+1 555 0100 000", sec.hash_password(PW), role="admin", status="active")
    return uid


# ---------------------------------------------------------------- registration & approval
def test_register_requires_all_fields_and_strong_password():
    c = client()
    assert register(c, "a1@example.com", name="").status_code == 400
    assert register(c, "not-an-email").status_code == 400
    assert register(c, "a2@example.com", phone="abc").status_code == 400
    assert register(c, "a3@example.com", password="short1").status_code == 400
    assert register(c, "a4@example.com", password="lettersonly").status_code == 400
    r = register(c, "a5@example.com")
    assert r.status_code == 200 and "approve" in r.json()["message"]
    assert register(c, "A5@Example.com").status_code == 409            # same email, different case


def test_pending_member_can_login_but_not_act():
    c = client()
    register(c, "pending@example.com")
    r = login(c, "pending@example.com")
    assert r.status_code == 200 and r.json()["user"]["status"] == "pending"
    assert c.get("/auth/me").status_code == 200
    for method, path, body in [("GET", "/api/bots", None), ("POST", "/api/kill", None),
                               ("PUT", "/me/profile", {"name": "X Y", "phone": "1234567", "telegram_chat_id": ""}),
                               ("POST", "/me/password", {"current_password": PW, "new_password": "Other1234"}),
                               ("POST", "/me/accounts", {"label": "x", "mt5_login": 1, "mt5_server": "S-1", "mt5_password": "pass"})]:
        r = c.request(method, path, json=body)
        assert r.status_code == 403, (path, r.status_code)
        assert "approval" in r.json()["detail"]
    assert c.get("/admin/overview").status_code == 403
    # pages load (read-only view), the admin page does not
    assert c.get("/").status_code == 200
    assert c.get("/admin", follow_redirects=False).status_code == 303


def test_admin_approves_then_member_is_active_with_paper_account():
    make_admin("boss@example.com")
    c = client()
    register(c, "newbie@example.com")
    uid = gw.db.user_by_email("newbie@example.com")["id"]
    a = client()
    login(a, "boss@example.com")
    assert any(u["email"] == "newbie@example.com" for u in a.get("/admin/users?status=pending").json())
    r = a.post(f"/admin/users/{uid}/approve")
    assert r.status_code == 200 and r.json()["status"] == "active"
    accts = gw.db.accounts(uid)
    assert len(accts) == 1 and accts[0]["kind"] == "paper" and accts[0]["is_active"] == 1
    login(c, "newbie@example.com")
    assert c.put("/me/profile", json={"name": "New Bie", "phone": "+44 7700 900123", "telegram_chat_id": "12345"}).status_code == 200


def test_inactive_member_cannot_login_and_sessions_end():
    make_admin("boss2@example.com")
    c = client()
    register(c, "gone@example.com")
    uid = gw.db.user_by_email("gone@example.com")["id"]
    gw.db.update_user(uid, status="active")
    login(c, "gone@example.com")
    assert c.get("/auth/me").status_code == 200
    a = client()
    login(a, "boss2@example.com")
    assert a.post(f"/admin/users/{uid}/deactivate").status_code == 200
    assert c.get("/auth/me").status_code == 401                         # existing session is gone
    r = client().post("/auth/login", json={"email": "gone@example.com", "password": PW})
    assert r.status_code == 403 and "inactive" in r.json()["detail"]


# ---------------------------------------------------------------- sessions, CSRF, passwords
def test_csrf_token_required_for_writes():
    c = client()
    register(c, "csrf@example.com")
    gw.db.update_user(gw.db.user_by_email("csrf@example.com")["id"], status="active")
    login(c, "csrf@example.com")
    good = c.headers.pop("X-CSRF-Token")
    body = {"name": "Csrf User", "phone": "1234567", "telegram_chat_id": ""}
    assert c.put("/me/profile", json=body).status_code == 403
    assert c.put("/me/profile", json=body, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert c.put("/me/profile", json=body, headers={"X-CSRF-Token": good}).status_code == 200


def test_cross_site_origin_blocked():
    c = client()
    r = c.post("/auth/login", json={"email": "x@example.com", "password": PW}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_password_change_signs_out_other_devices():
    c1, c2 = client(), client()
    register(c1, "pw@example.com")
    gw.db.update_user(gw.db.user_by_email("pw@example.com")["id"], status="active")
    login(c1, "pw@example.com")
    login(c2, "pw@example.com")
    assert c1.post("/me/password", json={"current_password": "wrong", "new_password": "Newpass123"}).status_code == 400
    assert c1.post("/me/password", json={"current_password": PW, "new_password": "Newpass123"}).status_code == 200
    assert c1.get("/auth/me").status_code == 200
    assert c2.get("/auth/me").status_code == 401
    assert login(client(), "pw@example.com").status_code == 401
    assert login(client(), "pw@example.com", "Newpass123").status_code == 200


def test_login_rate_limited():
    c = client()
    register(c, "brute@example.com")
    codes = [c.post("/auth/login", json={"email": "brute@example.com", "password": f"Wrong{i}x"}).status_code
             for i in range(7)]
    assert codes[:5] == [401] * 5 and codes[-1] == 429


def test_session_cookie_is_httponly_and_wrong_password_generic():
    c = client()
    register(c, "cookie@example.com")
    r = c.post("/auth/login", json={"email": "cookie@example.com", "password": PW})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    a = client().post("/auth/login", json={"email": "nobody@example.com", "password": PW}).json()["detail"]
    b = client().post("/auth/login", json={"email": "cookie@example.com", "password": "Wrong123"}).json()["detail"]
    assert a == b                                                         # no account enumeration


# ---------------------------------------------------------------- isolation & admin rights
def test_member_cannot_reach_other_members_or_admin_routes():
    make_admin("boss3@example.com")
    c1, c2 = client(), client()
    for c, e in ((c1, "m1@example.com"), (c2, "m2@example.com")):
        register(c, e)
        gw.db.update_user(gw.db.user_by_email(e)["id"], status="active")
        login(c, e)
    u1 = gw.db.user_by_email("m1@example.com")["id"]
    aid = gw.db.add_account(u1, "Mine", "mt5", 111, "Srv-1", gw.box.encrypt("pw"))
    assert c2.put(f"/me/accounts/{aid}", json={"label": "hack", "mt5_login": 111, "mt5_server": "Srv-1"}).status_code == 404
    assert c2.delete(f"/me/accounts/{aid}").status_code == 404
    assert c2.post(f"/me/accounts/{aid}/activate", json={"confirm": True}).status_code == 404
    assert c2.get(f"/media/photo/{u1}").status_code == 404
    for path in ["/admin/overview", "/admin/users", f"/admin/users/{u1}", "/admin/reports", "/admin/audit"]:
        assert c2.get(path).status_code == 403, path
    assert c2.post(f"/admin/users/{u1}/deactivate").status_code == 403
    assert c2.get("/api/internal/health").status_code == 404               # internal routes are never proxied
    # account list never contains passwords
    assert all("mt5_password_enc" not in a and "password" not in a for a in c1.get("/me/accounts").json())


def test_admin_cannot_lock_themselves_out():
    uid = make_admin("boss4@example.com")
    a = client()
    login(a, "boss4@example.com")
    assert a.post(f"/admin/users/{uid}/deactivate").status_code == 400
    assert a.request("DELETE", f"/admin/users/{uid}", json={"confirm_email": "boss4@example.com"}).status_code == 400
    r = a.put(f"/admin/users/{uid}", json={"name": "Admin", "email": "boss4@example.com", "phone": "+1 555 0100 000",
                                            "telegram_chat_id": "", "role": "member"})
    assert r.status_code == 400


def test_admin_delete_requires_typed_email_and_removes_everything():
    make_admin("boss5@example.com")
    c = client()
    register(c, "bye@example.com")
    uid = gw.db.user_by_email("bye@example.com")["id"]
    (gw.workers.member_dir(uid)).mkdir(parents=True, exist_ok=True)
    (gw.workers.member_dir(uid) / "bots.json").write_text("[]")
    a = client()
    login(a, "boss5@example.com")
    assert a.request("DELETE", f"/admin/users/{uid}", json={"confirm_email": "wrong@example.com"}).status_code == 400
    assert a.request("DELETE", f"/admin/users/{uid}", json={"confirm_email": "bye@example.com"}).status_code == 200
    assert gw.db.user(uid) is None and not gw.workers.member_dir(uid).exists()


def test_clone_bots_creates_stopped_copies(tmp_path):
    from app.models import BotSettings
    from app.storage import BotStore
    make_admin("boss6@example.com")
    ids = []
    for e in ("src@example.com", "dst@example.com"):
        register(client(), e)
        u = gw.db.user_by_email(e)["id"]
        gw.db.update_user(u, status="active")
        ids.append(u)
    src_dir = gw.workers.member_dir(ids[0])
    src_dir.mkdir(parents=True, exist_ok=True)
    store = BotStore(src_dir / "bots.json")
    b = store.create(BotSettings(name="Gold breakout", symbol="XAUUSD", timeframe="M15", strategy="sma_cross"))
    store.set_enabled(b.id, True)
    a = client()
    login(a, "boss6@example.com")
    r = a.post("/admin/clone", json={"source_user_id": ids[0], "bot_ids": [b.id], "target_user_ids": [ids[1]]}).json()
    assert r["results"][0]["created"] == ["Gold breakout"]
    copies = BotStore(gw.workers.member_dir(ids[1]) / "bots.json").list()
    assert len(copies) == 1 and copies[0].enabled is False and copies[0].strategy == "sma_cross"
    a.post("/admin/clone", json={"source_user_id": ids[0], "bot_ids": [b.id], "target_user_ids": [ids[1]]})
    names = sorted(x.name for x in BotStore(gw.workers.member_dir(ids[1]) / "bots.json").list())
    assert names == ["Gold breakout", "Gold breakout #2"]


# ---------------------------------------------------------------- injection & uploads
def test_sql_and_script_injection_are_harmless():
    c = client()
    # SQL injection in login: parameterised queries treat it as a plain (wrong) email
    r = c.post("/auth/login", json={"email": "' OR '1'='1' --", "password": "' OR '1'='1"})
    assert r.status_code == 401
    assert register(c, "x@example.com'); DROP TABLE users; --").status_code == 400
    assert gw.db.user_count() >= 0                                         # users table still exists
    # script tags in names are refused; quotes and brackets in other fields too
    assert register(c, "xss@example.com", name="<script>alert(1)</script>").status_code == 400
    assert register(c, "xss2@example.com", name='Bob" onmouseover="x').status_code == 400
    # an apostrophe is a normal name character (stored safely)
    assert register(c, "obrien@example.com", name="Seán O'Brien").status_code == 200
    assert gw.db.user_by_email("obrien@example.com")["name"] == "Seán O'Brien"


def test_page_injects_user_json_safely():
    c = client()
    uid = gw.db.create_user("Ana Lee", "inject2@example.com", "1234567", sec.hash_password(PW), status="active")
    gw.db.update_user(uid, name="Ana </script><b>x")                     # even if bad data got into the DB
    login(c, "inject2@example.com")
    html = c.get("/profile").text
    assert "</script><b>x" not in html and "\\u003c/script>" in html


def test_photo_upload_validates_and_reencodes():
    from PIL import Image
    c = client()
    register(c, "pic@example.com")
    uid = gw.db.user_by_email("pic@example.com")["id"]
    gw.db.update_user(uid, status="active")
    login(c, "pic@example.com")
    fake = io.BytesIO(b"<svg onload=alert(1)>")
    assert c.post("/me/photo", files={"file": ("x.png", fake, "image/png")}).status_code == 400
    buf = io.BytesIO()
    Image.new("RGB", (800, 400), "red").save(buf, "PNG")
    buf.seek(0)
    r = c.post("/me/photo", files={"file": ("me.png", buf, "image/png")})
    assert r.status_code == 200 and r.json()["photo_url"]
    img = c.get(r.json()["photo_url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(img.content)).size == (320, 320)
    assert client().get(r.json()["photo_url"]).status_code == 401            # not logged in


def test_mt5_password_stored_encrypted():
    c = client()
    register(c, "mt5@example.com")
    uid = gw.db.user_by_email("mt5@example.com")["id"]
    gw.db.update_user(uid, status="active")
    login(c, "mt5@example.com")
    r = c.post("/me/accounts", json={"label": "Live", "mt5_login": "12345678", "mt5_server": "Vantage-Live",
                                     "mt5_password": "TopSecret!"})
    assert r.status_code == 200 and not r.json()["is_active"]
    raw = gw.db.one("SELECT mt5_password_enc FROM accounts WHERE id = ?", (r.json()["id"],))["mt5_password_enc"]
    assert "TopSecret" not in raw and gw.box.decrypt(raw) == "TopSecret!"
    c2 = client()
    register(c2, "mt5b@example.com")
    gw.db.update_user(gw.db.user_by_email("mt5b@example.com")["id"], status="active")
    login(c2, "mt5b@example.com")
    dup = c2.post("/me/accounts", json={"label": "Mine", "mt5_login": "12345678", "mt5_server": "vantage-live",
                                        "mt5_password": "x1234"})
    assert dup.status_code == 409                                         # one MT5 account can't be added twice


def test_security_headers():
    r = client().get("/login")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"


def test_unauthenticated_pages_redirect_to_login():
    r = client().get("/strategies?s=x", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=/strategies")


def test_members_have_no_advisor_settings_or_ideas():
    make_admin("boss7@example.com")
    c = client()
    register(c, "limited@example.com")
    gw.db.update_user(gw.db.user_by_email("limited@example.com")["id"], status="active")
    login(c, "limited@example.com")
    for page in ("/advisor", "/settings"):
        r = c.get(page, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/", page
    for method, path in [("GET", "/api/advisor/status"), ("POST", "/api/advisor/run"), ("GET", "/api/recommendations"),
                         ("GET", "/api/ideas?strategy=sma_cross"), ("POST", "/api/ideas/apply"),
                         ("GET", "/api/settings"), ("PUT", "/api/settings"), ("GET", "/api/manual"),
                         ("POST", "/api/manual/order"), ("DELETE", "/api/manual/orders/1")]:
        assert c.request(method, path).status_code == 403, path
    assert c.get("/strategies").status_code == 200
    assert c.get("/chart").status_code == 200            # the market chart page is open to members
    a = client()
    login(a, "boss7@example.com")
    assert a.get("/advisor").status_code == 200 and a.get("/settings").status_code == 200


def test_admin_sets_max_open_positions_live(monkeypatch):
    pushed = []
    monkeypatch.setattr(gw.workers, "push_limits", lambda uids=None: pushed.append(uids) or {})
    make_admin("boss8@example.com")
    c = client()
    register(c, "lim@example.com")
    mid = gw.db.user_by_email("lim@example.com")["id"]
    gw.db.update_user(mid, status="active")
    login(c, "lim@example.com")
    # members can't change limits: neither the gateway route nor their own service's endpoint
    assert c.put("/admin/limits", json={"max_open_positions": 50}).status_code == 403
    assert c.put("/api/limits", json={"max_open_positions": 50}).status_code == 403

    a = client()
    login(a, "boss8@example.com")
    env_default = gw.workers.env_max_positions()
    assert a.get("/admin/limits").json()["default"] == env_default
    r = a.put("/admin/limits", json={"max_open_positions": 3}).json()
    assert r["default"] == 3 and r["default_from"] == "admin" and pushed[-1] is None   # pushed to every service
    assert gw.workers.max_positions_for(mid) == 3
    r = a.put(f"/admin/users/{mid}/limits", json={"max_open_positions": 1}).json()
    assert r["max_open_positions"] == 1 and pushed[-1] == [mid]
    assert a.get(f"/admin/users/{mid}").json()["limits"] == {"max_open_positions": 1, "override": 1}
    assert a.put(f"/admin/users/{mid}/limits", json={"max_open_positions": 0}).status_code in (400, 422)
    a.put(f"/admin/users/{mid}/limits", json={"max_open_positions": None})          # back to the default
    assert gw.workers.max_positions_for(mid) == 3
    a.put("/admin/limits", json={"max_open_positions": None})                         # back to .env
    assert gw.workers.max_positions_for(mid) == env_default
