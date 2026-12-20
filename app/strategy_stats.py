"""Reference backtest per strategy for the strategy cards on the Strategies page.

Each strategy is tested on one symbol, on its best-rated timeframe from the Timeframe tips (advice.py), with
the params and ATR-sized stops those tips recommend. Sizing is 1% risk per trade on a $10,000 start, so the
returns show the strategy rather than lot rounding. Results are cached on disk for CACHE_SEC and rebuilt in
one background thread.
"""
import json
import logging
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest
from app.strategies import create_strategy, list_strategies, strategy_class
from app.strategies.base import symbol_advice

log = logging.getLogger(__name__)

CACHE_SEC = 6 * 3600
START = 10_000.0
RISK_PCT = 1.0
RANK = {"good": 0, "ok": 1, "weak": 2, "avoid": 3}
TF_PREF = ["H1", "H4", "M30", "D1", "M15", "M5", "M1"]
BARS = {"M1": 20000, "M5": 50000, "M15": 40000, "M30": 30000, "H1": 25000, "H4": 10000, "D1": 3000}


def pick_timeframe(s: dict, symbol: str | None = None) -> tuple[str, dict]:
    """Best-rated timeframe from the Timeframe tips for that symbol (ties: H1 first), else H1 or the strategy's
    first allowed."""
    allowed = s.get("timeframes") or TF_PREF
    adv = {tf: a for tf, a in symbol_advice(s, symbol)[0].items() if tf in allowed}
    if adv:
        tf = min(adv, key=lambda t: (RANK.get(adv[t].get("rating"), 9), TF_PREF.index(t) if t in TF_PREF else 9))
        return tf, adv[tf]
    return ("H1" if "H1" in allowed else allowed[0]), {}


def summarise(result: dict, years: float) -> dict:
    """Card numbers from a backtest result."""
    st, trades = result["stats"], result["trades"]
    out = {"trades": len(trades), "buys": sum(t["side"] == "buy" for t in trades),
           "sells": sum(t["side"] == "sell" for t in trades)}
    if not trades:
        return out
    prof = np.array([float(t["profit"]) for t in trades])
    wins, losses = prof[prof > 0], prof[prof <= 0]
    final = START + prof.sum()
    out.update({
        "return_pct": round(float(100 * (final / START - 1)), 1),
        "annual_pct": round(float(100 * ((final / START) ** (1 / years) - 1)), 2) if years > 0 and final > 0 else None,
        "wins": int(len(wins)), "losses": int(len(losses)),
        "win_rate_pct": round(100 * len(wins) / len(prof), 1),
        "pl_ratio": round(float(wins.mean() / -losses.mean()), 2) if len(wins) and len(losses) and losses.mean() < 0 else None,
        "profit_factor": round(float(wins.sum() / -losses.sum()), 2) if losses.sum() < 0 else None,
        "max_dd_pct": st.get("max_drawdown_pct"),
    })
    # today (UTC): trades that closed today, against the balance before the first of them
    today = pd.Timestamp.now(tz="UTC").normalize()
    ex = pd.to_datetime([t["exit_time"] for t in trades], utc=True)
    k = np.flatnonzero(ex >= today)
    before = START + prof[:k[0]].sum() if len(k) else final
    out["today_trades"] = int(len(k))
    out["today_pct"] = round(float(100 * prof[k].sum() / before), 2) if len(k) and before > 0 else 0.0
    # equity curve, at most 60 points
    eq = START + np.cumsum(prof)
    idx = np.unique(np.linspace(0, len(eq) - 1, min(60, len(eq))).round().astype(int))
    out["curve"] = [round(float(START), 2)] + [round(float(eq[i]), 2) for i in idx]
    return out


class StrategyStats:
    def __init__(self, data_dir: Path, broker):
        self.path = Path(data_dir) / "strategy_stats.json"
        self.broker = broker
        self._lock = threading.Lock()
        self._busy: set[str] = set()
        try:
            self._cache = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self._cache = {}

    def get(self, symbol: str, refresh: bool = False) -> dict:
        symbol = symbol.strip().upper()
        strats = {s["name"]: s for s in list_strategies()}
        now = time.time()

        def outdated(n, v):  # also rebuild when the Timeframe tips now point to another timeframe or params
            tf, adv = pick_timeframe(strats[n], symbol)
            return v.get("tf") != tf or v.get("params", {}) != {k: x for k, x in (adv.get("params") or {}).items()
                                                                if k in strats[n]["default_params"]}
        with self._lock:
            items = {n: self._cache.get(f"{symbol}|{n}") for n in strats}
            stale = [n for n, v in items.items() if refresh or not v or now - v.get("at", 0) > CACHE_SEC
                     or (not v.get("error") and outdated(n, v))]
            building = symbol in self._busy
            if stale and not building:
                self._busy.add(symbol)
                threading.Thread(target=self._build, args=(symbol, stale), daemon=True).start()
                building = True
        return {"symbol": symbol, "building": building, "start_balance": START, "risk_pct": RISK_PCT,
                "items": {n: v for n, v in items.items() if v}}

    def _build(self, symbol: str, names: list[str]) -> None:
        try:
            info = self.broker.symbol_info(symbol)
            try:
                tick = self.broker.get_tick(symbol)
                spread = round(float(tick.ask - tick.bid) / info.pip, 1)
            except Exception:
                spread = 2.0
            by_name = {s["name"]: s for s in list_strategies()}
            frames: dict[str, pd.DataFrame] = {}
            for n in names:
                try:
                    v = self._one(symbol, by_name[n], info, spread, frames)
                except Exception as e:  # one strategy failing must not stop the others
                    log.warning("strategy stats %s %s: %s", symbol, n, e)
                    v = {"error": str(e)[:200]}
                v["at"] = time.time()
                with self._lock:
                    self._cache[f"{symbol}|{n}"] = v
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(self._cache), encoding="utf-8")
                    tmp.replace(self.path)
        finally:
            with self._lock:
                self._busy.discard(symbol)

    def _bars(self, symbol, tf, frames):
        if tf not in frames:
            df = None
            for n in (BARS.get(tf, 20000), 10000, 5000, 2000):
                df = self.broker.get_bars(symbol, tf, n)
                if len(df):
                    break
            frames[tf] = df
        return frames[tf]

    def _one(self, symbol, s, info, spread, frames) -> dict:
        tf, adv = pick_timeframe(s, symbol)
        params = {k: v for k, v in (adv.get("params") or {}).items() if k in s["default_params"]}
        try:
            strat = create_strategy(s["name"], params)
        except ValueError:
            params, strat = {}, create_strategy(s["name"])
        df = self._bars(symbol, tf, frames)
        if len(df) < strat.min_bars + 50:
            return {"tf": tf, "error": f"only {len(df)} {tf} candles of history"}
        rng = float((df["high"] - df["low"]).median()) / info.pip or 10.0  # ATR proxy in pips, as in advice.py
        bd = s.get("bot_defaults") or {}
        trail = adv.get("trail_atr")
        cfg = BacktestConfig(
            sl_pips=round(float(adv.get("sl_atr") or 1.5) * rng, 1),
            tp_pips=round(float(adv.get("tp_atr") or 3) * rng, 1),
            trail_pips=round(float(trail) * rng, 1) if trail else None,
            trail_activation_pips=round(float(adv.get("act_atr") or 1) * rng, 1) if trail else 0,
            trail_step_pips=1, spread_pips=spread, pip=info.pip,
            pip_value_per_lot=info.pip_value_per_lot or 10.0, lots=info.volume_min or 0.01,
            close_on_opposite=bool(adv.get("close_on_opposite", bd.get("close_on_opposite", True))),
            max_hold_bars=bd.get("max_hold_bars"), breakeven_r=bd.get("breakeven_r"),
            trail_atr=bd.get("trail_atr"), trail_atr_start=bd.get("trail_atr_start") or 1.0,
            initial_balance=START, risk_percent=RISK_PCT, volume_min=info.volume_min or 0.01,
            volume_step=info.volume_step or 0.01, volume_max=info.volume_max or 100.0)
        if strategy_class(s["name"]).sets_own_stops:
            cfg.trail_pips = None
        cfg.max_positions = int(bd.get("max_positions") or 1)
        if adv.get("atr_stops"):                   # tips given as ATR stops (Stops in = ATR): test exactly those
            st = adv["atr_stops"]
            cfg.stop_mode, cfg.atr_period = "atr", int(st.get("atr_period") or 14)
            cfg.sl_atr, cfg.rr = float(st.get("sl_atr") or 1.5), st.get("rr")
            cfg.trail_atr, cfg.trail_start_r = st.get("trail_atr"), st.get("trail_start_r")
            cfg.breakeven_r = st.get("breakeven_r")
            if "max_hold_bars" in st:
                cfg.max_hold_bars = st["max_hold_bars"]
        res = run_backtest(df, strat, cfg)
        test = df.iloc[strat.min_bars:]
        years = max((test.index[-1] - test.index[0]).total_seconds() / (365.25 * 86400), 1 / 365.25)
        return {"tf": tf, "params": params, "rating": adv.get("rating"), "spread_pips": spread,
                "period": [str(test.index[0])[:10], str(test.index[-1])[:10]], "years": round(years, 2),
                **summarise(res, years)}
