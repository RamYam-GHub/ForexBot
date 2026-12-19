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
    assert "sma_cross" in names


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
        bt = c.post("/api/backtest", headers=h, json={"strategy": "sma_cross", "bars": 2000}).json()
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
    for s in list_strategies():
        if s["name"] == "sma_cross":
            assert s["rules"] and s["notes"] and set(s["param_info"]) == set(s["default_params"])


def test_strategy_indicators_and_state():
    df = synthetic_bars(400)
    for name in ("sma_cross",):
        params = {"trend_ema": 50}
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
                    json={"strategy": "sma_cross", "params": {"trend_ema": 100}, "symbol": "EURUSD",
                          "timeframe": "M15", "bars": 120}).json()
        assert len(pv["close"]) == 120 and "SMA 20" in pv["overlays"] and "EMA 100" in pv["overlays"]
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
        r = c.post("/api/backtest", headers=h, json={"strategy": "sma_cross", "symbol": "xauusd", "timeframe": "M1",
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


# ---------------------------------------------------------------- MT5 time + strategy price levels
def test_mt5_server_time_converter():
    from app.brokers.mt5_broker import server_time_converter
    conv = server_time_converter("ny+7")
    naive = pd.DatetimeIndex(["2026-12-01 16:57:02", "2026-07-01 12:00:00"])
    utc = conv(naive)
    assert str(utc[0]) == "2026-12-01 14:57:02+00:00"   # winter: server = UTC+2
    assert str(utc[1]) == "2026-07-01 09:00:00+00:00"   # summer: server = UTC+3
    assert str(server_time_converter("+03:00")(naive)[0]) == "2026-12-01 13:57:02+00:00"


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
    s = create_strategy("t_levels", {"every": 5, "sl_off": 2.0, "tp_off": 5.0})
    idx = pd.date_range("2026-12-01", periods=12, freq="1min", tz="UTC")
    df = pd.DataFrame({"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0}, index=idx)
    df.iloc[7, df.columns.get_loc("high")] = 105.5                 # rally to the target after the entry at bar 5
    res = run_backtest(df, s, BacktestConfig(spread_pips=0, pip=0.01, pip_value_per_lot=1, lots=1, trail_pips=None))
    t = res["trades"][0]
    assert t["side"] == "buy" and t["reason"] == "tp" and t["entry"] == pytest.approx(100.0) and t["exit"] == 105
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
        bad = c.post("/api/bots", headers=h, json={"strategy": "t_levels", "timeframe": "M15"})
        assert bad.status_code == 400 and "M1" in bad.json()["detail"]
        ok = c.post("/api/bots", headers=h, json={"strategy": "t_levels", "timeframe": "M1", "symbol": "XAUUSD"})
        assert ok.status_code == 200
        bt = c.post("/api/backtest", headers=h, json={"strategy": "t_levels", "symbol": "XAUUSD",
                                                      "timeframe": "M1", "bars": 4000})
        assert bt.status_code == 200 and "signals_skipped" in bt.json()["stats"]
        small = c.post("/api/backtest", headers=h, json={"strategy": "t_levels", "symbol": "XAUUSD", "timeframe": "M1",
                                                         "bars": 100}).json()
        assert small["bars"] == 100 + 10 + 2                        # the warm-up is loaded on top of the bars to test
        pv = c.post("/api/strategies/preview", headers=h, json={"strategy": "t_levels",
                                                                "symbol": "XAUUSD", "timeframe": "M1"})
        assert pv.status_code == 200 and "Level" in pv.json()["overlays"]
    get_settings.cache_clear()


# ---------------- exit at candle close (t_candle) + stops in dollars (stop_mode = "money")
class _NoNoise:
    @staticmethod
    def normal(*a, **k):
        return 0.0


def test_t_candle_signals_and_metadata():
    idx = pd.date_range("2026-12-01", periods=4, freq="1min", tz="UTC")
    df = pd.DataFrame({"open": [1.0, 1.2, 1.1, 1.1], "high": [1.3] * 4, "low": [0.9] * 4,
                       "close": [1.1, 1.1, 1.1, 1.0]}, index=idx)
    s = create_strategy("t_candle")
    assert list(s.generate_signals(df)) == [1, -1, 0, -1]          # bullish, bearish, doji, bearish
    meta = next(x for x in list_strategies() if x["name"] == "t_candle")
    d = meta["bot_defaults"]
    assert meta["timeframes"] == ["M1", "M5", "M15"] and meta["exit_at_bar_close"]
    assert (d["lots"], d["stop_mode"], d["sl_money"], d["trail_start_money"], d["trail_lock_money"],
            d["trail_step_money"]) == (0.1, "money", 5, 7, 5, 2)
    BotSettings(strategy="t_candle", **d)                        # the defaults are valid bot settings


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
    d = create_strategy("t_candle").bot_defaults
    bot = store.create(BotSettings(strategy="t_candle", symbol="EURUSD", **d))
    from app.models import resolve_stops
    rbot = resolve_stops(bot, info.pip_value_per_lot)
    strat = create_strategy("t_candle")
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
    trades = run_backtest(df, create_strategy("t_candle"), cfg)["trades"]
    assert len(trades) > 1000
    assert all(t["entry_time"] == t["exit_time"] for t in trades)
    assert {t["reason"] for t in trades} <= {"sl", "trail", "candle close", "end"}
    assert min(t["profit"] for t in trades) >= -5.01               # never more than the $5 stop
    assert all(t["profit"] >= 4.99 for t in trades if t["reason"] == "trail")
    # $ stops work for any strategy: $20 SL at 0.1 lot = 20 pips
    res = run_backtest(synthetic_bars(), create_strategy("sma_cross"),
                       BacktestConfig(pip_value_per_lot=10.0, lots=0.1, stop_mode="money", sl_money=20, tp_money=40))
    assert all(t["pips"] >= -20.01 - 0 for t in res["trades"] if t["reason"] == "sl")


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
    bot = store.create(BotSettings(strategy="t_candle", **create_strategy("t_candle").bot_defaults))
    rbot = __import__("app.models", fromlist=["resolve_stops"]).resolve_stops(bot, info.pip_value_per_lot)
    engine.track_closures()                                       # snapshot
    engine.open_trade(rbot, Side.BUY, info)
    engine.track_closures()
    [p] = broker.positions(magic=bot.magic)
    p.open_time -= timedelta(minutes=2)
    engine.manage_exits(rbot, info, create_strategy("t_candle"))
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
    m1 = store.set_enabled(store.create(BotSettings(strategy="t_candle", timeframe="M1")).id, True)
    t = 60 * 100_000                                                 # a minute boundary
    engine._last_bar[m1.id] = pd.Timestamp(t - 60, unit="s", tz="UTC")   # has seen the candle closing at t
    assert engine.next_wait(t + 57.0) == pytest.approx(3.15)        # wakes 0.15 s after the next close, not 5 s
    assert engine.next_wait(t + 20.0) == 5                          # mid-candle: regular poll
    # just after the next close, new candle not in yet -> fast re-checks; once seen -> back to normal
    assert engine.next_wait(t + 60.2) == 0.5
    engine._last_bar[m1.id] = pd.Timestamp(t, unit="s", tz="UTC")
    assert engine.next_wait(t + 60.4) == 5
    assert engine.next_wait(t + 66.5) == 5                          # gave up fast checks after the window


def test_t_candle_exit_at_candle_close_can_be_turned_off(tmp_path):
    from datetime import timedelta
    from app.models import resolve_stops
    on, off = create_strategy("t_candle"), create_strategy("t_candle", {"exit_at_candle_close": False})
    assert on.exit_at_bar_close and not off.exit_at_bar_close
    assert not create_strategy("t_candle", {"exit_at_candle_close": "false"}).exit_at_bar_close
    # backtest: with the exit off, trades last until SL / trailing / opposite candle, often several candles
    cfg = BacktestConfig(spread_pips=0.5, pip_value_per_lot=10.0, lots=0.1, stop_mode="money", sl_money=5,
                         trail_start_money=7, trail_lock_money=5, trail_step_money=2)
    trades = run_backtest(synthetic_bars(3000, freq="1min"), off, cfg)["trades"]
    assert "candle close" not in {t["reason"] for t in trades}
    assert any(t["entry_time"] != t["exit_time"] for t in trades)
    # engine: the trade is not closed when its candle ends
    broker = PaperBroker(spread_pips=0.0)
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    info = broker.symbol_info("EURUSD")
    bot = store.create(BotSettings(strategy="t_candle", params={"exit_at_candle_close": False},
                                   **{k: v for k, v in off.bot_defaults.items()}))
    rbot = resolve_stops(bot, info.pip_value_per_lot)
    engine.open_trade(rbot, Side.BUY, info)
    [p] = broker.positions(magic=bot.magic)
    p.open_time -= timedelta(minutes=2)
    engine.manage_exits(rbot, info, create_strategy(bot.strategy, bot.params))
    assert len(broker.positions(magic=bot.magic)) == 1


def test_market_strategy_endpoint_for_chart(tmp_path, monkeypatch):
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
        d = c.get("/api/market/EURUSD/strategy?strategy=sma_cross&timeframe=M15&bars=500", headers=h).json()
        assert len(d["t"]) == 500 and set(d["overlays"]) == {"SMA 20", "SMA 50"}
        assert all(len(v) == 500 for v in d["overlays"].values())
        assert not d["sets_own_stops"] and all(s["t"] in d["t"] and "sl" not in s for s in d["signals"])
        lv = c.get("/api/market/EURUSD/strategy?strategy=t_levels&timeframe=M1&bars=300", headers=h).json()
        assert lv["sets_own_stops"] and lv["signals"] and all(s["sl"] < s["price"] < s["tp"] for s in lv["signals"])
        chart = c.get("/api/market/EURUSD/chart?timeframe=M15&bars=500", headers=h).json()
        assert set(d["t"]) <= set(chart["bars"]["t"])
        assert c.get("/api/market/EURUSD/strategy?strategy=t_candle&timeframe=H1", headers=h).status_code == 400
        assert c.get("/api/market/EURUSD/strategy?strategy=nope", headers=h).status_code == 400
    get_settings.cache_clear()


def test_history_start_hides_older_trades(tmp_path):
    from datetime import datetime, timedelta, timezone
    broker = PaperBroker(spread_pips=0.0)
    store = BotStore(tmp_path / "bots.json")
    settings = Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5)
    broker.market_order("EURUSD", Side.BUY, 0.1, None, None, 0)
    broker.close_position(broker.positions()[0])
    since = datetime.now(timezone.utc) - timedelta(days=1)
    assert len(TradingEngine(broker, store, settings, FakeNotifier()).broker.history(since)) == 1
    (tmp_path / "history_start.txt").write_text((datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
    broker2 = PaperBroker(spread_pips=0.0)
    broker2.market_order("EURUSD", Side.BUY, 0.1, None, None, 0)
    broker2.close_position(broker2.positions()[0])
    assert TradingEngine(broker2, store, settings, FakeNotifier()).broker.history(since) == []


def test_amtbl_rules_scores_and_no_lookahead():
    df = synthetic_bars(12000, seed=3)
    df["volume"] = np.random.default_rng(1).integers(50, 500, len(df)).astype(float)
    s = create_strategy("amtbl", {"d1_sma": 50})
    o = s.generate_orders(df)
    hits = o[o["signal"] != 0]
    assert len(hits) > 20 and set(hits["engine"]) <= {"trend", "range"}
    assert (hits["score"] >= 70).all() and (hits["score"] <= 100).all()
    c = df["close"].reindex(hits.index)
    buy = hits["signal"] > 0
    assert ((hits.sl < c) & (c < hits.tp))[buy].all() and ((hits.sl > c) & (c > hits.tp))[~buy].all()
    risk = (c - hits.sl).abs()
    trend, rng = hits["engine"] == "trend", hits["engine"] == "range"
    assert np.allclose((hits.tp - c).abs()[rng], 2 * risk[rng]) and np.allclose((hits.tp - c).abs()[trend], 4 * risk[trend])
    no_tp = create_strategy("amtbl", {"d1_sma": 50, "trend_rr": 0}).generate_orders(df)
    assert no_tp.loc[no_tp.engine == "trend", "tp"].isna().all() and no_tp.loc[no_tp.engine == "range", "tp"].notna().all()
    # a signal never depends on later candles: cutting the data at any point gives the same decisions up to there
    for cut in (8000, 9500, 11000):
        part = s.generate_orders(df.iloc[:cut])
        pd.testing.assert_series_equal(part["signal"], o["signal"].iloc[:cut])
    r = run_backtest(df, s, BacktestConfig(spread_pips=0.5))
    assert r["stats"]["trades"] > 10
    assert (create_strategy("amtbl", {"d1_sma": 50, "engines": "trend"}).generate_orders(df)["engine"]
            .isin(["trend", ""])).all()
    assert s.explain_state(df, 0.0001) and "Not enough history" in s.explain_state(df.iloc[:2000], 0.0001)[0]
    with pytest.raises(ValueError):
        create_strategy("amtbl", {"adx_range": 30, "adx_trend": 25})


def test_atr_trailing_settings_backtest_and_engine(tmp_path):
    from app.models import atr_trail
    from app.indicators import atr
    b = BotSettings(trail_atr=2.0, trail_atr_start=1.0, trail_pips=15)
    r = atr_trail(b, 0.0010, 0.0001)                                   # ATR 10 pips
    assert (r.trail_pips, r.trail_activation_pips, r.trail_step_pips) == (20, 10, 1)
    assert atr_trail(b, None, 0.0001).trail_pips is None               # no ATR yet: no trailing
    assert atr_trail(BotSettings(trail_pips=15), 0.001, 0.0001).trail_pips == 15   # off: untouched
    with pytest.raises(ValueError):
        BotSettings(trail_atr=0)

    # backtest: a steady rally then a drop; the ATR trail locks profit, the fixed TP is never reached
    n = 120
    idx = pd.date_range("2026-12-01", periods=n, freq="15min", tz="UTC")
    close = np.concatenate([np.linspace(1.1000, 1.1200, 80), np.linspace(1.1200, 1.1050, 40)])
    df = pd.DataFrame({"open": np.r_[close[0], close[:-1]], "close": close}, index=idx)
    df["high"], df["low"] = df[["open", "close"]].max(axis=1) + 0.0002, df[["open", "close"]].min(axis=1) - 0.0002

    class FirstBarBuy(AlwaysBuy):
        name = "first_bar_buy_test"

        def generate_signals(self, d):
            return pd.Series([1] + [0] * (len(d) - 1), index=d.index)
    cfg = BacktestConfig(sl_pips=50, tp_pips=1000, trail_pips=None, spread_pips=0, trail_atr=2.0, trail_atr_start=1.0)
    [t] = run_backtest(df, FirstBarBuy(), cfg)["trades"]
    assert t["reason"] == "sl" and t["pips"] > 100                    # trailed SL hit far in profit
    plain = run_backtest(df, FirstBarBuy(), BacktestConfig(sl_pips=50, tp_pips=1000, trail_pips=None, spread_pips=0))
    assert plain["trades"][0]["pips"] < t["pips"]

    # engine: the SL follows 2 x ATR behind the price once 1 ATR in profit
    broker = PaperBroker(spread_pips=0.0)
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    info = broker.symbol_info("EURUSD")
    bot = store.create(BotSettings(symbol="EURUSD", timeframe="M15", sl_pips=50, tp_pips=None, trail_pips=None,
                                   trail_atr=2.0, trail_atr_start=1.0))
    a = float(atr(broker.get_bars("EURUSD", "M15", 100), 14).iloc[-1])
    rbot = engine._resolve(bot, info)
    assert rbot.trail_pips == pytest.approx(2 * a / info.pip, abs=0.01)
    px = broker.get_tick("EURUSD").ask
    engine.open_trade(rbot, Side.BUY, info)
    [p] = broker.positions(magic=bot.magic)
    broker._last_price["EURUSD"] = p.open_price + 3 * a                 # 3 ATR in profit
    engine.manage_trailing(rbot, info)
    [p] = broker.positions(magic=bot.magic)
    assert p.sl == pytest.approx(p.open_price + 1 * a, abs=2 * info.pip)


def test_backtest_trade_chart_and_review(tmp_path, monkeypatch):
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
        body = {"strategy": "sma_cross", "params": {"fast": 5, "slow": 20}, "symbol": "EURUSD", "timeframe": "M15",
                "bars": 1500, "sl_pips": 8, "tp_pips": 30, "trail_pips": None}
        r = c.post("/api/backtest", headers=h, json=body).json()
        trades = r["trades"]
        assert trades and all({"sl0", "sl", "tp", "mfe_pips", "mae_pips", "bars"} <= set(t) for t in trades)
        loser = next(t for t in trades if t["pips"] < 0)
        d = c.post("/api/backtest/trade-chart", headers=h,
                   json={**body, "spread_pips": r["spread_pips"], "trade": loser})
        assert d.status_code == 200, d.text
        d = d.json()
        assert d["mode"] == "backtest" and set(d["overlays"]) == {"SMA 5", "SMA 20"}
        assert d["position"]["initial_sl"] == loser["sl0"] and d["closed"]["reason"] == loser["reason"]
        assert 0 <= d["closed"]["exit_index"] < len(d["times"])
        rv = d["review"]
        assert rv["headline"].startswith("Lost") and rv["findings"]
        assert all(f["title"] and f["level"] in ("loss", "warn", "good", "info") for f in rv["findings"])
        tight = [f for f in rv["findings"] if "too tight" in f["title"]]
        assert not tight or "ATR" in tight[0]["fix"]
        # a higher chart timeframe still works (no indicators: they belong to the trade's timeframe)
        d2 = c.post("/api/backtest/trade-chart", headers=h,
                    json={**body, "trade": loser, "chart_timeframe": "H1"}).json()
        assert d2["timeframe"] == "H1" and d2["overlays"] == {}
        m = c.get("/api/market/EURUSD/strategy?strategy=t_levels&timeframe=M1&bars=200", headers=h).json()
        assert "panels" in m
    get_settings.cache_clear()


def test_amtbl_trend_filter_blocks_counter_trend_entries():
    from app.backtest import synthetic_bars
    from app.indicators import ema
    df = synthetic_bars(12000, seed=3)
    df["volume"] = 200.0
    c = df["close"]
    e = ema(c, 200)
    dn, up = (c < e) & (e < e.shift(10)), (c > e) & (e > e.shift(10))
    off = create_strategy("amtbl", {"d1_sma": 50, "trend_ema": 0}).generate_orders(df)
    on = create_strategy("amtbl", {"d1_sma": 50}).generate_orders(df)          # default trend_ema 200
    against = lambda o: int((((o.signal > 0) & dn) | ((o.signal < 0) & up)).sum())  # noqa: E731
    assert against(off) > 0 and against(on) == 0
    assert (on.signal != 0).sum() < (off.signal != 0).sum()


def test_backtest_starting_balance_and_risk_sizing():
    from app.backtest import run_backtest, BacktestConfig, synthetic_bars
    df = synthetic_bars(3000, seed=5)
    st = create_strategy("sma_cross", {"fast": 5, "slow": 20})
    # fixed lots: balance follows the profits from the starting amount
    r = run_backtest(df, st, BacktestConfig(sl_pips=20, tp_pips=40, trail_pips=None, lots=0.01, initial_balance=200))
    s, t = r["stats"], r["trades"]
    assert s["initial_balance"] == 200 and abs(s["final_balance"] - (200 + sum(x["profit"] for x in t))) < 0.05
    assert abs(s["net_profit"] - (s["final_balance"] - 200)) < 0.01
    assert abs(t[-1]["balance"] - s["final_balance"]) < 0.05 and r["equity_curve"][-1]["equity"] == t[-1]["balance"]
    assert s["return_pct"] == round(100 * (s["final_balance"] - 200) / 200, 1)
    assert s["max_drawdown_money"] >= 0 and 0 <= s["max_drawdown_pct"] <= 100 and set(x["lots"] for x in t) == {0.01}
    # risk %: lots follow the balance; with $200 the 0.01 minimum lot caps how small a trade can be
    big = run_backtest(df, st, BacktestConfig(sl_pips=20, tp_pips=40, trail_pips=None, risk_percent=1, initial_balance=100_000))
    lots = [x["lots"] for x in big["trades"]]
    assert lots[0] == 5.0 and len(set(lots)) > 1                     # 1 % of 100k over 20 pips x $10 = 5 lots
    assert all(abs(x["risk_pct"] - 1) < 0.1 for x in big["trades"])
    small = run_backtest(df, st, BacktestConfig(sl_pips=20, tp_pips=40, trail_pips=None, risk_percent=1, initial_balance=200))
    assert small["trades"][0]["lots"] == 0.01 and small["stats"]["max_risk_per_trade_pct"] >= 1.0


def test_run_every_checks_forming_candle_once_per_interval(tmp_path, monkeypatch):
    """run_every shorter than the timeframe: the strategy also runs on the forming candle, once per interval,
    and the same signal on the same candle is never traded twice."""
    import app.engine as eng
    from app.strategies import base

    seen = []

    class LastBarBuy(AlwaysBuy):
        name = "last_bar_buy_test"

        def generate_signals(self, df):
            seen.append(df.index[-1])
            s = pd.Series(0, index=df.index)
            s.iloc[-1] = 1
            return s

    monkeypatch.setitem(base._REGISTRY, "last_bar_buy_test", LastBarBuy)
    broker = PaperBroker()
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 10), FakeNotifier())
    bot = store.create(BotSettings(strategy="last_bar_buy_test", timeframe="H1", run_every="M1", max_positions=5,
                                   close_on_opposite=False))
    clock = [1_800_000_000.0 + 600]            # 10 minutes into an hour
    monkeypatch.setattr(eng.time, "time", lambda: clock[0])
    engine.process_bot(bot)                    # first look: observe only
    assert not broker.positions(magic=bot.magic) and not seen
    engine.process_bot(bot)                    # same minute: nothing to do
    assert not seen
    clock[0] += 60                             # next minute: runs on the forming H1 candle and buys
    engine.process_bot(bot)
    assert len(seen) == 1 and seen[0] > engine._last_bar[bot.id]
    assert len(broker.positions(magic=bot.magic)) == 1
    clock[0] += 60                             # next minute: same candle, same signal -> not traded again
    engine.process_bot(bot)
    assert len(seen) == 2 and len(broker.positions(magic=bot.magic)) == 1
    assert eng.intrabar_secs(bot) == 60
    assert eng.intrabar_secs(BotSettings(timeframe="M1", run_every="M5")) is None   # longer than the candle: candle close
    assert eng.intrabar_secs(BotSettings(timeframe="M15")) is None


def test_backtest_atr_stops_breakeven_then_trailing():
    """ATR stop mode: SL 1.5 ATR, TP 2R, break-even at 1R, 1-ATR trailing from 1.5R off the best price."""
    from app.backtest import BacktestConfig, run_backtest

    class BuyOnce(AlwaysBuy):
        name = "buy_once_test"

        def generate_signals(self, df):
            s = pd.Series(0, index=df.index)
            s.iloc[40] = 1
            return s

    # flat candles of range 1 (ATR = 1), then a steady rise of 0.5 per candle, then a drop
    closes = [100.0] * 41 + [100 + 0.5 * k for k in range(1, 9)] + [103.0, 101.0, 99.0]
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="1h", tz="UTC")
    c = pd.Series(closes, index=idx)
    df = pd.DataFrame({"open": c.shift(1).fillna(c), "high": c + 0.5, "low": c - 0.5, "close": c, "volume": 1})
    df["high"] = df[["open", "close"]].max(axis=1) + 0.5
    df["low"] = df[["open", "close"]].min(axis=1) - 0.5
    cfg = BacktestConfig(pip=0.01, spread_pips=0, lots=0.01, pip_value_per_lot=1, close_on_opposite=False,
                         stop_mode="atr", atr_period=14, sl_atr=1.5, rr=None, trail_atr=1.0, trail_start_r=1.5,
                         breakeven_r=1.0)
    t = run_backtest(df, BuyOnce(), cfg)["trades"][0]
    entry, risk = t["entry"], t["entry"] - t["sl0"]
    assert abs(risk - 1.5) < 0.05                       # SL = 1.5 x ATR(14) of the signal candle
    best = df["high"].iloc[41:].max()
    assert t["sl"] > entry                               # moved past break-even by the trailing stop
    from app.indicators import atr
    a = atr(df, 14).iloc[41:].max()
    assert 1.0 <= best - t["sl"] <= a + 0.01              # 1 ATR (that bar's ATR) behind the highest high
    assert t["reason"] == "sl" and t["exit"] > entry     # stopped out in profit when price fell


def test_engine_opens_trade_with_atr_stops(tmp_path, monkeypatch):
    from app.indicators import atr
    from app.strategies import base
    monkeypatch.setitem(base._REGISTRY, "always_buy_test", AlwaysBuy)
    broker = PaperBroker(spread_pips=0.0)
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    bot = store.create(BotSettings(strategy="always_buy_test", stop_mode="atr", sl_atr=1.5, rr=2.0, trail_atr=1.0,
                                   trail_start_r=1.5, breakeven_r=1.0, timeframe="M15"))
    engine._last_bar[bot.id] = pd.Timestamp(0, tz="UTC")
    engine.process_bot(bot)
    p = broker.positions(magic=bot.magic)[0]
    a = float(atr(broker.get_bars("EURUSD", "M15", 100), 14).iloc[-1])
    assert abs(abs(p.open_price - p.sl) - 1.5 * a) < 2 * broker.symbol_info("EURUSD").point
    assert abs(abs(p.tp - p.open_price) - 3.0 * a) < 3 * broker.symbol_info("EURUSD").point


class ExitLongs(AlwaysBuy):
    name = "exit_longs_test"

    def generate_signals(self, df):
        return pd.Series(0, index=df.index, dtype=int)

    def generate_exits(self, df):
        return pd.Series(1, index=df.index, dtype=int)


def test_engine_closes_trades_on_the_strategy_exit_rule(tmp_path, monkeypatch):
    from app.strategies import base
    monkeypatch.setitem(base._REGISTRY, "always_buy_test", AlwaysBuy)
    monkeypatch.setitem(base._REGISTRY, "exit_longs_test", ExitLongs)
    broker = PaperBroker(spread_pips=0.0)
    store = BotStore(tmp_path / "bots.json")
    engine = TradingEngine(broker, store, Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), FakeNotifier())
    bot = store.create(BotSettings(strategy="always_buy_test", timeframe="M15", sl_pips=50))
    engine._last_bar[bot.id] = pd.Timestamp(0, tz="UTC")
    engine.process_bot(bot)
    assert len(broker.positions(magic=bot.magic)) == 1
    bot = store.update(bot.id, BotSettings(**{**bot.model_dump(include=set(BotSettings.model_fields)), "strategy": "exit_longs_test"}))
    engine._last_bar[bot.id] = pd.Timestamp(0, tz="UTC")       # a new candle has closed
    engine.process_bot(bot)
    assert broker.positions(magic=bot.magic) == []
