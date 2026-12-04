from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from app.advisor import RecStore, apply_change, diff_settings
from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.ideas import ideas_for
from app.models import BotSettings
from app.rules import breakeven_sl, in_hours, parse_hours
from app.strategies import create_strategy, list_strategies


def test_parse_and_in_hours():
    w = parse_hours("07:00-20:00")
    assert w == (420, 1200)
    assert in_hours(w, datetime(2026, 1, 1, 7, 0, tzinfo=timezone.utc))
    assert not in_hours(w, datetime(2026, 1, 1, 20, 0, tzinfo=timezone.utc))
    wrap = parse_hours("22:00-06:00")
    assert in_hours(wrap, datetime(2026, 1, 1, 23, 30)) and in_hours(wrap, datetime(2026, 1, 1, 5, 59))
    assert not in_hours(wrap, datetime(2026, 1, 1, 12, 0))
    assert in_hours(None, datetime(2026, 1, 1, 3, 0))
    with pytest.raises(ValueError):
        parse_hours("7-20")


def test_bot_settings_validates_hours():
    assert BotSettings(trade_hours=" 07:00-20:00 ").trade_hours == "07:00-20:00"
    assert BotSettings(trade_hours="").trade_hours is None
    with pytest.raises(ValueError):
        BotSettings(trade_hours="25:00-26:00")


def test_breakeven_sl():
    assert breakeven_sl(True, 100, 100.9, 99, 1.0, 1.0) is None          # +0.9R: not yet
    assert breakeven_sl(True, 100, 101.0, 99, 1.0, 1.0, 0.01) == pytest.approx(100.01)
    assert breakeven_sl(True, 100, 101.5, 100.5, 1.0, 1.0) is None       # SL already above entry
    assert breakeven_sl(False, 100, 99, 101, 1.0, 1.0) == 100


def test_backtest_time_stop_and_hours():
    df = synthetic_bars(3000, seed=3)
    strat = create_strategy("sma_cross", {"fast": 5, "slow": 20})
    base = run_backtest(df, strat, BacktestConfig(sl_pips=500, tp_pips=None, trail_pips=None, close_on_opposite=False))
    ts = run_backtest(df, strat, BacktestConfig(sl_pips=500, tp_pips=None, trail_pips=None, close_on_opposite=False,
                                                max_hold_bars=3))
    assert any(t["reason"] == "time" for t in ts["trades"])
    assert ts["stats"]["trades"] >= base["stats"]["trades"]
    hrs = run_backtest(df, strat, BacktestConfig(sl_pips=20, tp_pips=40, trade_hours="10:00-11:00"))
    for t in hrs["trades"]:
        h = pd.Timestamp(t["entry_time"]).hour
        assert h == 10


def test_backtest_breakeven_limits_losses():
    df = synthetic_bars(3000, seed=5)
    strat = create_strategy("sma_cross", {"fast": 5, "slow": 20})
    be = run_backtest(df, strat, BacktestConfig(sl_pips=20, tp_pips=60, trail_pips=None, breakeven_r=1.0))
    assert be["stats"]["trades"] > 0
    # with break-even, no trade that hit SL after the move can lose more than the initial risk
    assert min(t["pips"] for t in be["trades"]) >= -20 - 5


@pytest.mark.parametrize("name", ["donchian_breakout", "bollinger_reversion"])
def test_new_strategies_signal(name):
    df = synthetic_bars(3000, seed=1)
    s = create_strategy(name, {})
    sig = s.generate_signals(df)
    assert set(np.unique(sig)) <= {-1, 0, 1} and (sig != 0).sum() > 0
    assert s.indicators(df)["overlays"]
    assert s.explain_state(df, 0.0001)


def test_filters_reduce_signals():
    df = synthetic_bars(3000, seed=2)
    plain = (create_strategy("sma_cross", {"fast": 5, "slow": 20}).generate_signals(df) != 0).sum()
    filt = (create_strategy("sma_cross", {"fast": 5, "slow": 20, "adx_min": 25}).generate_signals(df) != 0).sum()
    assert filt <= plain
    lo = (create_strategy("donchian_breakout", {"long_only": True}).generate_signals(df) == -1).sum()
    assert lo == 0


def test_ideas_are_well_formed():
    for st in list_strategies():
        for i in ideas_for(st["name"]):
            assert i["id"] and i["title"] and i["change"]
            new = apply_change(BotSettings(strategy=st["name"]).model_dump(), i["change"], lambda tf: 10.0)
            if "params" in i["change"]:
                create_strategy(st["name"], new["params"])   # params must be valid for the strategy


def test_apply_change_atr_and_diff():
    s = BotSettings(timeframe="M15").model_dump()
    new = apply_change(s, {"stops_atr": {"sl": 1.5, "tp": 3, "trail": None}}, lambda tf: 10.0)
    assert new["sl_pips"] == 15 and new["tp_pips"] == 30 and new["trail_pips"] is None
    d = diff_settings(s, new)
    assert d["sl_pips"] == {"from": 20, "to": 15}


def test_recstore_lifecycle(tmp_path):
    r = RecStore(tmp_path / "recs.json")
    a = r.upsert("k1", title="t", metrics={"x": 1})
    assert a["status"] == "new"
    r.upsert("k1", title="t", metrics={"x": 2})
    assert any(h["event"] == "re-checked" for h in r.get(a["id"])["history"])
    r.expire_missing("k", set())
    assert r.get(a["id"])["status"] == "expired"
    r.upsert("k1", title="t", metrics={"x": 2})
    assert r.get(a["id"])["status"] == "new"
    r.set_status(a["id"], "dismissed", "no")
    r.upsert("k1", title="t", metrics={"x": 3})
    assert r.get(a["id"])["status"] == "dismissed"   # dismissed stays dismissed
    assert RecStore(tmp_path / "recs.json").get(a["id"])["status"] == "dismissed"  # persisted


def test_apply_and_remove_ideas_api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("ADVISOR_HOURS", "0")
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    H = {"X-API-Key": "k"}
    with TestClient(main.app) as c:
        b = c.post("/api/bots", headers=H, json={"name": "t", "symbol": "EURUSD", "timeframe": "M15",
                                                  "strategy": "rsi_reversion", "sl_pips": 20}).json()
        r = c.post("/api/ideas/apply", headers=H, json={"bot_id": b["id"], "ideas": ["rsi_trend200", "time_stop", "atr_stops"]})
        assert r.status_code == 200, r.text
        bot = r.json()["bot"]
        assert bot["params"]["trend_ema"] == 200 and bot["max_hold_bars"] == 20 and bot["sl_pips"] != 20
        assert set(c.get(f"/api/ideas/applied?bot_id={b['id']}", headers=H).json()) == {"rsi_trend200", "time_stop", "atr_stops"}

        # remove two of the three: only their fields go back
        r = c.post("/api/ideas/remove", headers=H, json={"bot_id": b["id"], "ideas": ["rsi_trend200", "atr_stops"]})
        assert r.status_code == 200, r.text
        bot = r.json()["bot"]
        assert bot["params"].get("trend_ema", 0) == 0 and bot["sl_pips"] == 20 and bot["max_hold_bars"] == 20
        assert r.json()["applied"] == ["time_stop"]

        # the removal is logged and can itself be undone
        rec = r.json()["rec"]
        assert rec["status"] == "applied" and rec["kind"] == "removed"
        u = c.post(f"/api/recommendations/{rec['id']}/revert", headers=H)
        assert u.status_code == 200, u.text
        assert c.get("/api/bots", headers=H).json()[0]["params"]["trend_ema"] == 200
        assert set(c.get(f"/api/ideas/applied?bot_id={b['id']}", headers=H).json()) == {"rsi_trend200", "time_stop", "atr_stops"}

        # removing the last idea marks the original entry as undone
        c.post("/api/ideas/remove", headers=H, json={"bot_id": b["id"], "ideas": ["time_stop"]})
        assert c.get("/api/bots", headers=H).json()[0]["max_hold_bars"] is None
        assert c.post("/api/ideas/remove", headers=H, json={"bot_id": b["id"], "ideas": ["time_stop"]}).status_code == 400
    get_settings.cache_clear()


def test_chat_endpoints_without_key(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("ADVISOR_HOURS", "0")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import json
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    H = {"X-API-Key": "k"}
    with TestClient(main.app) as c:
        st = c.get("/api/chat/status", headers=H).json()
        assert st["configured"] is False and st["enabled"] is False          # off by default
        assert c.post("/api/chat", headers=H, json={"message": "hi"}).status_code == 403
        assert c.put("/api/settings", headers=H, json={"assistant_enabled": True}).json()["assistant_enabled"] is True
        assert json.loads((tmp_path / "app_settings.json").read_text())["assistant_enabled"] is True
        assert c.get("/api/chat/status", headers=H).json()["enabled"] is True
        assert c.get("/settings").status_code == 200
        r = c.post("/api/chat", headers=H, json={"message": "How are my bots doing?", "history": []})
        events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
        assert events and events[-1]["type"] == "error" and "ANTHROPIC_API_KEY" in events[-1]["text"]
        assert c.post("/api/chat", headers=H, json={"message": ""}).status_code == 422
        # engine log clear
        assert c.post("/api/events/clear", headers=H).status_code == 200
        ev = c.get("/api/events", headers=H).json()
        assert len(ev) == 1 and "cleared" in ev[0]["message"]
    get_settings.cache_clear()


def test_closed_trade_chart(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("ADVISOR_HOURS", "0")
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    from app.models import Side
    H = {"X-API-Key": "k"}
    with TestClient(main.app) as c:
        r = main.broker.market_order("EURUSD", Side.BUY, 0.1, None, None, 0)
        pos = main.broker.positions()[0]
        main.broker.close_position(pos)
        t = c.get("/api/history", headers=H).json()["trades"][0]
        d = c.get(f"/api/history/{t['position_id']}/chart", headers=H,
                  params={"close_time": t["close_time"], "timeframe": "M5"}).json()
        assert d["mode"] == "closed" and d["timeframe"] == "M5" and d["times"]
        assert d["position"]["open_price"] == t["open_price"] and d["closed"]["close_price"] == t["close_price"]
        assert 0 <= d["closed"]["exit_index"] < len(d["times"])
        assert c.get("/api/history/999999/chart", headers=H).status_code == 404
    get_settings.cache_clear()
