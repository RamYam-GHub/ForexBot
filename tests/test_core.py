import os

import numpy as np
import pandas as pd
import pytest

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.brokers.paper_broker import PaperBroker
from app.config import Settings
from app.engine import TradingEngine
from app.models import BotSettings, Side
from app.risk import lots_for_risk
from app.storage import BotStore
from app.strategies import create_strategy, list_strategies
from app.strategies.base import Strategy
from app.trailing import compute_trailing_sl


def test_strategies_registered():
    names = {s["name"] for s in list_strategies()}
    assert {"sma_cross", "rsi_reversion"} <= names


def test_sma_cross_signals_on_cross_only():
    import numpy as np
    close = list(np.linspace(1.10, 1.00, 15)) + list(np.linspace(1.00, 1.10, 20)) + list(np.linspace(1.10, 1.00, 20))
    df = pd.DataFrame({"open": close, "high": close, "low": close, "close": close})
    s = create_strategy("sma_cross", {"fast": 2, "slow": 5}).generate_signals(df)
    assert set(s.unique()) <= {-1, 0, 1}
    assert (s == 1).sum() == 1 and (s == -1).sum() == 1
    assert s.idxmax() < s.idxmin()  # buy cross happens before sell cross


def test_trailing_only_moves_in_profit_direction():
    pip = 0.0001
    # not yet activated
    assert compute_trailing_sl(Side.BUY, 1.1000, 1.1005, 1.0980, 15 * pip, 10 * pip, pip) is None
    # activated -> SL to price - 15 pips
    assert compute_trailing_sl(Side.BUY, 1.1000, 1.1020, 1.0980, 15 * pip, 10 * pip, pip) == pytest.approx(1.1005)
    # never moves backwards
    assert compute_trailing_sl(Side.BUY, 1.1000, 1.1015, 1.1005, 15 * pip, 10 * pip, pip) is None
    # sell side
    assert compute_trailing_sl(Side.SELL, 1.1000, 1.0980, 1.1020, 15 * pip, 10 * pip, pip) == pytest.approx(1.0995)


def test_lots_for_risk():
    info = PaperBroker().symbol_info("EURUSD")
    # 1% of 10k = $100 risk, 20 pips * $10/pip/lot -> 0.5 lots
    assert lots_for_risk(10_000, 1.0, 20, info) == pytest.approx(0.5)


def test_backtest_runs_and_respects_stops():
    df = synthetic_bars(3000)
    res = run_backtest(df, create_strategy("sma_cross"), BacktestConfig(sl_pips=20, tp_pips=40, trail_pips=None))
    assert res["stats"]["trades"] > 10
    for t in res["trades"]:
        if t["reason"] == "tp":
            assert t["pips"] == pytest.approx(40, abs=0.2)
        if t["reason"] == "sl":
            assert t["pips"] <= -19.8  # can be worse on gaps, never better


class AlwaysBuy(Strategy):
    name = "always_buy_test"
    default_params = {}

    @property
    def min_bars(self):
        return 5

    def generate_signals(self, df):
        return pd.Series(1, index=df.index)


def test_engine_opens_trade_with_sl_tp_and_trails(tmp_path, monkeypatch):
    from app.strategies import base
    monkeypatch.setitem(base._REGISTRY, "always_buy_test", AlwaysBuy)
    broker = PaperBroker()
    settings = Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5)
    store = BotStore(tmp_path / "bots.json")
    bot = store.create(BotSettings(strategy="always_buy_test", sl_pips=20, tp_pips=40, trail_pips=5,
                                   trail_activation_pips=0, trail_step_pips=0))
    bot = store.set_enabled(bot.id, True)
    engine = TradingEngine(broker, store, settings)

    engine.tick()                                   # first look: records bar, no trade
    assert broker.positions() == []
    engine._last_bar[bot.id] = pd.Timestamp(0, tz="UTC")  # simulate a new bar closing
    engine.tick()
    [p] = broker.positions(magic=bot.magic)
    assert p.side == Side.BUY and p.sl < p.open_price < p.tp

    # push price up 10 pips -> trailing should lift SL above the original
    original_sl = p.sl
    broker._last_price["EURUSD"] = p.open_price + 0.0010
    engine.manage_trailing(store.get(bot.id), broker.symbol_info("EURUSD"))
    [p2] = broker.positions(magic=bot.magic)
    assert p2.sl > original_sl

    assert engine.kill_switch() == 1
    assert broker.positions() == [] and not store.get(bot.id).enabled


def test_api_smoke(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")  # never send real messages from tests
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        assert c.get("/api/status").status_code == 401
        h = {"X-API-Key": "k"}
        assert c.get("/api/status", headers=h).json()["broker"] == "paper"
        bot = c.post("/api/bots", headers=h, json={"name": "t", "strategy": "sma_cross"}).json()
        assert c.post(f"/api/bots/{bot['id']}/start", headers=h).json()["enabled"] is True
        assert c.post("/api/bots", headers=h, json={"strategy": "nope"}).status_code == 400
        assert c.get("/api/history?days=7", headers=h).json()["summary"]["trades"] == 0
        assert c.get("/history").status_code == 200
        assert c.post("/api/telegram/test", headers=h).status_code == 400  # not configured in tests
        bt = c.post("/api/backtest", headers=h, json={"strategy": "rsi_reversion", "bars": 2000}).json()
        assert "stats" in bt and bt["bars"] == 2000
    get_settings.cache_clear()


class FakeNotifier:
    enabled = True

    def __init__(self):
        self.sent = []

    def send(self, text, dedupe_key=None, dedupe_seconds=900):
        self.sent.append(text)

    def send_now(self, text):
        self.sent.append(text)
        return True, "ok"


def test_close_detection_history_and_alerts(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.history import build_history
    from app.strategies import base
    monkeypatch.setitem(base._REGISTRY, "always_buy_test", AlwaysBuy)
    broker, note = PaperBroker(), FakeNotifier()
    settings = Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5)
    store = BotStore(tmp_path / "bots.json")
    bot = store.set_enabled(store.create(BotSettings(name="B<1>", strategy="always_buy_test", trail_pips=None)).id, True)
    engine = TradingEngine(broker, store, settings, note)

    engine.tick()
    engine._last_bar[bot.id] = pd.Timestamp(0, tz="UTC")
    engine.tick()                                           # opens a trade
    assert any("BUY" in m and "B&lt;1&gt;" in m for m in note.sent)   # HTML-escaped bot name

    [p] = broker.positions(magic=bot.magic)
    broker._last_price["EURUSD"] = p.tp + 0.0005            # jump through TP
    broker.get_tick("EURUSD")                               # paper broker hits TP
    engine.track_closures()
    assert any("Closed BUY" in m and "(TP)" in m for m in note.sent)

    # a manual trade (magic 0) shows up as "Manual / other"
    from app.models import Side as S
    r = broker.market_order("EURUSD", S.SELL, 0.1, None, None, magic=0)
    broker.close_position(broker.positions(magic=0)[0])

    since = datetime.now(timezone.utc) - timedelta(days=1)
    h = build_history(broker, store.list(), since)
    assert h["summary"]["trades"] == 2
    [t_bot] = [t for t in h["trades"] if t["bot_id"] == bot.id]
    assert t_bot["reason"] == "tp" and t_bot["pips"] > 0 and t_bot["profit"] > 0
    assert build_history(broker, store.list(), since, bot_id="manual")["summary"]["trades"] == 1
    assert build_history(broker, store.list(), since, bot_id=bot.id)["summary"]["trades"] == 1
    assert {b["bot_name"] for b in h["by_bot"]} == {"B<1>", "Manual / other"}


def test_notifier_disabled_and_dedupe():
    from app.notifier import TelegramNotifier
    off = TelegramNotifier("", "")
    assert not off.enabled and off.send_now("x")[0] is False
    on = TelegramNotifier.__new__(TelegramNotifier)   # enabled, but without starting the network thread
    import queue
    on.enabled, on._recent, on._q = True, {}, queue.Queue()
    on.send("a", dedupe_key="k"); on.send("a", dedupe_key="k"); on.send("b")
    assert on._q.qsize() == 2


class FakeTG:
    enabled, chat_id = True, "555"

    def __init__(self):
        self.calls = []

    def api(self, method, payload, timeout=10):
        self.calls.append((method, payload))
        return True, {}

    def send(self, *a, **k):
        pass

    def texts(self):
        return [p["text"] for m, p in self.calls if m == "sendMessage"]


def _msg(text, chat=555, user=1):
    return {"update_id": 1, "message": {"text": text, "chat": {"id": chat}, "from": {"id": user}}}


@pytest.fixture
def cmd_env(tmp_path):
    from app.telegram_commands import TelegramCommandHandler
    broker = PaperBroker()
    store = BotStore(tmp_path / "bots.json")
    a = store.set_enabled(store.create(BotSettings(name="EURUSD SMA")).id, True)
    b = store.set_enabled(store.create(BotSettings(name="GBP RSI", symbol="GBPUSD")).id, True)
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    tg = FakeTG()
    return TelegramCommandHandler(tg, engine, store, broker), tg, broker, store, a, b


def test_cmd_unauthorized_ignored(cmd_env):
    h, tg, broker, store, a, b = cmd_env
    h.handle_update(_msg("/kill confirm", chat=999))
    h.handle_update(_msg("/stop"))  # right chat...
    assert tg.texts()  # ...answered
    h2_calls = len(tg.calls)
    h.allowed_user_ids = {42}
    h.handle_update(_msg("/status", user=7))  # right chat, wrong user
    assert len(tg.calls) == h2_calls


def test_cmd_status(cmd_env):
    h, tg, broker, store, a, b = cmd_env
    broker.market_order("EURUSD", Side.BUY, 0.1, None, None, magic=a.magic)
    h.handle_update(_msg("/status@MyForexBot"))
    txt = tg.texts()[-1]
    assert "Equity" in txt and "2/2 running" in txt and "Open positions</b> (1)" in txt and "EURUSD SMA" in txt


def test_cmd_stop_one_and_all(cmd_env):
    h, tg, broker, store, a, b = cmd_env
    broker.market_order("EURUSD", Side.BUY, 0.1, None, None, magic=a.magic)
    h.handle_update(_msg("/stop gbp"))                       # prefix match, case-insensitive
    assert not store.get(b.id).enabled and store.get(a.id).enabled
    h.handle_update(_msg("/stop nosuchbot"))
    assert "No bot matches" in tg.texts()[-1]
    h.handle_update(_msg("/stop"))
    assert not store.get(a.id).enabled
    assert len(broker.positions()) == 1                       # /stop does NOT close positions
    h.handle_update(_msg("/stop"))
    assert "No running bots" in tg.texts()[-1]


def test_cmd_kill_requires_confirmation(cmd_env):
    h, tg, broker, store, a, b = cmd_env
    broker.market_order("EURUSD", Side.BUY, 0.1, None, None, magic=a.magic)
    broker.market_order("EURUSD", Side.SELL, 0.1, None, None, magic=0)    # manual trade: must survive
    h.handle_update(_msg("/kill"))
    assert len(broker.positions()) == 2                                  # nothing happened yet
    markup = tg.calls[-1][1]["reply_markup"]["inline_keyboard"][0]
    yes, no = markup[0]["callback_data"], markup[1]["callback_data"]

    cb = lambda data, chat=555: {"update_id": 2, "callback_query": {
        "id": "q", "data": data, "from": {"id": 1}, "message": {"message_id": 9, "chat": {"id": chat}}}}
    h.handle_update(cb(yes, chat=999))                                    # wrong chat: ignored
    assert len(broker.positions()) == 2
    h.handle_update(cb(no))                                               # cancel consumes the nonce
    h.handle_update(cb(yes))
    assert len(broker.positions()) == 2 and "expired" in tg.texts()[-1]

    h.handle_update(_msg("/kill"))
    yes = tg.calls[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    h.handle_update(cb(yes))
    assert [p.magic for p in broker.positions()] == [0]                   # only the manual trade left
    assert not any(bot.enabled for bot in store.list())

    h.handle_update(cb(yes))                                              # double-press does nothing
    assert "expired" in tg.texts()[-1]


def test_stopped_bot_keeps_trailing(cmd_env):
    h, tg, broker, store, a, b = cmd_env
    bot = store.update(a.id, BotSettings(name="EURUSD SMA", trail_pips=5, trail_activation_pips=0, trail_step_pips=0))
    h.engine.stop_bots([a.id])
    broker.market_order("EURUSD", Side.BUY, 0.1, 1.0, None, magic=a.magic)
    broker._last_price["EURUSD"] = broker.positions()[0].open_price + 0.0020
    h.engine.tick()
    assert broker.positions()[0].sl > 1.0


def test_strategy_param_validation_and_metadata():
    with pytest.raises(ValueError):
        create_strategy("sma_cross", {"fast": 50, "slow": 20})
    with pytest.raises(ValueError):
        create_strategy("rsi_reversion", {"oversold": 70, "overbought": 30})
    for s in list_strategies():
        if s["name"] in ("sma_cross", "rsi_reversion"):
            assert s["rules"] and s["notes"] and set(s["param_info"]) == set(s["default_params"])


def test_strategy_indicators_and_state():
    df = synthetic_bars(400)
    for name in ("sma_cross", "rsi_reversion"):
        params = {"trend_ema": 50} if name == "rsi_reversion" else {}
        s = create_strategy(name, params)
        ind = s.indicators(df)
        assert ind["overlays"] or ind["panels"]
        assert all(len(v) == len(df) for v in ind["overlays"].values())
        assert s.explain_state(df, 0.0001)


def test_max_positions_counts_both_directions(tmp_path, monkeypatch):
    from app.strategies import base

    class AlwaysSell(AlwaysBuy):
        name = "always_sell_test"

        def generate_signals(self, df):
            return pd.Series(-1, index=df.index)

    monkeypatch.setitem(base._REGISTRY, "always_sell_test", AlwaysSell)
    broker = PaperBroker()
    store = BotStore(tmp_path / "bots.json")
    settings = Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 10)
    engine = TradingEngine(broker, store, settings, FakeNotifier())

    for n, expected in ((1, 1), (2, 2)):
        for p in broker.positions():
            broker.close_position(p)
        bot = store.create(BotSettings(strategy="always_sell_test", close_on_opposite=False, max_positions=n))
        broker.market_order("EURUSD", Side.BUY, 0.01, None, None, magic=bot.magic)  # existing BUY
        engine._last_bar[bot.id] = pd.Timestamp(0, tz="UTC")
        engine.process_bot(bot)
        mine = broker.positions(magic=bot.magic)
        assert len(mine) == expected  # max 1: SELL skipped; max 2: hedge opened
        store.delete(bot.id)

    bot = store.create(BotSettings(strategy="always_sell_test", close_on_opposite=True, max_positions=1))
    broker.market_order("EURUSD", Side.BUY, 0.01, None, None, magic=bot.magic)
    engine._last_bar[bot.id] = pd.Timestamp(0, tz="UTC")
    engine.process_bot(bot)
    assert [p.side for p in broker.positions(magic=bot.magic)] == [Side.SELL]  # reversed


def test_quote_and_preview_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    h = {"X-API-Key": "k"}
    with TestClient(main.app) as c:
        q = c.get("/api/quote/EURUSD", headers=h).json()
        assert q["ask"] > q["bid"] and q["pip"] == pytest.approx(0.0001) and q["pip_value_per_lot"] == 10
        pv = c.post("/api/strategies/preview", headers=h,
                    json={"strategy": "rsi_reversion", "params": {"trend_ema": 100}, "symbol": "EURUSD",
                          "timeframe": "M15", "bars": 120}).json()
        assert len(pv["close"]) == 120 and "RSI 14" in pv["panels"] and "EMA 100" in pv["overlays"]
        assert pv["state"] and pv["next_evaluation"] > pv["last_closed_bar"]
        bad = c.post("/api/strategies/preview", headers=h, json={"strategy": "sma_cross", "params": {"fast": 60, "slow": 20}})
        assert bad.status_code == 400
        s = c.get("/api/strategies", headers=h).json()
        assert all("rules" in x and "param_info" in x for x in s)
        assert c.get("/static/strategy_guide.js").status_code == 200
    get_settings.cache_clear()


def test_stops_respect_spread_on_wide_spread_symbols(tmp_path):
    broker = PaperBroker(spread_pips=29)                       # gold-like: 29-pip spread
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    info = broker.symbol_info("XAUUSD")
    bot = store.create(BotSettings(symbol="XAUUSD", sl_pips=20, tp_pips=40))
    engine.open_trade(bot, Side.SELL, info)
    [p] = broker.positions(magic=bot.magic)
    ask = p.open_price + 29 * info.pip
    assert p.sl > ask                                          # SL above the ASK, not inside the spread
    assert any("SL/TP widened" in e["message"] for e in engine.events)
    # normal settings are left untouched
    bot2 = store.create(BotSettings(symbol="XAUUSD", sl_pips=400, tp_pips=800))
    engine.open_trade(bot2, Side.BUY, info)
    [p2] = broker.positions(magic=bot2.magic)
    assert p2.sl == pytest.approx(p2.open_price - 4.00) and p2.tp == pytest.approx(p2.open_price + 8.00)


def test_backtest_symbol_case_live_spread_and_readable_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    h = {"X-API-Key": "k"}
    with TestClient(main.app) as c:
        r = c.post("/api/backtest", headers=h, json={"strategy": "rsi_reversion", "symbol": "xauusd", "timeframe": "M1",
                                                     "bars": 1500, "sl_pips": 400, "tp_pips": 800, "trail_pips": 300})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["symbol"] == "XAUUSD" and j["pip"] == pytest.approx(0.01) and j["spread_pips"] > 0
        assert j["stats"]["trades"] > 0

        def boom(*a, **k):
            raise RuntimeError("Symbol 'FOO' not found in MT5")
        monkeypatch.setattr(main.broker, "symbol_info", boom)
        r = c.post("/api/backtest", headers=h, json={"strategy": "sma_cross", "symbol": "FOO"})
        assert r.status_code == 400 and "not found" in r.json()["detail"]
    get_settings.cache_clear()


# ---------------------------------------------------------------- session_fib_breakout
def test_mt5_server_time_converter():
    from app.brokers.mt5_broker import server_time_converter
    conv = server_time_converter("ny+7")
    naive = pd.DatetimeIndex(["2026-12-01 16:57:02", "2026-07-01 12:00:00"])
    utc = conv(naive)
    assert str(utc[0]) == "2026-12-01 14:57:02+00:00"   # winter: server = UTC+2
    assert str(utc[1]) == "2026-07-01 09:00:00+00:00"   # summer: server = UTC+3
    assert str(server_time_converter("+03:00")(naive)[0]) == "2026-12-01 13:57:02+00:00"


def _session_df(b_bars, start="2026-11-30 20:00", a_hi=110.0, a_lo=100.0):
    """M1 bars (UTC). Session 1 05:30 IST = 00:00 UTC: candle A 00:00-01:00, candle B 01:00-02:00.
    b_bars: {minute offset into B: (open, high, low, close)}"""
    idx = pd.date_range(start, "2026-12-01 02:59", freq="1min", tz="UTC")
    o = np.full(len(idx), 105.0); h = o + 0.5; l = o - 0.5; c = o.copy()
    df = pd.DataFrame({"open": o, "high": h, "low": l, "close": c}, index=idx)
    a0 = pd.Timestamp("2026-12-01 00:00", tz="UTC")
    df.loc[a0 + pd.Timedelta(minutes=10), "high"] = a_hi
    df.loc[a0 + pd.Timedelta(minutes=40), "low"] = a_lo
    for m, (bo, bh, bl, bc) in b_bars.items():
        df.loc[a0 + pd.Timedelta(minutes=60 + m), ["open", "high", "low", "close"]] = [bo, bh, bl, bc]
    return df


def test_session_fib_breakout_buy_levels():
    s = create_strategy("session_fib_breakout", {"sessions": "05:30"})
    df = _session_df({20: (109.0, 110.5, 108.8, 110.2)})
    o = s.generate_orders(df)
    hits = o[o.signal != 0]
    assert len(hits) == 1
    t, row = hits.index[0], hits.iloc[0]
    assert t == pd.Timestamp("2026-12-01 01:20", tz="UTC") and row.signal == 1
    assert row.level == 110 and row.sl == 105 and row.tp == 115 and row.max_entry == 112.5
    assert s.explain_state(df.loc[:"2026-12-01 01:30"], 0.01)


def test_session_fib_breakout_sell_tie_partial_and_one_per_day():
    s = create_strategy("session_fib_breakout", {"sessions": "05:30"})
    # both edges in one minute, opened above the midpoint -> SELL
    o = s.generate_orders(_session_df({5: (106.0, 110.2, 99.5, 101.0)}))
    row = o[o.signal != 0].iloc[0]
    assert row.signal == -1 and row.sl == 105 and row.tp == 95 and row.level == 100
    # data that starts in the middle of candle A -> range incomplete -> no trade
    partial = _session_df({20: (109.0, 110.5, 108.8, 110.2)}, start="2026-12-01 00:30")
    assert (s.generate_orders(partial).signal == 0).all()
    # second session (06:30 IST = 01:00 UTC) also breaks out, but one_trade_per_day keeps only the first
    df = _session_df({20: (109.0, 110.5, 108.8, 110.2)})
    df.loc["2026-12-01 02:30", ["high"]] = 130.0
    two = create_strategy("session_fib_breakout", {"sessions": "05:30,06:30"})
    assert (two.generate_orders(df).signal != 0).sum() == 2
    one = create_strategy("session_fib_breakout", {"sessions": "05:30,06:30", "one_trade_per_day": True})
    assert (one.generate_orders(df).signal != 0).sum() == 1


def test_session_fib_breakout_param_validation():
    for bad in ({"sessions": "25:00"}, {"sessions": "23:30"}, {"timezone": "Mars/Base"}, {"sl_level": 1.2}, {"sessions": ""}):
        with pytest.raises(ValueError):
            create_strategy("session_fib_breakout", bad)
    from app.strategies import check_timeframe
    with pytest.raises(ValueError):
        check_timeframe("session_fib_breakout", "M15")
    check_timeframe("session_fib_breakout", "M1")


def test_engine_uses_strategy_levels_and_skips_runaway(tmp_path):
    broker = PaperBroker(spread_pips=0.0)
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    info = broker.symbol_info("EURUSD")
    bot = store.create(BotSettings(sl_pips=20, tp_pips=40, trail_pips=None))
    px = broker.get_tick("EURUSD").ask
    lv = pd.Series({"signal": 1, "sl": px - 0.0030, "tp": px + 0.0030, "max_entry": px + 0.0010})
    broker._last_price["EURUSD"] = px
    engine.open_trade(bot, Side.BUY, info, lv)
    [p] = broker.positions(magic=bot.magic)
    assert p.sl == pytest.approx(round(px - 0.0030, 5)) and p.tp == pytest.approx(round(px + 0.0030, 5))
    broker.close_position(p)
    # price ran 20 pips beyond the allowed entry -> skipped
    broker._last_price["EURUSD"] = px + 0.0030
    engine.open_trade(bot, Side.BUY, info, lv)
    assert broker.positions(magic=bot.magic) == []
    assert any("skipped" in e["message"] for e in engine.events)


def test_backtest_with_strategy_levels():
    s = create_strategy("session_fib_breakout", {"sessions": "05:30"})
    df = _session_df({20: (109.0, 110.5, 108.8, 110.2), 21: (110.2, 111.0, 110.0, 110.8)})
    df.loc["2026-12-01 01:22":"2026-12-01 02:59", ["open", "high", "low", "close"]] = [111.0, 111.5, 110.5, 111.0]
    df.loc["2026-12-01 01:40", ["high"]] = 115.5                # rally to the 1.5 target
    res = run_backtest(df, s, BacktestConfig(spread_pips=0, pip=0.01, pip_value_per_lot=1, lots=1, trail_pips=None))
    [t] = res["trades"]
    assert t["side"] == "buy" and t["reason"] == "tp" and t["entry"] == pytest.approx(110.2) and t["exit"] == 115
    assert res["stats"]["signals_skipped"] == 0


def test_api_rejects_wrong_timeframe_for_m1_strategy(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    h = {"X-API-Key": "k"}
    with TestClient(main.app) as c:
        bad = c.post("/api/bots", headers=h, json={"strategy": "session_fib_breakout", "timeframe": "M15"})
        assert bad.status_code == 400 and "M1" in bad.json()["detail"]
        ok = c.post("/api/bots", headers=h, json={"strategy": "session_fib_breakout", "timeframe": "M1", "symbol": "XAUUSD"})
        assert ok.status_code == 200
        bt = c.post("/api/backtest", headers=h, json={"strategy": "session_fib_breakout", "symbol": "XAUUSD",
                                                      "timeframe": "M1", "bars": 4000})
        assert bt.status_code == 200 and "signals_skipped" in bt.json()["stats"]
        pv = c.post("/api/strategies/preview", headers=h, json={"strategy": "session_fib_breakout",
                                                                "symbol": "XAUUSD", "timeframe": "M1"})
        assert pv.status_code == 200 and "SL 0.5 (mid)" in pv.json()["overlays"]
    get_settings.cache_clear()


# ---------------- candle_chase + stops in dollars (stop_mode = "money")
class _NoNoise:
    @staticmethod
    def normal(*a, **k):
        return 0.0


def test_candle_chase_signals_and_metadata():
    idx = pd.date_range("2026-12-01", periods=4, freq="1min", tz="UTC")
    df = pd.DataFrame({"open": [1.0, 1.2, 1.1, 1.1], "high": [1.3] * 4, "low": [0.9] * 4,
                       "close": [1.1, 1.1, 1.1, 1.0]}, index=idx)
    s = create_strategy("candle_chase")
    assert list(s.generate_signals(df)) == [1, -1, 0, -1]          # bullish, bearish, doji, bearish
    meta = next(x for x in list_strategies() if x["name"] == "candle_chase")
    d = meta["bot_defaults"]
    assert meta["timeframes"] == ["M1", "M5", "M15"] and meta["exit_at_bar_close"]
    assert (d["lots"], d["stop_mode"], d["sl_money"], d["trail_start_money"], d["trail_lock_money"],
            d["trail_step_money"]) == (0.1, "money", 5, 7, 5, 2)
    BotSettings(strategy="candle_chase", **d)                        # the defaults are valid bot settings


def test_resolve_stops_money_to_pips():
    from app.models import resolve_stops
    s = BotSettings(lots=0.1, risk_percent=1, stop_mode="money", sl_money=5, tp_money=12,
                    trail_start_money=7, trail_lock_money=5, trail_step_money=2)
    r = resolve_stops(s, pip_value_per_lot=10.0)                     # 0.1 lot x $10 = $1 per pip
    assert (r.sl_pips, r.tp_pips, r.trail_pips, r.trail_activation_pips, r.trail_step_pips) == (5, 12, 2, 7, 2)
    assert r.risk_percent is None
    assert resolve_stops(s, 10.0, lots=1.0).sl_pips == 0.5
    p = BotSettings(sl_pips=20)
    assert resolve_stops(p, 10.0) is p                                # pip mode untouched
    with pytest.raises(ValueError):
        BotSettings(stop_mode="money", trail_start_money=7, trail_lock_money=7)
    # the trailing rule in $: +$7 locks $5, then every $2 moves it $2
    e, pip = 1.10000, 0.0001
    f = lambda price, sl: compute_trailing_sl(Side.BUY, e, price, sl, r.trail_pips * pip,  # noqa: E731
                                              r.trail_activation_pips * pip, r.trail_step_pips * pip)
    sl0 = e - 5 * pip
    assert f(e + 6.9 * pip, sl0) is None
    sl1 = f(e + 7.01 * pip, sl0)
    assert sl1 == pytest.approx(e + 5.01 * pip)
    assert f(e + 8.9 * pip, sl1) is None
    assert f(e + 9.01 * pip, sl1) == pytest.approx(e + 7.01 * pip)


def test_engine_money_stops_trailing_and_exit_at_close(tmp_path):
    from datetime import timedelta
    broker = PaperBroker(spread_pips=0.0)
    broker.get_tick("EURUSD")                                     # build the price series first
    broker._rng = _NoNoise()
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    info = broker.symbol_info("EURUSD")
    d = create_strategy("candle_chase").bot_defaults
    bot = store.create(BotSettings(strategy="candle_chase", symbol="EURUSD", **d))
    from app.models import resolve_stops
    rbot = resolve_stops(bot, info.pip_value_per_lot)
    strat = create_strategy("candle_chase")
    px = broker.get_tick("EURUSD").ask
    engine.open_trade(rbot, Side.BUY, info)
    [p] = broker.positions(magic=bot.magic)
    assert p.volume == 0.1 and p.tp is None
    assert p.sl == pytest.approx(round(px - 5 * info.pip, 5))     # $5 at 0.1 lot = 5 pips on EURUSD

    broker._last_price["EURUSD"] = px + 7.2 * info.pip            # +$7.20 -> SL $2 behind = locks $5.20
    engine.manage_trailing(rbot, info)
    [p] = broker.positions(magic=bot.magic)
    assert p.sl == pytest.approx(round(px + 5.2 * info.pip, 5))

    engine.manage_exits(rbot, info, strat)                        # same candle: stays open
    assert len(broker.positions(magic=bot.magic)) == 1
    p.open_time -= timedelta(minutes=2)                           # its candle has closed
    engine.manage_exits(rbot, info, strat)
    assert broker.positions(magic=bot.magic) == []
    assert any("Candle closed" in e["message"] for e in engine.events)


def test_backtest_money_stops_and_exit_in_entry_candle():
    df = synthetic_bars(3000, freq="1min")
    cfg = BacktestConfig(spread_pips=0.5, pip_value_per_lot=10.0, lots=0.1, stop_mode="money", sl_money=5,
                         tp_money=None, trail_start_money=7, trail_lock_money=5, trail_step_money=2)
    trades = run_backtest(df, create_strategy("candle_chase"), cfg)["trades"]
    assert len(trades) > 1000
    assert all(t["entry_time"] == t["exit_time"] for t in trades)
    assert {t["reason"] for t in trades} <= {"sl", "trail", "candle close", "end"}
    assert min(t["profit"] for t in trades) >= -5.01               # never more than the $5 stop
    assert all(t["profit"] >= 4.99 for t in trades if t["reason"] == "trail")
    # $ stops work for any strategy: $20 SL at 0.1 lot = 20 pips
    res = run_backtest(synthetic_bars(), create_strategy("sma_cross"),
                       BacktestConfig(pip_value_per_lot=10.0, lots=0.1, stop_mode="money", sl_money=20, tp_money=40))
    assert all(t["pips"] >= -20.01 - 0 for t in res["trades"] if t["reason"] == "sl")


def test_legacy_candle_chase_params_are_upgraded():
    old = {"strategy": "candle_chase", "timeframe": "M1", "lots": 0.1, "sl_pips": 20,
           "params": {"sl_usd": 5, "trail_start_usd": 7, "trail_lock_usd": 5, "trail_step_usd": 2}}
    s = BotSettings(**old)
    assert s.params == {} and s.stop_mode == "money"
    assert (s.sl_money, s.tp_money, s.trail_start_money, s.trail_lock_money, s.trail_step_money) == (5, None, 7, 5, 2)
    create_strategy(s.strategy, s.params)
    # a form already in $ mode keeps its own $ values; only the stale params are dropped
    f = BotSettings(**{**old, "stop_mode": "money", "sl_money": 9})
    assert f.params == {} and f.sl_money == 9


def test_worker_limits_endpoint_changes_engine_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BROKER", "paper")
    monkeypatch.setenv("API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    from app.config import get_settings
    get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        h = {"X-API-Key": "k"}
        assert c.put("/api/limits", json={"max_open_positions": 2}).status_code == 401
        assert c.put("/api/limits", headers=h, json={"max_open_positions": 2}).json() == {"max_open_positions": 2}
        assert main.engine.max_open_positions == 2
        assert c.put("/api/limits", headers=h, json={"max_open_positions": 0}).status_code == 422
    get_settings.cache_clear()


def test_engine_close_reason_replaces_generic_expert(tmp_path):
    from datetime import timedelta
    broker = PaperBroker(spread_pips=0.0)
    store = BotStore(tmp_path / "bots.json")
    notes = FakeNotifier()
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), notes)
    info = broker.symbol_info("EURUSD")
    bot = store.create(BotSettings(strategy="candle_chase", **create_strategy("candle_chase").bot_defaults))
    rbot = __import__("app.models", fromlist=["resolve_stops"]).resolve_stops(bot, info.pip_value_per_lot)
    engine.track_closures()                                       # snapshot
    engine.open_trade(rbot, Side.BUY, info)
    engine.track_closures()
    [p] = broker.positions(magic=bot.magic)
    p.open_time -= timedelta(minutes=2)
    engine.manage_exits(rbot, info, create_strategy("candle_chase"))
    engine.track_closures()
    [t] = [t for t in broker.history(p.open_time - timedelta(minutes=1)) if t.position_id == p.ticket]
    assert t.reason == "candle close"
    assert any("CANDLE CLOSE" in m for m in notes.sent)
    # survives a restart (kept in DATA_DIR), and a manual close of another trade is not relabelled
    engine2 = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), notes)
    assert engine2.close_reasons.get(p.ticket) == "candle close"
    broker.market_order("EURUSD", Side.SELL, 0.1, None, None, 0)
    [m] = broker.positions(magic=0)
    broker.close_position(m)
    assert next(t for t in broker.history(m.open_time - timedelta(minutes=1)) if t.position_id == m.ticket).reason == "manual"


def test_engine_wakes_right_after_candle_close(tmp_path):
    broker = PaperBroker()
    store = BotStore(tmp_path / "bots.json")
    from dataclasses import replace
    settings = replace(Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), poll_seconds=5)
    engine = TradingEngine(broker, store, settings, FakeNotifier())
    assert engine.next_wait(1_000_020.0) == 5                      # no running bots: regular poll
    m1 = store.set_enabled(store.create(BotSettings(strategy="candle_chase", timeframe="M1")).id, True)
    t = 60 * 100_000                                                 # a minute boundary
    engine._last_bar[m1.id] = pd.Timestamp(t - 60, unit="s", tz="UTC")   # has seen the candle closing at t
    assert engine.next_wait(t + 57.0) == pytest.approx(3.15)        # wakes 0.15 s after the next close, not 5 s
    assert engine.next_wait(t + 20.0) == 5                          # mid-candle: regular poll
    # just after the next close, new candle not in yet -> fast re-checks; once seen -> back to normal
    assert engine.next_wait(t + 60.2) == 0.5
    engine._last_bar[m1.id] = pd.Timestamp(t, unit="s", tz="UTC")
    assert engine.next_wait(t + 60.4) == 5
    assert engine.next_wait(t + 66.5) == 5                          # gave up fast checks after the window
