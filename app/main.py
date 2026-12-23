import hmac
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from app.assistant import MODEL as CHAT_MODEL, Assistant
from app.advisor import Advisor, diff_settings, idea_fields, restore_fields
from app.ideas import get_idea, ideas_for
from app.backtest import BacktestConfig, load_csv, run_backtest
from app.brokers import create_broker
from app.config import get_settings
from app.engine import TradingEngine
from app.history import build_history
from app.indicators import atr
from app.models import MANUAL_MAGIC, TIMEFRAME_SECONDS, BotConfig, BotSettings, Side, drop_empty_required, resolve_stops
from app.news import News
from app.orderflow import Binance, binance_pair, gold_pair
from app.notifier import TelegramNotifier, esc
from app.storage import BotStore
from app.strategy_stats import StrategyStats
from app.app_settings import AppSettings
from app.telegram_commands import TelegramCommandHandler
from app.trailing import compute_trailing_sl
from app.strategies import check_timeframe, create_strategy, list_strategies, strategy_class
from app.strategy_presets import StrategyPresets

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

settings = get_settings()
broker = create_broker(settings)
store = BotStore(settings.data_dir / "bots.json")
notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
engine = TradingEngine(broker, store, settings, notifier)
commands = TelegramCommandHandler(notifier, engine, store, broker, set(settings.telegram_allowed_user_ids))
advisor = Advisor(broker, store, engine, settings)
assistant = Assistant(broker, store, engine, advisor, settings)
app_settings = AppSettings(settings.data_dir / "app_settings.json")
presets = StrategyPresets(settings.data_dir / "strategy_params.json")   # saved default params (versioned)
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.parent_pid:
        threading.Thread(target=_watch_parent, name="parent-watch", daemon=True).start()
    try:
        broker.connect()
    except Exception as e:  # keep serving (status shows the error) so the gateway can report it
        _connect_error["message"] = str(e)
        logging.getLogger("api").error("broker connect failed: %s", e)
    engine.start()
    advisor.start()
    if settings.telegram_commands:
        commands.start()
    yield
    commands.stop()
    advisor.stop()
    engine.stop()
    broker.shutdown()


app = FastAPI(title="Forex Bot", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(RuntimeError)
async def broker_error(_: Request, exc: RuntimeError):
    # Broker/MT5 problems (unknown symbol, terminal disconnected, ...) -> readable 400, not a 500 crash
    logging.getLogger("api").warning("broker error: %s", exc)
    return JSONResponse(status_code=400, content={"detail": str(exc)})


def require_key(x_api_key: str = Header(default="")):
    if settings.api_key and not hmac.compare_digest(x_api_key.encode(), settings.api_key.encode()):
        raise HTTPException(401, "Invalid or missing X-API-Key")


api = Depends(require_key)
_connect_error: dict = {"message": None}


def _watch_parent() -> None:
    """Gateway-started workers exit when the gateway process is gone (no orphan bots trading unattended)."""
    import psutil
    while True:
        time.sleep(3)
        if not psutil.pid_exists(settings.parent_pid):
            logging.getLogger("api").warning("gateway process %s is gone: stopping worker", settings.parent_pid)
            _shutdown_now()


def _shutdown_now() -> None:
    for f in (commands.stop, advisor.stop, engine.stop, broker.shutdown):
        try:
            f()
        except Exception:
            pass
    os._exit(0)


# ---------- internal: used only by the gateway (never proxied to browsers) ----------
def require_feed_key(x_feed_key: str = Header(default=""), x_api_key: str = Header(default="")):
    ok_api = settings.api_key and hmac.compare_digest(x_api_key.encode(), settings.api_key.encode())
    ok_feed = settings.feed_key and hmac.compare_digest(x_feed_key.encode(), settings.feed_key.encode())
    if not (ok_api or ok_feed):
        raise HTTPException(401, "Invalid feed key")


feed = Depends(require_feed_key)


def _frame_json(df: pd.DataFrame) -> dict:
    return {"t": [int(t.timestamp()) for t in df.index], "o": df["open"].round(6).tolist(),
            "h": df["high"].round(6).tolist(), "l": df["low"].round(6).tolist(),
            "c": df["close"].round(6).tolist(), "v": [int(v) for v in df["volume"]]}


@app.get("/api/internal/symbol/{symbol}", dependencies=[feed])
def feed_symbol(symbol: str):
    from dataclasses import asdict
    return asdict(broker.symbol_info(symbol))


@app.get("/api/internal/tick/{symbol}", dependencies=[feed])
def feed_tick(symbol: str):
    t = broker.get_tick(symbol)
    return {"bid": t.bid, "ask": t.ask, "time": t.time.isoformat()}


@app.get("/api/internal/bars", dependencies=[feed])
def feed_bars(symbol: str, timeframe: str, count: int = 500):
    if timeframe not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {timeframe}")
    return _frame_json(broker.get_bars(symbol, timeframe, max(1, min(count, 100_000))))


@app.get("/api/internal/bars_range", dependencies=[feed])
def feed_bars_range(symbol: str, timeframe: str, start: str, end: str):
    if timeframe not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {timeframe}")
    return _frame_json(broker.get_bars_range(symbol, timeframe, pd.Timestamp(start), pd.Timestamp(end)))


@app.get("/api/internal/forming", dependencies=[feed])
def feed_forming(symbol: str, timeframe: str):
    b = broker.get_forming_bar(symbol, timeframe)
    if not b:
        return None
    return {**b, "time": pd.Timestamp(b["time"]).isoformat()}


@app.get("/api/internal/book/{symbol}", dependencies=[feed])
def feed_book(symbol: str):
    return {"book": broker.market_book(symbol)}


@app.get("/api/internal/health", dependencies=[api])
def health():
    out = {"pid": os.getpid(), "broker": broker.name, "connect_error": _connect_error["message"],
           "halted": engine.halted, "running_bots": sum(1 for b in store.list() if b.enabled)}
    try:
        out["account"] = broker.account_info()
        out["connected"] = True
    except Exception as e:
        out["connected"], out["error"] = False, str(e)
    term = getattr(broker, "terminal_status", None)
    if term:
        out["terminal"] = term()
    return out


@app.post("/api/internal/shutdown", dependencies=[api])
def shutdown_worker():
    threading.Timer(0.3, _shutdown_now).start()
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/chart")
def chart_page():
    return FileResponse(STATIC / "chart.html")


@app.get("/strategies")
def strategies_page():
    return FileResponse(STATIC / "strategies.html")


@app.get("/advisor")
def advisor_page():
    return FileResponse(STATIC / "advisor.html")


@app.get("/history")
def history_page():
    return FileResponse(STATIC / "history.html")


@app.get("/news")
def news_page():
    return FileResponse(STATIC / "news.html")


@app.get("/settings")
def settings_page():
    return FileResponse(STATIC / "settings.html")


# ---------- app settings (UI switches, kept in DATA_DIR/app_settings.json) ----------
class SettingsUpdate(BaseModel):
    assistant_enabled: bool | None = None


@app.get("/api/settings", dependencies=[api])
def get_app_settings():
    return app_settings.all()


@app.put("/api/settings", dependencies=[api])
def put_app_settings(req: SettingsUpdate):
    changes = req.model_dump(exclude_none=True)
    out = app_settings.update(changes)
    for k, v in changes.items():
        engine._event("info", f"Setting changed: {k} = {v}")
    return out


# ---------- status ----------
@app.get("/api/status", dependencies=[api])
def status():
    return {"broker": broker.name, "halted": engine.halted, "account": broker.account_info(),
            "start_of_day_equity": engine.guard.start_equity,
            "telegram": notifier.enabled,
            "limits": {"max_daily_loss_pct": settings.max_daily_loss_pct,
                       "max_open_positions": engine.max_open_positions}}


@app.get("/api/events", dependencies=[api])
def events(limit: int = 100):
    return list(engine.events)[:limit]


@app.post("/api/events/clear", dependencies=[api])
def events_clear():
    """Clear the dashboard's engine log (in memory only; the server's console log is untouched)."""
    n = len(engine.events)
    engine.events.clear()
    engine._event("info", f"Engine log cleared ({n} entries removed)")
    return {"cleared": n}


def _with_presets(items: list[dict]) -> list[dict]:
    """Strategy list with each editable strategy's saved defaults in place of its built-in ones."""
    for s in items:
        if s.get("editable_defaults"):
            info = presets.info(s["name"], s["factory_params"])
            s["default_params"] = info["current"]
            s["params_custom"], s["params_version"] = info["custom"], info["version"]
    return items


def _editable(name: str):
    try:
        cls = strategy_class(name)
    except (KeyError, ValueError):
        raise HTTPException(404, "Unknown strategy")
    if not getattr(cls, "editable_defaults", False):
        raise HTTPException(400, f"{name}: its default parameters can't be edited")
    return cls


@app.get("/api/strategies", dependencies=[api])
def strategies():
    return _with_presets(list_strategies())


class PresetSave(BaseModel):
    params: dict = Field(default_factory=dict)
    note: str = Field("", max_length=200)


class PresetRestore(BaseModel):
    version: int = Field(..., ge=0)
    note: str = Field("", max_length=200)


@app.get("/api/strategies/{name}/params", dependencies=[api])
def strategy_params(name: str):
    """Built-in defaults, the saved defaults and their version history (newest first)."""
    cls = _editable(name)
    return presets.info(name, cls.default_params)


@app.put("/api/strategies/{name}/params", dependencies=[api])
def strategy_params_save(name: str, req: PresetSave):
    cls = _editable(name)
    try:
        entry = presets.save(cls, req.params, req.note)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    engine._event("info", f"{name}: default params saved as version {entry['version']}")
    return presets.info(name, cls.default_params)


@app.post("/api/strategies/{name}/params/reset", dependencies=[api])
def strategy_params_reset(name: str):
    cls = _editable(name)
    try:
        entry = presets.reset(cls)
    except ValueError as e:
        raise HTTPException(400, str(e))
    engine._event("info", f"{name}: default params reset to built-in (version {entry['version']})")
    return presets.info(name, cls.default_params)


@app.post("/api/strategies/{name}/params/restore", dependencies=[api])
def strategy_params_restore(name: str, req: PresetRestore):
    cls = _editable(name)
    try:
        entry = presets.restore(cls, req.version, req.note)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    engine._event("info", f"{name}: default params restored from version {req.version} (now version {entry['version']})")
    return presets.info(name, cls.default_params)


@app.get("/api/strategies/stats", dependencies=[api])
def strategies_stats(symbol: str = "XAUUSD", refresh: bool = False):
    """Card numbers for every strategy from a reference backtest on `symbol` (built in the background, cached 6 h)."""
    return strategy_stats.get(symbol, refresh)


# ---------- bots ----------
def _validate(s: BotSettings) -> None:
    try:
        create_strategy(s.strategy, s.params)
        check_timeframe(s.strategy, s.timeframe)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/bots", dependencies=[api])
def bots() -> list[BotConfig]:
    return store.list()


@app.post("/api/bots", dependencies=[api])
def create_bot(s: BotSettings) -> BotConfig:
    _validate(s)
    return store.create(s)


@app.put("/api/bots/{bot_id}", dependencies=[api])
def update_bot(bot_id: str, s: BotSettings) -> BotConfig:
    _validate(s)
    bot = store.update(bot_id, s)
    if not bot:
        raise HTTPException(404, "Bot not found")
    engine.forget_bot(bot_id)
    return bot


@app.delete("/api/bots/{bot_id}", dependencies=[api])
def delete_bot(bot_id: str):
    if not store.delete(bot_id):
        raise HTTPException(404, "Bot not found")
    engine.forget_bot(bot_id)
    return {"ok": True}


@app.post("/api/bots/{bot_id}/start", dependencies=[api])
def start_bot(bot_id: str) -> BotConfig:
    bot = store.set_enabled(bot_id, True)
    if not bot:
        raise HTTPException(404, "Bot not found")
    engine.forget_bot(bot_id)
    notifier.send(f"▶️ Bot started: <b>{esc(bot.name)}</b> ({esc(bot.symbol)} {bot.timeframe}, {esc(bot.strategy)})")
    return bot


@app.post("/api/bots/{bot_id}/stop", dependencies=[api])
def stop_bot(bot_id: str) -> BotConfig:
    if not store.get(bot_id):
        raise HTTPException(404, "Bot not found")
    engine.stop_bots([bot_id])
    bot = store.get(bot_id)
    notifier.send(f"⏸ Bot stopped: <b>{esc(bot.name)}</b>")
    return bot


# ---------- positions / controls ----------
@app.get("/api/positions", dependencies=[api])
def positions():
    return [p.to_dict() for p in broker.positions()]


@app.post("/api/positions/{ticket}/close", dependencies=[api])
def close_position(ticket: int):
    p = next((p for p in broker.positions() if p.ticket == ticket), None)
    if not p:
        raise HTTPException(404, "Position not found")
    r = broker.close_position(p)
    return {"ok": r.ok, "message": r.message}


@app.get("/api/positions/{ticket}/chart", dependencies=[api])
def position_chart(ticket: int, timeframe: str | None = None, bars: int = 300):
    """Candles + strategy indicators + entry/SL/TP/trailing details for one open position."""
    p = next((p for p in broker.positions() if p.ticket == ticket), None)
    if not p:
        raise HTTPException(404, "Position not found (closed?)")
    bot = next((b for b in store.list() if b.magic == p.magic), None)
    tf = timeframe or (bot.timeframe if bot else "M5")
    if tf not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {tf}")
    tf_delta = pd.Timedelta(seconds=TIMEFRAME_SECONDS[tf])
    strat = None
    if bot:
        try:
            strat = create_strategy(bot.strategy, bot.params)
        except Exception:
            strat = None
    since_entry = int((datetime.now(timezone.utc) - p.open_time) / tf_delta) + 60
    n = max(50, min(max(bars, since_entry), 5000))
    info = broker.symbol_info(p.symbol)
    if bot is not None and info.pip_value_per_lot > 0:
        bot = engine._resolve(bot, info)   # $ stops and ATR trailing -> pips for the SL / trailing estimates
    df = broker.get_bars(p.symbol, tf, n + (strat.min_bars if strat else 0) + 50)
    if df.empty:
        raise HTTPException(400, "No price history")
    n = min(n, len(df))
    tail = df.iloc[-n:]
    tick = broker.get_tick(p.symbol)

    overlays, panels, signals, state = {}, {}, [], []
    if strat and len(df) >= strat.min_bars + 2:
        try:
            ind = strat.indicators(df)
            overlays = {k: _series(v, n) for k, v in ind.get("overlays", {}).items()}
            panels = {k: {**{kk: vv for kk, vv in v.items() if kk != "values"}, "values": _series(v["values"], n)}
                      for k, v in ind.get("panels", {}).items()}
            sig = strat.generate_signals(df).iloc[-n:]
            signals = [{"i": int(i), "side": "buy" if v > 0 else "sell"}
                       for i, v in enumerate(sig.to_numpy()) if v != 0]
            state = strat.explain_state(df, info.pip)
        except Exception as e:  # never let an indicator problem hide the chart
            state = [f"Indicators unavailable: {e}"]

    buy = p.side.value == "buy"
    cur = tick.bid if buy else tick.ask
    sign = 1 if buy else -1
    log_ = engine.sl_log.get(ticket, [])
    trail = None
    if bot and bot.trail_pips:
        dist, act, step = bot.trail_pips * info.pip, bot.trail_activation_pips * info.pip, bot.trail_step_pips * info.pip
        nxt = compute_trailing_sl(p.side, p.open_price, cur, p.sl, dist, act, step)
        # Estimated path: replay the trailing rule on each closed bar since entry (the engine actually
        # trails on every poll, so the real SL can be a little tighter than this estimate).
        init_sl = log_[0]["sl"] if log_ else (p.open_price - sign * bot.sl_pips * info.pip
                                             if bot.sl_pips and not getattr(strat, "sets_own_stops", False) else p.sl)
        est, sl = [], init_sl
        entry_bar = tail.index.searchsorted(pd.Timestamp(p.open_time) - tf_delta + pd.Timedelta(seconds=1))
        for i in range(entry_bar, n):
            c = float(tail["close"].iloc[i])
            new = compute_trailing_sl(p.side, p.open_price, c, sl, dist, act, step)
            if new is not None:
                sl = new
            est.append({"i": i, "sl": None if sl is None else round(sl, info.digits)})
        trail = {"distance": dist, "activation": act, "step": step, "pips": bot.trail_pips,
                 "activation_pips": bot.trail_activation_pips, "step_pips": bot.trail_step_pips,
                 "activation_price": round(p.open_price + sign * act, info.digits),
                 "active": sign * (cur - p.open_price) >= act,
                 "next_sl": None if nxt is None else round(nxt, info.digits), "estimate": est}

    forming = broker.get_forming_bar(p.symbol, tf)
    if forming is None:  # synthesise from the tick
        t0 = tail.index[-1] + tf_delta
        forming = {"time": t0.isoformat(), "open": float(tail["close"].iloc[-1]),
                   "high": max(float(tail["close"].iloc[-1]), tick.bid), "low": min(float(tail["close"].iloc[-1]), tick.bid),
                   "close": tick.bid}
    return {
        "symbol": p.symbol, "timeframe": tf, "digits": info.digits, "pip": info.pip,
        "pip_value_per_lot": info.pip_value_per_lot,
        "bot": bot.model_dump() if bot else None, "sets_own_stops": bool(getattr(strat, "sets_own_stops", False)),
        "times": [t.isoformat() for t in tail.index],
        "open": _series(tail["open"], n), "high": _series(tail["high"], n),
        "low": _series(tail["low"], n), "close": _series(tail["close"], n),
        "forming": forming, "overlays": overlays, "panels": panels, "signals": signals, "state": state,
        "position": {**p.to_dict(), "current_price": cur,
                     "pips": round(sign * (cur - p.open_price) / info.pip, 1)},
        "tick": {"bid": tick.bid, "ask": tick.ask, "time": tick.time.isoformat()},
        "trail": trail, "sl_log": log_,
        "currency": broker.account_info().get("currency", ""),
    }


TF_ORDER = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"]


@app.get("/api/history/{position_id}/chart", dependencies=[api])
def closed_trade_chart(position_id: int, close_time: str | None = None, timeframe: str | None = None):
    """Candles + strategy indicators + entry / exit / SL / TP / trailing replay for one CLOSED trade."""
    try:
        ct = _parse_date(close_time) if close_time else None
    except ValueError:
        raise HTTPException(400, "close_time must be an ISO date-time")
    since = (ct - timedelta(days=2)) if ct else datetime.now(timezone.utc) - timedelta(days=120)
    t = next((t for t in broker.history(since) if t.position_id == position_id), None)
    if not t:
        raise HTTPException(404, "Closed trade not found")
    bot = next((b for b in store.list() if b.magic == t.magic), None) if t.magic else None
    tf = timeframe or (bot.timeframe if bot else "M15")
    if tf not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {tf}")
    if not timeframe:  # keep long trades readable: step up the timeframe until the trade fits in ~1500 candles
        while (t.close_time - t.open_time).total_seconds() / TIMEFRAME_SECONDS[tf] > 1500 and tf != "D1":
            tf = TF_ORDER[TF_ORDER.index(tf) + 1]
    tf_delta = pd.Timedelta(seconds=TIMEFRAME_SECONDS[tf])
    if (t.close_time - t.open_time) / tf_delta > 4000:
        raise HTTPException(400, f"The trade spans too many {tf} candles to draw; pick a higher timeframe")
    strat = None
    if bot:
        try:
            strat = create_strategy(bot.strategy, bot.params)
        except Exception:
            strat = None
    info = broker.symbol_info(t.symbol)
    if bot is not None and info.pip_value_per_lot > 0:
        bot = engine._resolve(bot, info)   # $ stops and ATR trailing -> pips for the SL / trailing estimates
    warm = (strat.min_bars if strat else 0) + 50
    start = pd.Timestamp(t.open_time) - tf_delta * (80 + warm)
    end = min(pd.Timestamp(t.close_time) + tf_delta * 40, pd.Timestamp.now(tz="UTC"))
    df = broker.get_bars_range(t.symbol, tf, start, end)
    if df.empty:
        raise HTTPException(400, f"No {tf} price history for {t.symbol} around this trade")
    show_from = pd.Timestamp(t.open_time) - tf_delta * 80
    n = max(10, int((df.index >= show_from).sum()))
    n = min(n, len(df))
    tail = df.iloc[-n:]

    overlays, panels, signals = {}, {}, []
    if strat and len(df) >= strat.min_bars + 2:
        try:
            ind = strat.indicators(df)
            overlays = {k: _series(v, n) for k, v in ind.get("overlays", {}).items()}
            panels = {k: {**{kk: vv for kk, vv in v.items() if kk != "values"}, "values": _series(v["values"], n)}
                      for k, v in ind.get("panels", {}).items()}
            sig = strat.generate_signals(df).iloc[-n:]
            signals = [{"i": int(i), "side": "buy" if v > 0 else "sell"} for i, v in enumerate(sig.to_numpy()) if v != 0]
        except Exception:
            pass

    buy = t.side.value == "buy"
    sign = 1 if buy else -1
    log_ = [e for e in engine.sl_log.get(position_id, [])]
    final_sl, final_tp = broker.trade_stops(position_id)
    if final_sl is None and log_:
        final_sl = log_[-1].get("sl")
    if final_sl is None and t.reason == "sl":
        final_sl = t.close_price
    if final_tp is None and t.reason == "tp":
        final_tp = t.close_price
    own_stops = bool(getattr(strat, "sets_own_stops", False))
    init_actual = bool(log_ and log_[0].get("sl"))
    if init_actual:
        init_sl = log_[0]["sl"]
    elif bot and bot.sl_pips and not own_stops and (bot.trail_pips or bot.breakeven_r):
        init_sl = t.open_price - sign * bot.sl_pips * info.pip   # estimate: the engine's SL log is gone (restart)
    else:
        init_sl = final_sl                                       # nothing moves the SL: it stayed where it was set
    if init_sl is not None:
        init_sl = round(init_sl, info.digits)

    entry_bar = int(tail.index.searchsorted(pd.Timestamp(t.open_time) - tf_delta + pd.Timedelta(seconds=1)))
    exit_bar = int(tail.index.searchsorted(pd.Timestamp(t.close_time) - tf_delta + pd.Timedelta(seconds=1)))
    exit_bar = min(exit_bar, n - 1)
    trail = None
    if bot and bot.trail_pips:
        dist, act, step = bot.trail_pips * info.pip, bot.trail_activation_pips * info.pip, bot.trail_step_pips * info.pip
        est, sl, best = [], init_sl, 0.0
        for i in range(entry_bar, exit_bar + 1):
            c = float(tail["close"].iloc[i])
            best = max(best, sign * (c - t.open_price))
            new = compute_trailing_sl(t.side, t.open_price, c, sl, dist, act, step)
            if new is not None:
                sl = new
            est.append({"i": i, "sl": None if sl is None else round(sl, info.digits)})
        trail = {"distance": dist, "activation": act, "step": step, "pips": bot.trail_pips,
                 "activation_pips": bot.trail_activation_pips, "step_pips": bot.trail_step_pips,
                 "activation_price": round(t.open_price + sign * act, info.digits),
                 "active": best >= act, "next_sl": None, "estimate": est}

    if trail and not trail["active"]:  # the engine trails on ticks: candle highs/lows or a tightened final SL also count
        hi_lo = tail.iloc[entry_bar:exit_bar + 1]
        reach = (float(hi_lo["high"].max()) - t.open_price) if buy else (t.open_price - float(hi_lo["low"].min())) if len(hi_lo) else 0.0
        tightened = init_sl is not None and final_sl is not None and sign * (final_sl - init_sl) > info.pip / 10
        trail["active"] = reach >= trail["activation"] or tightened
    pips = round(sign * (t.close_price - t.open_price) / info.pip, 1) if info.pip else 0.0
    # Max favourable / adverse excursion while the trade was open (from candle highs / lows)
    held = tail.iloc[entry_bar:exit_bar + 1]
    mfe = mae = None
    if len(held) and info.pip:
        hi, lo = float(held["high"].max()), float(held["low"].min())
        mfe = round(((hi - t.open_price) if buy else (t.open_price - lo)) / info.pip, 1)
        mae = round(((lo - t.open_price) if buy else (t.open_price - hi)) / info.pip, 1)
    return {
        "mode": "closed",
        "symbol": t.symbol, "timeframe": tf, "digits": info.digits, "pip": info.pip,
        "pip_value_per_lot": info.pip_value_per_lot,
        "bot": bot.model_dump() if bot else None, "sets_own_stops": own_stops,
        "times": [x.isoformat() for x in tail.index],
        "open": _series(tail["open"], n), "high": _series(tail["high"], n),
        "low": _series(tail["low"], n), "close": _series(tail["close"], n),
        "forming": None, "overlays": overlays, "panels": panels, "signals": signals, "state": [],
        "position": {"ticket": position_id, "symbol": t.symbol, "side": t.side.value, "volume": t.volume,
                     "open_price": t.open_price, "open_time": t.open_time.isoformat(), "magic": t.magic,
                     "sl": final_sl, "tp": final_tp, "initial_sl": init_sl, "initial_sl_actual": init_actual,
                     "current_price": t.close_price, "profit": t.profit, "pips": pips},
        "closed": {"close_time": t.close_time.isoformat(), "close_price": t.close_price, "reason": t.reason,
                   "commission": t.commission, "swap": t.swap, "comment": t.comment,
                   "duration_min": round((t.close_time - t.open_time).total_seconds() / 60, 1),
                   "mfe_pips": mfe, "mae_pips": mae, "exit_index": exit_bar},
        "tick": None, "trail": trail, "sl_log": log_,
        "currency": broker.account_info().get("currency", ""),
    }


# ---------- manual orders from the Chart page (the gateway allows these for admins only) ----------
class ManualOrderRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    side: Side
    type: str = Field("market", pattern="^(market|pending)$")
    entry: float | None = Field(None, gt=0)
    sl: float | None = Field(None, ge=0)
    tp: float | None = Field(None, ge=0)
    volume: float = Field(gt=0, le=100)
    check_only: bool = False


@app.get("/api/manual", dependencies=[api])
def manual_state(symbol: str | None = None):
    """Symbol details for the order panel (lot limits, $ per pip) plus this account's manual orders and positions."""
    out = {"halted": engine.halted, "broker": broker.name, "magic": MANUAL_MAGIC,
           "orders": [o.to_dict() for o in broker.orders(magic=MANUAL_MAGIC)],
           "positions": [p.to_dict() for p in broker.positions(magic=MANUAL_MAGIC)]}
    try:
        out["account"] = {k: v for k, v in broker.account_info().items() if k in ("login", "server", "currency", "balance", "equity")}
    except Exception:
        out["account"] = None
    if symbol:
        try:
            i = broker.symbol_info(symbol)
            out["symbol"] = {"name": i.name, "digits": i.digits, "pip": i.pip, "point": i.point,
                             "volume_min": i.volume_min, "volume_max": i.volume_max, "volume_step": i.volume_step,
                             "stops_level_pips": round(i.stops_level_points * i.point / i.pip, 1),
                             "pip_value_per_lot": i.pip_value_per_lot}
        except Exception as e:
            raise HTTPException(400, f"Symbol {symbol}: {e}")
    return out


@app.post("/api/manual/order", dependencies=[api])
def manual_order(req: ManualOrderRequest):
    try:
        return engine.manual_order(req.symbol.strip(), req.side, req.type, req.entry, req.sl, req.tp, req.volume,
                                   check_only=req.check_only)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/manual/orders/{ticket}", dependencies=[api])
def manual_cancel(ticket: int):
    try:
        return engine.cancel_manual_order(ticket)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/kill", dependencies=[api])
def kill():
    return {"closed": engine.kill_switch()}


@app.post("/api/resume", dependencies=[api])
def resume():
    engine.resume()
    return {"ok": True}


# ---------- history ----------
def _parse_date(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ economic calendar
news = News(settings.data_dir, broker)
strategy_stats = StrategyStats(settings.data_dir, broker)
binance = Binance()


@app.get("/api/news/week", dependencies=[api])
def news_week(refresh: bool = False):
    try:
        return news.week(refresh)
    except Exception as e:
        raise HTTPException(503, str(e))


@app.get("/api/news/ranking", dependencies=[api])
def news_ranking(symbols: str = "XAUUSD,BTCUSD"):
    return news.ranking([s.strip().upper() for s in symbols.split(",") if s.strip()][:3])


@app.get("/api/news/markers", dependencies=[api])
def news_markers(start: float, end: float, currencies: str = ""):
    return news.markers([c.strip().upper() for c in currencies.split(",") if c.strip()][:6], start, end)


@app.get("/api/news/event/{eid}", dependencies=[api])
def news_event(eid: str, symbols: str = "XAUUSD,BTCUSD"):
    syms = [s.strip().upper() for s in symbols.split(",") if s.strip()][:4]
    try:
        return news.details(eid, syms)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0]))


@app.get("/api/history", dependencies=[api])
def history(days: int = 30, date_from: str | None = None, date_to: str | None = None,
            bot_id: str | None = None, symbol: str | None = None):
    try:
        since = _parse_date(date_from) if date_from else datetime.now(timezone.utc) - timedelta(days=days)
        until = _parse_date(date_to) + timedelta(days=1) if date_to else None  # inclusive end date
    except ValueError:
        raise HTTPException(400, "Dates must be YYYY-MM-DD")
    result = build_history(broker, store.list(), since, until, bot_id or None, symbol or None)
    result["currency"] = broker.account_info().get("currency", "")
    return result


# ---------- telegram ----------
@app.post("/api/telegram/test", dependencies=[api])
def telegram_test():
    acct = broker.account_info()
    ok, msg = notifier.send_now(f"🔔 <b>Test alert</b> from Forex Bot\nBroker: {esc(broker.name)} · "
                                f"Equity {acct['equity']:,.2f} {esc(acct.get('currency', ''))}")
    if not ok:
        raise HTTPException(400, f"Telegram send failed: {msg}")
    return {"ok": True}


# ---------- strategy details / quote ----------
@app.get("/api/market/{symbol}/chart", dependencies=[api])
def market_chart(symbol: str, timeframe: str = "M15", bars: int = 500):
    """Market chart page: candles (with tick volume, the forming bar last), live price, today's range
    and the broker's order book (None when the broker doesn't publish one)."""
    if timeframe not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {timeframe}")
    n = max(50, min(int(bars), 5000))
    try:
        info = broker.symbol_info(symbol)
        tick = broker.get_tick(symbol)
        df = broker.get_bars(symbol, timeframe, n)
    except Exception as e:
        raise HTTPException(400, f"Symbol {symbol}: {e}")
    out = _frame_json(df)
    try:
        fb = broker.get_forming_bar(symbol, timeframe)
    except Exception:
        fb = None
    if fb:
        ft = int(pd.Timestamp(fb["time"]).timestamp())
        if not out["t"] or ft > out["t"][-1]:
            for k, v in (("t", ft), ("o", fb["open"]), ("h", fb["high"]), ("l", fb["low"]), ("c", fb["close"]),
                         ("v", int(fb.get("volume") or 0))):
                out[k].append(v)
    day = None
    try:
        d1 = broker.get_bars(symbol, "D1", 2)
        fd = broker.get_forming_bar(symbol, "D1")
        if fd:
            day = {"open": fd["open"], "high": fd["high"], "low": fd["low"],
                   "prev_close": float(d1["close"].iloc[-1]) if len(d1) else None}
    except Exception:
        day = None
    try:
        book = broker.market_book(symbol)
    except Exception:
        book = None
    book_src = {"source": "broker"} if book is not None else None
    pair = binance_pair(symbol)
    if not book and pair:          # crypto: Binance's free public order book, lined up with the broker's price
        try:
            book, book_src = binance.book(pair, (tick.bid + tick.ask) / 2)
        except Exception as e:
            logging.getLogger("api").info("binance book %s: %s", pair, e)
    return {"symbol": symbol, "timeframe": timeframe, "digits": info.digits, "pip": info.pip,
            "bid": tick.bid, "ask": tick.ask, "time": tick.time.isoformat(),
            "bars": out, "day": day, "book": book, "book_src": book_src, "broker": settings.broker}


@app.get("/api/market/{symbol}/flow", dependencies=[api])
def market_flow(symbol: str, timeframe: str = "M15", bars: int = 1000):
    """Real buy / sell (taker) volume per candle for crypto symbols, from Binance. Other symbols: source None,
    and the chart estimates delta from tick volume instead."""
    if timeframe not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {timeframe}")
    pair = binance_pair(symbol)
    if not pair:
        return {"source": None}
    try:
        return binance.flow(pair, timeframe, max(50, min(int(bars), 5000)))
    except Exception as e:
        logging.getLogger("api").info("binance flow %s: %s", pair, e)
        return {"source": None, "error": str(e)}


def _tick_footprint(symbol: str, timeframe: str, start: int, end: int) -> dict:
    """Footprint for symbols without public trades (forex, gold): each quote change counts as one tick of volume,
    a buy when the bid ticked up and a sell when it ticked down (an unchanged bid keeps the last direction).
    Falls back to M1 candles split by where they closed in their range when the broker has no tick history."""
    s0, e0 = pd.Timestamp(start, unit="s", tz="UTC"), pd.Timestamp(end, unit="s", tz="UTC")
    step = TIMEFRAME_SECONDS[timeframe]
    try:
        digits = int(getattr(broker.symbol_info(symbol), "digits", 5))
    except Exception:
        digits = 5
    ticks = None
    if hasattr(broker, "get_ticks_range"):
        try:
            ticks = broker.get_ticks_range(symbol, s0, e0)
        except Exception as e:
            logging.getLogger("api").info("ticks %s: %s", symbol, e)
    if ticks is not None and len(ticks):
        bid = ticks["bid"].to_numpy()
        ts = ticks.index.as_unit("s").asi8
        agg: dict = {}
        last, side = None, 1
        for t, p in zip(ts, bid):
            if last is not None and p != last:
                side = 1 if p > last else -1
            last = p
            k = (int(t) // step * step, round(float(p), digits))
            v = agg.setdefault(k, [0, 0])
            v[0 if side > 0 else 1] += 1
        keys = sorted(agg)
        px = [k[1] for k in keys]
        return {"source": "MT5 ticks", "real": False, "unit": "ticks",
                "detail": "quote changes; buy = bid ticked up, sell = bid ticked down",
                "t": [k[0] for k in keys], "h": px, "l": px, "c": px,
                "buy": [agg[k][0] for k in keys], "sell": [agg[k][1] for k in keys]}
    if timeframe == "M1":
        return {"source": None, "error": "no tick history from the broker"}
    df = broker.get_bars_range(symbol, "M1", s0, e0 - pd.Timedelta(seconds=1))
    if df is None or not len(df):
        return {"source": None, "error": "no M1 candles from the broker"}
    rng = (df["high"] - df["low"]).where(lambda r: r > 0)
    f = ((df["close"] - df["low"]) / rng).fillna(.5)
    return {"source": "MT5 M1 candles", "real": False, "unit": "ticks",
            "detail": "M1 tick volume, split by where each minute closed in its range",
            "t": [int(x) for x in df.index.as_unit("s").asi8], "h": df["high"].round(digits).tolist(),
            "l": df["low"].round(digits).tolist(), "c": df["close"].round(digits).tolist(),
            "buy": (df["volume"] * f).round(2).tolist(), "sell": (df["volume"] * (1 - f)).round(2).tolist()}


@app.get("/api/market/{symbol}/footprint", dependencies=[api])
def market_footprint(symbol: str, timeframe: str = "M15", start: int = 0, end: int = 0):
    """Footprint data for the candles from `start` to `end` (epoch seconds; end = the last candle's close time):
    small slices of volume with their price range and buy / sell split. The chart bins them into price rows.
    Crypto: real taker volume from Binance 1-second / 1-minute klines. Gold: Binance PAXG (gold-backed token) as a
    proxy, MT5 ticks if that fails. Forex: MT5 ticks (estimated)."""
    if timeframe not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {timeframe}")
    step = TIMEFRAME_SECONDS[timeframe]
    if end <= start or (end - start) // step > 60:
        raise HTTPException(400, "Footprint covers 1 to 60 candles")
    pair = binance_pair(symbol)
    try:
        if pair:
            return binance.footprint(pair, timeframe, int(start), int(end))
        if gold_pair(symbol):
            try:
                d = binance.footprint(gold_pair(symbol), timeframe, int(start), int(end))
                if d["t"]:
                    return d
            except Exception as e:
                logging.getLogger("api").info("footprint PAXG: %s", e)
        d = _tick_footprint(symbol, timeframe, int(start), int(end))
        if not d.get("source"):
            logging.getLogger("api").info("footprint %s %s: %s", symbol, timeframe, d.get("error"))
        return d
    except Exception as e:
        logging.getLogger("api").info("footprint %s: %s", symbol, e)
        return {"source": None, "error": str(e)}


@app.get("/api/market/{symbol}/strategy", dependencies=[api])
def market_strategy(symbol: str, strategy: str, timeframe: str = "M15", bars: int = 1000, params: str = ""):
    """Chart page: a strategy applied to the chart's candles: its indicator lines, and the BUY / SELL signals
    (with the strategy's own SL / TP levels when it sets them), keyed by candle time (epoch seconds, like the
    chart's bars). Closed candles only, the same data the bots and the backtester see."""
    if timeframe not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {timeframe}")
    try:
        p = json.loads(params) if params.strip() else {}
        if not isinstance(p, dict):
            raise ValueError("params must be a JSON object")
        strat = create_strategy(strategy, p)
        check_timeframe(strategy, timeframe)
        info = broker.symbol_info(symbol)
    except Exception as e:
        raise HTTPException(400, str(e))
    n = max(50, min(int(bars), 5000))
    try:
        df = broker.get_bars(symbol, timeframe, n + strat.min_bars + 50)
    except Exception as e:
        raise HTTPException(400, f"Symbol {symbol}: {e}")
    if len(df) < strat.min_bars + 2:
        raise HTTPException(400, f"Not enough history for {strategy} ({len(df)} candles, needs {strat.min_bars})")
    orders = strat.generate_orders(df)
    sig = orders["signal"] if orders is not None else strat.generate_signals(df)
    ind = strat.indicators(df)
    tail = df.iloc[-n:]
    m = len(tail)
    times = [int(t.timestamp()) for t in tail.index]

    def num(v):
        return None if v is None or v != v else round(float(v), 8)

    signals = []
    for t, v in sig.iloc[-m:].items():
        if not v:
            continue
        row = {"t": int(t.timestamp()), "side": "buy" if v > 0 else "sell", "price": num(df.at[t, "close"])}
        if orders is not None:
            row["sl"], row["tp"] = num(orders.at[t, "sl"]), num(orders.at[t, "tp"])
        signals.append(row)
    try:
        state = strat.explain_state(df, info.pip)
    except Exception:
        state = []
    try:
        pmap = strat.chart_map(df, info.pip)
    except Exception as e:
        logging.getLogger("api").info("chart map %s: %s", strategy, e)
        pmap = None
    return {"strategy": strategy, "params": strat.params, "timeframe": timeframe, "t": times, "map": pmap,
            "overlays": {k: [num(x) for x in v.iloc[-m:]] for k, v in ind.get("overlays", {}).items()},
            "panels": {k: {**{kk: vv for kk, vv in v.items() if kk != "values"}, "values": [num(x) for x in v["values"].iloc[-m:]]}
                       for k, v in ind.get("panels", {}).items()},
            "signals": signals, "state": state, "sets_own_stops": bool(strat.sets_own_stops),
            "last_closed": times[-1] if times else None}


@app.get("/api/quote/{symbol}", dependencies=[api])
def quote(symbol: str):
    """Live price + contract details used by the dashboard's trade-plan examples."""
    try:
        info = broker.symbol_info(symbol)
        tick = broker.get_tick(symbol)
    except Exception as e:
        raise HTTPException(400, f"Symbol {symbol}: {e}")
    acct = broker.account_info()
    return {"symbol": symbol, "bid": tick.bid, "ask": tick.ask, "time": tick.time.isoformat(),
            "spread_pips": round((tick.ask - tick.bid) / info.pip, 1), "digits": info.digits, "pip": info.pip,
            "pip_value_per_lot": info.pip_value_per_lot, "volume_min": info.volume_min,
            "volume_max": info.volume_max, "volume_step": info.volume_step,
            "stops_level_pips": round(info.stops_level_points * info.point / info.pip, 1),
            "equity": acct["equity"], "currency": acct.get("currency", ""),
            "poll_seconds": settings.poll_seconds, "max_open_positions": engine.max_open_positions,
            "max_daily_loss_pct": settings.max_daily_loss_pct}


@app.get("/api/atr/{symbol}", dependencies=[api])
def atr_now(symbol: str, timeframe: str = "M15", period: int = 14):
    """ATR(period) of the last closed candle, in pips (trade plan preview for ATR stops)."""
    if timeframe not in TIMEFRAME_SECONDS or not 2 <= period <= 100:
        raise HTTPException(400, "bad timeframe or period")
    try:
        info = broker.symbol_info(symbol)
        a = engine.current_atr(symbol, timeframe, period)
    except Exception as e:
        raise HTTPException(400, f"Symbol {symbol}: {e}")
    if not a:
        raise HTTPException(400, f"Not enough {timeframe} history for ATR({period})")
    return {"symbol": symbol, "timeframe": timeframe, "period": period, "atr_pips": round(a / info.pip, 2)}


class PreviewRequest(BaseModel):
    strategy: str
    params: dict = Field(default_factory=dict)
    symbol: str = "EURUSD"
    timeframe: str = Field("M15", pattern="^(M1|M5|M15|M30|H1|H4|D1)$")
    bars: int = Field(150, ge=30, le=500)


def _series(s, n):
    return [None if v != v else round(float(v), 6) for v in s.iloc[-n:]]  # v != v -> NaN


@app.post("/api/strategies/preview", dependencies=[api])
def strategy_preview(req: PreviewRequest):
    """Recent candles, indicator lines, signals and a plain-English state for the details panel."""
    try:
        strat = create_strategy(req.strategy, req.params)
        check_timeframe(req.strategy, req.timeframe)
        info = broker.symbol_info(req.symbol)
        df = broker.get_bars(req.symbol, req.timeframe, max(strat.min_bars + req.bars + 50, 1000))
    except Exception as e:
        raise HTTPException(400, str(e))
    if len(df) < strat.min_bars + 2:
        raise HTTPException(400, f"Not enough history ({len(df)} bars)")
    n = min(req.bars, len(df))
    sig = strat.generate_signals(df)
    ind = strat.indicators(df)
    tf = pd.Timedelta(seconds=TIMEFRAME_SECONDS[req.timeframe])
    tail = df.iloc[-n:]
    all_hits = sig[sig != 0]
    days = max((df.index[-1] - df.index[0]).total_seconds() / 86400, 1e-9)
    return {
        "times": [t.isoformat() for t in tail.index],
        "close": _series(tail["close"], n), "high": _series(tail["high"], n), "low": _series(tail["low"], n),
        "overlays": {k: _series(v, n) for k, v in ind.get("overlays", {}).items()},
        "panels": {k: {**{kk: vv for kk, vv in v.items() if kk != "values"}, "values": _series(v["values"], n)}
                   for k, v in ind.get("panels", {}).items()},
        "signals": [{"i": int(tail.index.get_loc(t)), "time": t.isoformat(), "side": "buy" if v > 0 else "sell",
                     "price": float(tail["close"].loc[t])} for t, v in sig.iloc[-n:].items() if v != 0],
        "recent": [{"time": t.isoformat(), "side": "buy" if v > 0 else "sell"} for t, v in all_hits.tail(8).items()][::-1],
        "signals_per_day": round(len(all_hits) / days, 2), "history_days": round(days, 1),
        "state": strat.explain_state(df, info.pip),
        "last_closed_bar": df.index[-1].isoformat(),
        "next_evaluation": (df.index[-1] + 2 * tf).isoformat(),
        "timeframe_minutes": int(tf.total_seconds() // 60),
        "time_note": "IST",  # all bar times are real UTC; the browser shows them in IST
    }


@app.post("/api/strategies/stops", dependencies=[api])
def strategy_stops(req: PreviewRequest):
    """SL / TP (pips) a strategy that sets its own stops would use for a trade entered now (trade plan preview)."""
    try:
        strat = create_strategy(req.strategy, req.params)
        info = broker.symbol_info(req.symbol)
        if not getattr(strat, "sets_own_stops", False):
            return {"available": False}
        df = broker.get_bars(req.symbol, req.timeframe, strat.min_bars + 50)
        p = strat.plan_stops(df) if len(df) >= 20 else None
    except Exception as e:
        raise HTTPException(400, str(e))
    if not p:
        return {"available": False}
    pip = info.pip
    return {"available": True, "sl_pips": round(p["sl"] / pip, 1), "tp_pips": round(p["tp"] / pip, 1) if p.get("tp") else None,
            "atr_pips": round(p["atr"] / pip, 1) if p.get("atr") else None, "how": p.get("how", ""),
            "timeframe": req.timeframe, "bar": df.index[-1].isoformat()}


# ---------- ideas / recommendations / advisor ----------
class IdeasRequest(BaseModel):
    ideas: list[str] = Field(default_factory=list)
    bot_id: str | None = None
    settings: BotSettings | None = None   # the New-bot form, when no bot is chosen
    note: str = ""


def _settings_for(req: IdeasRequest) -> tuple[dict, BotConfig | None]:
    if req.bot_id:
        bot = store.get(req.bot_id)
        if not bot:
            raise HTTPException(404, "Bot not found")
        return bot.model_dump(), bot
    if req.settings is None:
        raise HTTPException(400, "Choose a bot or fill in the New bot form")
    return req.settings.model_dump(), None


def _save_bot_settings(bot: BotConfig, new: dict) -> BotConfig:
    fields = BotSettings.model_fields.keys()
    s = BotSettings(**{k: v for k, v in new.items() if k in fields})
    _validate(s)
    updated = store.update(bot.id, s)
    engine.forget_bot(bot.id)
    return updated


@app.get("/api/ideas", dependencies=[api])
def ideas(strategy: str):
    return ideas_for(strategy)


@app.post("/api/ideas/test", dependencies=[api])
def ideas_test(req: IdeasRequest):
    s, _ = _settings_for(req)
    try:
        return advisor.test_ideas(s, req.ideas)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/ideas/apply", dependencies=[api])
def ideas_apply(req: IdeasRequest):
    """Apply ideas to a bot (saved + logged) or return the changed settings for the New-bot form."""
    if not req.ideas:
        raise HTTPException(400, "Select at least one idea")
    s, bot = _settings_for(req)
    try:
        t = advisor.test_ideas(s, req.ideas)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if bot is None:
        return {"settings": t["settings"], "test": t}
    updated = _save_bot_settings(bot, t["settings"])
    titles = [i["title"] for i in ideas_for(bot.strategy) if i["id"] in req.ideas]
    rec = advisor.recs.add(strategy=bot.strategy, bot_id=bot.id, bot_name=bot.name, symbol=bot.symbol,
                           timeframe=bot.timeframe, source="manual", kind="applied", severity="info",
                           title=f"{bot.name}: applied {', '.join(titles)}", detail=req.note or "Applied from the ideas list.",
                           evidence=[], metrics={"before": t["before"], "after": t["after"]}, refs=[],
                           action={"bot_id": bot.id, "ideas": req.ideas, "changes": t["changes"]})
    advisor.recs.set_status(rec["id"], "applied", "applied by user",
                            applied={"time": rec["created"], "before": s, "after": t["settings"], "changes": t["changes"]})
    for it in advisor.recs.items():   # matching open recommendations are now done
        if it.get("bot_id") == bot.id and it["status"] == "new" and it.get("action", {}).get("ideas") \
                and set(it["action"]["ideas"]) <= set(req.ideas):
            advisor.recs.set_status(it["id"], "applied", f"applied together with entry {rec['id']}")
    notifier.send(f"🛠 <b>{esc(bot.name)}</b>: applied {esc(', '.join(titles))}")
    return {"bot": updated, "rec": advisor.recs.get(rec["id"]), "test": t}


def _applied_entries(bot_id: str) -> list[dict]:
    """Log entries that applied ideas to this bot and are still in effect (newest first)."""
    return [i for i in advisor.recs.items() if i.get("bot_id") == bot_id and i["status"] == "applied"
            and (i.get("action") or {}).get("ideas")]


def applied_ideas(bot_id: str) -> list[str]:
    out = []
    for it in _applied_entries(bot_id):
        for iid in it["action"]["ideas"]:
            if iid not in it.get("removed_ideas", []) and iid not in out:
                out.append(iid)
    return out


@app.get("/api/ideas/applied", dependencies=[api])
def ideas_applied(bot_id: str):
    return applied_ideas(bot_id)


@app.post("/api/ideas/remove", dependencies=[api])
def ideas_remove(req: IdeasRequest):
    """Remove applied ideas from a bot: only the settings each idea changed go back to their earlier values."""
    if not req.ideas:
        raise HTTPException(400, "Select at least one applied idea to remove")
    if not req.bot_id:
        raise HTTPException(400, "Choose a bot (for the New bot form, just edit the fields)")
    bot = store.get(req.bot_id)
    if not bot:
        raise HTTPException(404, "Bot not found")
    current = bot.model_dump()
    defaults = {**BotSettings(strategy=bot.strategy).model_dump(),
                "params": dict(next(s["default_params"] for s in _with_presets(list_strategies()) if s["name"] == bot.strategy))}
    entries = _applied_entries(bot.id)
    new, problems, touched = current, [], []
    for iid in req.ideas:
        idea = get_idea(bot.strategy, iid)
        if not idea:
            raise HTTPException(400, f"Unknown idea {iid!r}")
        src = next((e for e in entries if iid in e["action"]["ideas"] and iid not in e.get("removed_ideas", [])
                    and (e.get("applied") or {}).get("before")), None)
        new, missing = restore_fields(new, idea_fields(idea["change"]), (src or {}).get("applied", {}).get("before"), defaults)
        if missing:
            problems.append(f"{idea['title']}: no record of the earlier {', '.join(missing)}. Set them in the bot form")
        touched.append((iid, idea["title"], src))
    changes = diff_settings(current, new)
    if not changes and not problems:
        raise HTTPException(400, "Nothing to remove: these ideas are not in effect on this bot")
    if changes:
        _save_bot_settings(bot, new)
    titles = [t for _, t, _ in touched]
    rec = advisor.recs.add(strategy=bot.strategy, bot_id=bot.id, bot_name=bot.name, symbol=bot.symbol,
                           timeframe=bot.timeframe, source="manual", kind="removed", severity="info",
                           title=f"{bot.name}: removed {', '.join(titles)}",
                           detail="Removed from the ideas list; the settings these ideas changed were restored.",
                           evidence=problems, metrics={}, refs=[], action={"bot_id": bot.id, "ideas": [], "changes": changes},
                           removed=list(req.ideas))
    advisor.recs.set_status(rec["id"], "applied", "removed by user",
                            applied={"time": rec["created"], "before": current, "after": new, "changes": changes})
    for iid, title, _ in touched:      # mark the idea as removed on every entry that applied it
        for e in entries:
            if iid in e["action"]["ideas"] and iid not in e.get("removed_ideas", []):
                e.setdefault("removed_ideas", []).append(iid)
                left = [x for x in e["action"]["ideas"] if x not in e["removed_ideas"]]
                e.setdefault("removed_by", {})[iid] = rec["id"]
                if left:
                    e["history"].append({"time": rec["created"], "event": "idea removed", "note": f"{title} (entry {rec['id']})"})
                    advisor.recs._save()
                else:
                    advisor.recs.set_status(e["id"], "reverted", f"all its ideas removed (entry {rec['id']})",
                                            reverted_by=rec["id"])
    notifier.send(f"↩️ <b>{esc(bot.name)}</b>: removed {esc(', '.join(titles))}")
    return {"bot": store.get(bot.id), "rec": advisor.recs.get(rec["id"]), "changes": changes, "problems": problems,
            "applied": applied_ideas(bot.id)}


@app.get("/api/recommendations", dependencies=[api])
def recommendations(status: str | None = None, strategy: str | None = None, bot_id: str | None = None,
                    source: str | None = None):
    out = advisor.recs.items()
    for k, v in (("status", status), ("strategy", strategy), ("bot_id", bot_id), ("source", source)):
        if v:
            out = [i for i in out if i.get(k) == v]
    return out


@app.post("/api/recommendations/{rec_id}/apply", dependencies=[api])
def recommendation_apply(rec_id: str):
    it = advisor.recs.get(rec_id)
    if not it:
        raise HTTPException(404, "Recommendation not found")
    if it["status"] == "applied":
        raise HTTPException(400, "Already applied")
    act = it.get("action") or {}
    if act.get("new_bot"):
        nb = BotSettings(**{k: v for k, v in act["new_bot"].items() if k in BotSettings.model_fields})
        _validate(nb)
        created = store.create(nb)
        return advisor.recs.set_status(rec_id, "applied", f"created stopped bot '{created.name}' ({created.id})",
                                       applied={"time": datetime.now(timezone.utc).isoformat(), "created_bot": created.id})
    bot = store.get(act.get("bot_id") or "")
    if not bot:
        raise HTTPException(400, "This recommendation has nothing to apply automatically (information only)")
    before = bot.model_dump()
    if act.get("ideas"):
        t = advisor.test_ideas(before, act["ideas"])
        after = t["settings"]
    elif act.get("changes"):
        after = {**before, **{k: v["to"] for k, v in act["changes"].items()}}
    else:
        raise HTTPException(400, "This recommendation is information only: nothing to apply")
    _save_bot_settings(bot, after)
    notifier.send(f"🛠 <b>{esc(bot.name)}</b>: applied recommendation: {esc(it['title'])}")
    return advisor.recs.set_status(rec_id, "applied", "applied by user", applied={
        "time": datetime.now(timezone.utc).isoformat(), "before": before, "after": after,
        "changes": diff_settings(before, after)})


@app.post("/api/recommendations/{rec_id}/dismiss", dependencies=[api])
def recommendation_dismiss(rec_id: str, note: str = ""):
    it = advisor.recs.set_status(rec_id, "dismissed", note or "dismissed by user")
    if not it:
        raise HTTPException(404, "Recommendation not found")
    return it


@app.post("/api/recommendations/{rec_id}/revert", dependencies=[api])
def recommendation_revert(rec_id: str):
    it = advisor.recs.get(rec_id)
    if not it or it["status"] != "applied" or not it.get("applied"):
        raise HTTPException(400, "Only applied recommendations can be undone")
    ap = it["applied"]
    if ap.get("created_bot"):
        b = store.get(ap["created_bot"])
        if b and b.enabled:
            raise HTTPException(400, "Stop the created bot first, then undo")
        if b:
            store.delete(b.id)
            engine.forget_bot(b.id)
        return advisor.recs.set_status(rec_id, "reverted", "created bot deleted")
    bot = store.get(it.get("bot_id") or "")
    if not bot:
        raise HTTPException(400, "The bot no longer exists")
    cur = bot.model_dump()
    restored = {**cur, **{k: v["from"] for k, v in ap["changes"].items()}}
    _save_bot_settings(bot, restored)
    if it.get("kind") == "removed":     # undoing a removal: those ideas are in effect again
        for e in advisor.recs.items():
            by = e.get("removed_by") or {}
            back = [i for i, r in by.items() if r == rec_id]
            if not back:
                continue
            e["removed_ideas"] = [i for i in e.get("removed_ideas", []) if i not in back]
            for i in back:
                by.pop(i)
            if e["status"] == "reverted" and e.get("reverted_by") == rec_id:
                advisor.recs.set_status(e["id"], "applied", f"removal {rec_id} undone", reverted_by=None)
            else:
                e["history"].append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                     "event": "idea restored", "note": f"removal {rec_id} undone"})
                advisor.recs._save()
    return advisor.recs.set_status(rec_id, "reverted", "settings restored: " + ", ".join(ap["changes"]))


@app.post("/api/advisor/run", dependencies=[api])
def advisor_run():
    return {"started": advisor.run_async(), "running": True}


@app.get("/api/advisor/skips", dependencies=[api])
def advisor_skips(limit: int = 200):
    return list(engine.skips)[-limit:][::-1]


@app.get("/api/advisor/status", dependencies=[api])
def advisor_status():
    items = advisor.recs.items()
    counts = {}
    for i in items:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    return {"running": advisor.running, "last_run": advisor.last_run, "every_hours": settings.advisor_hours,
            "counts": counts, "runs": advisor.recs.data["runs"][:10], "skips": len(engine.skips)}


# ---------- AI assistant (floating chat) ----------
class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[dict] = Field(default_factory=list)   # [{"role": "user"|"assistant", "text": "..."}]
    context: str = Field("", max_length=500)             # page the user is on (strategy, chart, ...)


@app.get("/api/chat/status", dependencies=[api])
def chat_status():
    return {"enabled": app_settings.get("assistant_enabled"), "configured": assistant.configured, "model": CHAT_MODEL}


@app.post("/api/chat", dependencies=[api])
def chat(req: ChatRequest):
    """Server-sent events: {"type":"tool",...} for each data lookup, then {"type":"answer","text":...} or an error."""
    if not app_settings.get("assistant_enabled"):
        raise HTTPException(403, "The AI assistant is turned off. Turn it on in Settings.")
    def gen():
        for ev in assistant.chat_events(req.history, req.message, req.context):
            yield f"data: {json.dumps(ev, default=str)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ---------- backtest ----------
class LimitsReq(BaseModel):
    max_open_positions: int = Field(ge=1, le=500)


@app.put("/api/limits", dependencies=[api])
def set_limits(req: LimitsReq):
    """Account-wide limits, set by the admin from the gateway's Admin page (members can't reach this path)."""
    with engine._lock:
        engine.max_open_positions = req.max_open_positions
    engine._event("info", f"Max open positions for this account set to {req.max_open_positions}")
    return {"max_open_positions": engine.max_open_positions}


class BacktestRequest(BaseModel):
    _no_null = model_validator(mode="before")(classmethod(drop_empty_required))
    strategy: str = "sma_cross"
    params: dict = Field(default_factory=dict)
    source: str = Field("broker", pattern="^(broker|csv)$")
    symbol: str = "EURUSD"
    timeframe: str = "M15"
    bars: int = Field(5000, ge=100, le=100_000)
    # optional test period, as IST calendar days (YYYY-MM-DD); empty = the last `bars` candles
    start: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    csv_file: str | None = Field(None, description="File name inside DATA_DIR")
    sl_pips: float = 20
    tp_pips: float | None = 40
    trail_pips: float | None = 15
    trail_activation_pips: float = 10
    trail_step_pips: float = 1
    spread_pips: float | None = Field(None, ge=0, description="Empty = use the symbol's live spread")
    commission_pips: float = 0.0
    lots: float = 1.0
    max_positions: int = Field(1, ge=1, le=50)   # used by multi-position strategies (grid)
    close_on_opposite: bool = True
    trade_hours: str | None = None
    max_hold_bars: int | None = Field(None, ge=1)
    breakeven_r: float | None = Field(None, gt=0)
    stop_mode: str = Field("pips", pattern="^(pips|money|atr)$")
    atr_period: int = Field(14, ge=2, le=100)
    sl_atr: float = Field(1.5, gt=0, le=20)
    rr: float | None = Field(2.0, gt=0, le=20)
    trail_start_r: float | None = Field(1.5, ge=0, le=20)
    sl_money: float = Field(5, gt=0)
    tp_money: float | None = Field(None, gt=0)
    trail_start_money: float | None = Field(None, gt=0)
    trail_lock_money: float = Field(0, ge=0)
    trail_step_money: float = Field(0, ge=0)
    trail_atr: float | None = Field(None, gt=0, le=20)
    trail_atr_start: float = Field(1.0, ge=0, le=20)
    initial_balance: float = Field(200.0, gt=0, le=100_000_000)
    risk_percent: float | None = Field(None, gt=0, le=10)


@app.post("/api/backtest", dependencies=[api])
def backtest(req: BacktestRequest):
    try:
        strat = create_strategy(req.strategy, req.params)
        if req.source == "broker":
            check_timeframe(req.strategy, req.timeframe)
    except ValueError as e:
        raise HTTPException(400, str(e))
    info = broker.symbol_info(req.symbol)
    if req.source == "csv":
        if not req.csv_file:
            raise HTTPException(400, "csv_file required")
        path = (settings.data_dir / req.csv_file).resolve()
        if settings.data_dir not in path.parents or not path.exists():
            raise HTTPException(400, "csv_file must be an existing file inside DATA_DIR")
        df = load_csv(path)
    elif req.start:
        # a date range: the candles inside it are tested; the strategy's warm-up is loaded from before it
        s0, e0 = _bt_window(req)
        tf_s = TIMEFRAME_SECONDS[req.timeframe]
        warm_span = pd.Timedelta(seconds=(strat.min_bars + 2) * tf_s * 1.5) + pd.Timedelta(days=5)   # weekends, holidays
        try:
            df = broker.get_bars_range(req.symbol, req.timeframe, s0 - warm_span, e0)
        except Exception as e:
            raise HTTPException(400, f"Could not load {req.symbol} {req.timeframe} history: {e}")
    else:
        # `bars` = candles to test; the strategy's warm-up (e.g. 220 days for a daily SMA 200) is loaded on top
        df = broker.get_bars(req.symbol, req.timeframe, req.bars + strat.min_bars + 2)
    trade_from = None
    if req.start:
        s0, e0 = _bt_window(req)
        if req.source == "csv":
            df = df[df.index <= e0]
        inside = df[df.index >= s0]
        if inside.empty:
            raise HTTPException(400, f"No {req.timeframe} candles between {_dmy(s0)} and {_dmy(e0)} IST in the history.")
        if len(inside) > 300_000:
            raise HTTPException(400, f"That period has {len(inside):,} {req.timeframe} candles; pick a shorter period or a larger timeframe.")
        warm = df[df.index < s0].tail(strat.min_bars + 2)
        df = pd.concat([warm, inside])
        trade_from = inside.index[0]
    if len(df) < strat.min_bars + 2:
        raise HTTPException(400, f"Only {len(df)} candles of {info.name} {req.timeframe} history available; "
                                 f"{req.strategy} needs {strat.min_bars + 2} before its first signal. Raise MT5's "
                                 f"Tools → Options → Charts → 'Max bars in chart', or scroll the {req.timeframe} chart "
                                 f"back in MT5 to download more.")
    spread = _bt_spread(req, info)
    cfg = _bt_config(req, info, spread)
    cfg.trade_from = trade_from
    try:
        result = run_backtest(df, strat, cfg)
    except ValueError as e:  # e.g. bad trade_hours
        raise HTTPException(400, str(e))
    tested = df[df.index >= trade_from] if trade_from is not None else df
    result["bars"] = len(tested)
    result["period"] = [tested.index[0].isoformat(), tested.index[-1].isoformat()]
    if trade_from is not None:
        result["warmup_bars"] = len(df) - len(tested)
        notes = []
        s0 = _bt_window(req)[0]
        if trade_from - s0 > pd.Timedelta(days=3):
            notes.append(f"The {req.timeframe} history only starts on {_dmy(trade_from)}, after your From date.")
        if result["warmup_bars"] < strat.min_bars + 2:
            notes.append(f"Only {result['warmup_bars']} warm-up candles were available before {_dmy(trade_from)} "
                         f"(the strategy wants {strat.min_bars + 2}), so its first signals may come late.")
        if notes:
            result["warning"] = " ".join(notes)
    result["symbol"] = info.name
    result["spread_pips"] = spread
    result["pip"] = info.pip
    result["digits"] = info.digits
    return result


IST = "Asia/Kolkata"


def _dmy(t) -> str:
    return pd.Timestamp(t).tz_convert(IST).strftime("%d-%m-%Y")


def _bt_window(req: BacktestRequest) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Start (00:00 IST of `start`) and end (23:59:59 IST of `end`, at most now) as UTC timestamps."""
    try:
        s0 = pd.Timestamp(req.start).tz_localize(IST).tz_convert("UTC")
        e0 = (pd.Timestamp(req.end).tz_localize(IST) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)).tz_convert("UTC") \
            if req.end else pd.Timestamp.now(tz="UTC")
    except ValueError:
        raise HTTPException(400, "Invalid date")
    e0 = min(e0, pd.Timestamp.now(tz="UTC"))
    if s0 >= e0:
        raise HTTPException(400, "The start date must be before the end date (and not in the future)")
    return s0, e0


def _bt_spread(req: BacktestRequest, info) -> float:
    if req.spread_pips is not None:
        return req.spread_pips
    tick = broker.get_tick(req.symbol)          # default: the symbol's live spread (~1 pip EURUSD, ~25 pips XAUUSD)
    return round((tick.ask - tick.bid) / info.pip, 1)


def _bt_config(req: BacktestRequest, info, spread: float) -> BacktestConfig:
    return BacktestConfig(sl_pips=req.sl_pips, tp_pips=req.tp_pips, trail_pips=req.trail_pips,
                         trail_activation_pips=req.trail_activation_pips, trail_step_pips=req.trail_step_pips,
                         spread_pips=spread, commission_pips=req.commission_pips, pip=info.pip,
                         pip_value_per_lot=info.pip_value_per_lot or 10.0, lots=req.lots,
                         close_on_opposite=req.close_on_opposite, trade_hours=req.trade_hours or None,
                         max_hold_bars=req.max_hold_bars, breakeven_r=req.breakeven_r,
                         stop_mode=req.stop_mode, sl_money=req.sl_money, tp_money=req.tp_money,
                         atr_period=req.atr_period, sl_atr=req.sl_atr, rr=req.rr, trail_start_r=req.trail_start_r,
                         trail_start_money=req.trail_start_money, trail_lock_money=req.trail_lock_money,
                         trail_step_money=req.trail_step_money, trail_atr=req.trail_atr,
                         trail_atr_start=req.trail_atr_start, initial_balance=req.initial_balance,
                         risk_percent=req.risk_percent, volume_min=info.volume_min or 0.01,
                         volume_step=info.volume_step or 0.01, volume_max=info.volume_max or 100.0,
                         max_positions=req.max_positions)


class BacktestTradeRequest(BacktestRequest):
    trade: dict                      # one row of the backtest's "trades"
    chart_timeframe: str | None = None


@app.post("/api/backtest/trade-chart", dependencies=[api])
def backtest_trade_chart(req: BacktestTradeRequest):
    """The trade panel for one BACKTEST trade: candles + the strategy's indicators and signals, entry / exit / SL /
    TP / trailing, and a review of why it lost (or what it left) with the setting that would address it.
    Same shape as /api/history/{id}/chart, mode "backtest"."""
    from app.backtest import money_to_pips
    from app.models import ATR_TRAIL_STEP
    from app.trade_review import review
    t = req.trade
    try:
        strat = create_strategy(req.strategy, req.params)
        t_in, t_out = pd.Timestamp(t["entry_time"]), pd.Timestamp(t["exit_time"])
        side = Side(t["side"])
        entry, exit_px = float(t["entry"]), float(t["exit"])
    except (KeyError, ValueError, TypeError) as e:
        raise HTTPException(400, f"Bad trade: {e}")
    tf = req.timeframe
    view_tf = req.chart_timeframe or tf
    if view_tf not in TIMEFRAME_SECONDS:
        raise HTTPException(400, f"Unknown timeframe {view_tf}")
    info = broker.symbol_info(req.symbol)
    tf_delta = pd.Timedelta(seconds=TIMEFRAME_SECONDS[tf])
    if (t_out - t_in) / tf_delta > 4000:
        raise HTTPException(400, "The trade spans too many candles to draw")
    warm = strat.min_bars + 50
    start, end = t_in - tf_delta * (100 + warm), t_out + tf_delta * 40
    if req.source == "csv":
        path = (settings.data_dir / (req.csv_file or "")).resolve()
        if settings.data_dir not in path.parents or not path.exists():
            raise HTTPException(400, "csv_file must be an existing file inside DATA_DIR")
        df = load_csv(path)
        df = df[(df.index >= start) & (df.index <= end)]
    else:
        df = broker.get_bars_range(req.symbol, tf, start, end)
    if df.empty:
        raise HTTPException(400, f"No {tf} price history for {req.symbol} around this trade")
    entry_i = int(df.index.searchsorted(t_in))
    exit_i = min(int(df.index.searchsorted(t_out)), len(df) - 1)
    spread = _bt_spread(req, info)
    cfg = _bt_config(req, info, spread)
    if cfg.stop_mode == "money":
        cfg = money_to_pips(cfg)
    elif cfg.stop_mode == "atr" and t.get("sl0") is not None:
        # ATR stops -> this trade's stops in pips (its initial risk fixes the ATR it was opened with)
        from dataclasses import replace
        risk = abs(float(t["entry"]) - float(t["sl0"])) / info.pip
        a = risk / cfg.sl_atr
        trail = bool(cfg.trail_atr) and cfg.trail_start_r is not None
        cfg = replace(cfg, stop_mode="pips", sl_pips=risk, tp_pips=cfg.rr * risk if cfg.rr else None,
                      trail_pips=cfg.trail_atr * a if trail else None,
                      trail_activation_pips=cfg.trail_start_r * risk if trail else 0,
                      trail_step_pips=0.1 * a if trail else 0, trail_atr=None)
    rv = review(t, df, entry_i, exit_i, info.pip, spread, req.strategy, req.params, cfg)

    # what to draw: the trade's timeframe (or a higher one picked in the panel), from 80 candles before entry
    vdf = df if view_tf == tf else df.resample(f"{TIMEFRAME_SECONDS[view_tf]}s", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    v_delta = pd.Timedelta(seconds=TIMEFRAME_SECONDS[view_tf])
    show_from = t_in - v_delta * 80
    n = max(10, int((vdf.index >= show_from).sum()))
    tail = vdf.iloc[-n:]
    overlays, panels, signals = {}, {}, []
    if view_tf == tf and len(df) >= strat.min_bars + 2:
        try:
            ind = strat.indicators(df)
            overlays = {k: _series(v, n) for k, v in ind.get("overlays", {}).items()}
            panels = {k: {**{kk: vv for kk, vv in v.items() if kk != "values"}, "values": _series(v["values"], n)}
                      for k, v in ind.get("panels", {}).items()}
            sig = strat.generate_signals(df).iloc[-n:]
            signals = [{"i": int(i), "side": "buy" if v > 0 else "sell"} for i, v in enumerate(sig.to_numpy()) if v != 0]
        except Exception:
            pass
    v_entry = int(tail.index.searchsorted(t_in, side="right")) - 1
    v_exit = min(int(tail.index.searchsorted(t_out, side="right")) - 1, n - 1)

    # trailing replay on candle closes (the backtester's own rule)
    sign = 1 if side == Side.BUY else -1
    trail = None
    if cfg.trail_atr:
        a = float(atr(df, 14).iloc[max(entry_i - 1, 0)])
        dist, act, step = cfg.trail_atr * a, cfg.trail_atr_start * a, ATR_TRAIL_STEP * a
    elif cfg.trail_pips:
        dist, act, step = cfg.trail_pips * info.pip, cfg.trail_activation_pips * info.pip, cfg.trail_step_pips * info.pip
    else:
        dist = None
    if dist:
        est, sl, best = [], t.get("sl0"), 0.0
        for i in range(max(v_entry, 0), v_exit + 1):
            c = float(tail["close"].iloc[i])
            best = max(best, sign * (c - entry))
            new = compute_trailing_sl(side, entry, c, sl, dist, act, step)
            if new is not None:
                sl = new
            est.append({"i": i, "sl": None if sl is None else round(sl, info.digits)})
        p = lambda x: round(x / info.pip, 1)  # noqa: E731
        trail = {"distance": dist, "activation": act, "step": step, "pips": p(dist), "activation_pips": p(act),
                 "step_pips": p(step), "activation_price": round(entry + sign * act, info.digits),
                 "active": (t.get("mfe_pips") or 0) * info.pip >= act, "next_sl": None, "estimate": est,
                 "atr": bool(cfg.trail_atr)}
    profit = float(t.get("profit") or 0)
    return {
        "mode": "backtest", "symbol": info.name, "timeframe": view_tf, "trade_timeframe": tf,
        "digits": info.digits, "pip": info.pip, "pip_value_per_lot": info.pip_value_per_lot,
        "bot": {"name": "Backtest", "strategy": req.strategy, "sl_pips": cfg.sl_pips, "tp_pips": cfg.tp_pips,
                "close_on_opposite": cfg.close_on_opposite},
        "sets_own_stops": bool(strat.sets_own_stops),
        "times": [x.isoformat() for x in tail.index],
        "open": _series(tail["open"], n), "high": _series(tail["high"], n),
        "low": _series(tail["low"], n), "close": _series(tail["close"], n),
        "forming": None, "overlays": overlays, "panels": panels, "signals": signals, "state": [],
        "position": {"ticket": 0, "symbol": info.name, "side": side.value, "volume": t.get("lots") or cfg.lots, "open_price": entry,
                     "open_time": t_in.isoformat(), "magic": 0, "sl": t.get("sl"), "tp": t.get("tp"),
                     "initial_sl": t.get("sl0"), "initial_sl_actual": True, "current_price": exit_px,
                     "profit": profit, "pips": float(t["pips"])},
        "closed": {"close_time": t_out.isoformat(), "close_price": exit_px, "reason": t["reason"], "commission": 0,
                   "swap": 0, "comment": "", "duration_min": round((t_out - t_in).total_seconds() / 60, 1),
                   "mfe_pips": t.get("mfe_pips"), "mae_pips": t.get("mae_pips"), "exit_index": v_exit},
        "tick": None, "trail": trail, "sl_log": [], "review": rv, "spread_pips": spread,
        "score": t.get("score"), "engine": t.get("engine"),
        "currency": broker.account_info().get("currency", ""),
    }
