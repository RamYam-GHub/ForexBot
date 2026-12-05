"""A real worker process (paper broker) serves the internal feed; FeedPaperBroker trades on those prices and
persists its state. Also: worker environments never contain the admin's .env secrets."""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def feed_worker():
    port, tmp = _port(), tempfile.mkdtemp(prefix="fb_feed_")
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "TEMP", "TMP", "USERPROFILE", "WINDIR")}
    env.update({"FB_WORKER": "1", "BROKER": "paper", "API_KEY": "worker-key", "FEED_KEY": "feed-key", "DATA_DIR": tmp,
                "TELEGRAM_COMMANDS": "false", "ADVISOR_HOURS": "0"})
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
                          "--log-level", "warning"], cwd=ROOT, env=env)
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            if httpx.get(f"{url}/api/internal/health", headers={"X-API-Key": "worker-key"}, timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.5)
    else:
        p.kill()
        pytest.fail("worker did not start")
    yield url
    p.kill()


def test_feed_endpoints_need_a_key(feed_worker):
    assert httpx.get(f"{feed_worker}/api/internal/tick/EURUSD").status_code == 401
    assert httpx.get(f"{feed_worker}/api/internal/tick/EURUSD", headers={"X-Feed-Key": "nope"}).status_code == 401
    # the feed key only opens market data, not the trading API
    assert httpx.get(f"{feed_worker}/api/bots", headers={"X-Feed-Key": "feed-key"}).status_code == 401
    assert httpx.get(f"{feed_worker}/api/internal/tick/EURUSD", headers={"X-Feed-Key": "feed-key"}).status_code == 200


def test_feed_paper_broker_trades_on_feed_prices_and_persists(feed_worker, tmp_path):
    from app.brokers.feed_paper_broker import FeedPaperBroker
    from app.models import Side
    state = tmp_path / "paper.json"
    b = FeedPaperBroker(f"{feed_worker}/api/internal", "feed-key", state)
    bars = b.get_bars("EURUSD", "M15", 300)
    assert len(bars) == 300 and list(bars.columns) == ["open", "high", "low", "close", "volume"]
    info = b.symbol_info("EURUSD")
    assert info.pip > 0
    t = b.get_tick("EURUSD")
    r = b.market_order("EURUSD", Side.BUY, 0.1, round(t.bid - 50 * info.pip, 5), round(t.bid + 50 * info.pip, 5), 260001)
    assert r.ok and abs(r.price - t.ask) < 1e-9
    assert state.exists()
    b2 = FeedPaperBroker(f"{feed_worker}/api/internal", "feed-key", state)   # "restart"
    assert [p.ticket for p in b2.positions()] == [r.ticket]
    b2.close_position(b2.positions()[0])
    b3 = FeedPaperBroker(f"{feed_worker}/api/internal", "feed-key", state)
    assert not b3.positions() and len(b3.history(t.time.replace(year=2000))) == 1


def test_feed_unavailable_is_a_clear_error(tmp_path):
    from app.brokers.feed_paper_broker import FeedPaperBroker
    b = FeedPaperBroker(f"http://127.0.0.1:{_port()}/x", "k", tmp_path / "s.json")
    with pytest.raises(RuntimeError, match="feed"):
        b.get_tick("EURUSD")


def test_worker_env_excludes_admin_secrets(monkeypatch, tmp_path):
    from app.gateway.db import Database
    from app.gateway.security import SecretBox
    from app.gateway.workers import Worker, WorkerManager
    monkeypatch.setenv("MT5_PASSWORD", "admin-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-admin")
    monkeypatch.setenv("API_KEY", "old-shared-key")
    db = Database(tmp_path / "app.db")
    wm = WorkerManager(db, SecretBox(tmp_path / "k"), tmp_path,
                       {"TELEGRAM_BOT_TOKEN": "tok", "ANTHROPIC_API_KEY": "sk-admin", "MT5_PATH": ""}, 8010)
    uid = db.create_user("M", "m@example.com", "1234567", "x", status="active")
    aid = db.add_account(uid, "Paper", "paper", active=True)
    env = wm._worker_env(Worker(uid, aid, "paper", "Paper"), db.account(aid, private=True), db.user(uid))
    assert env["FB_WORKER"] == "1" and env["BROKER"] == "feedpaper"
    assert "MT5_PASSWORD" not in env and env["ANTHROPIC_API_KEY"] == "" and env["API_KEY"] != "old-shared-key"
    assert env["TELEGRAM_BOT_TOKEN"] == ""          # no chat id -> no Telegram
    assert env["DATA_DIR"].endswith(str(Path("members") / str(uid)))


def test_feed_retries_once_on_dropped_connection(monkeypatch):
    import httpx
    from app.brokers.feed_paper_broker import FeedPaperBroker
    b = FeedPaperBroker("http://127.0.0.1:9", "k")
    calls = []

    def flaky(path, params=None):
        calls.append(path)
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setattr(b._http, "get", flaky)
    assert b._get("/tick/EURUSD") == {"ok": True} and len(calls) == 2


def test_market_chart_endpoint(feed_worker):
    h = {"X-API-Key": "worker-key"}
    r = httpx.get(f"{feed_worker}/api/market/EURUSD/chart", params={"timeframe": "M15", "bars": 200}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    b = d["bars"]
    assert len(b["t"]) >= 200 and all(len(b[k]) == len(b["t"]) for k in "ohlcv")
    assert b["t"] == sorted(b["t"]) and d["digits"] > 0 and d["ask"] >= d["bid"]
    assert d["book"] is None                              # the paper broker has no market depth
    assert httpx.get(f"{feed_worker}/api/market/EURUSD/chart", params={"timeframe": "X9"}, headers=h).status_code == 400
    assert httpx.get(f"{feed_worker}/api/market/EURUSD/chart").status_code == 401
    # the order book also travels through the internal feed (paper accounts read it from the admin's MT5)
    from app.brokers.feed_paper_broker import FeedPaperBroker
    assert FeedPaperBroker(f"{feed_worker}/api/internal", "feed-key").market_book("EURUSD") is None
