"""Bar-based backtester that mirrors the live engine:
- signal on bar close -> entry at NEXT bar open
- SL/TP checked against each bar's high/low (if both hit in one bar, SL is assumed: conservative)
- trailing stop updated on each bar close (same function as live)
- prices are BID; ask = bid + spread
- one position at a time (strategies with multi_position, e.g. the grid: up to cfg.max_positions at once, each with
  the strategy's own SL / TP; no trailing / break-even)
- strategies with exit_at_bar_close: the trade opened at a bar's open is closed at that bar's close; a dollar
  trailing stop that started inside the bar is assumed hit if the bar's low (high for sells) reached it (conservative)
- stop_mode "money": the $ SL/TP/trailing are converted to pips at cfg.lots (same rule as live)
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from app.models import Side
from app.strategies.base import Strategy
from app.rules import breakeven_sl, in_hours, parse_hours
from app.indicators import atr
from app.models import ATR_TRAIL_STEP
from app.trailing import compute_trailing_sl


@dataclass
class BacktestConfig:
    sl_pips: float = 20
    tp_pips: float | None = 40
    trail_pips: float | None = 15
    trail_activation_pips: float = 10
    trail_step_pips: float = 1
    spread_pips: float = 1.0
    commission_pips: float = 0.0        # round-turn commission expressed in pips
    pip: float = 0.0001
    pip_value_per_lot: float = 10.0
    lots: float = 1.0
    close_on_opposite: bool = True
    trade_hours: str | None = None       # entries only inside this UTC window
    max_hold_bars: int | None = None     # time stop
    breakeven_r: float | None = None     # SL to entry once profit >= r x initial risk
    stop_mode: str = "pips"              # "money": use the $ fields below; "atr": SL / TP / trailing from ATR
    atr_period: int = 14                 # ATR stops: ATR length
    sl_atr: float = 1.5                  # ATR stops: SL = sl_atr x ATR of the signal candle
    rr: float | None = 2.0               # ATR stops: TP = rr x the SL distance (None = no TP)
    trail_start_r: float | None = 1.5    # ATR stops: trail_atr x ATR trailing starts at this many R (None = off)
    sl_money: float = 5.0
    tp_money: float | None = None
    trail_start_money: float | None = None
    trail_lock_money: float = 0.0
    trail_step_money: float = 0.0
    trail_atr: float | None = None       # ATR trailing (replaces the pip / $ trailing): distance in ATR(14)
    trail_atr_start: float = 1.0         # ... starting after this many ATRs of profit
    initial_balance: float | None = None  # account balance at the start ($); set = stop trading once it is gone
    risk_percent: float | None = None    # size each trade to risk this % of the balance (pip stops only), else `lots`
    volume_min: float = 0.01             # broker lot limits, used with risk_percent (same rounding as live)
    volume_step: float = 0.01
    volume_max: float = 100.0
    max_positions: int = 1               # multi-position strategies only (the grid): trades open at once
    trade_from: object = None            # pd.Timestamp: no entries before it (the candles before are warm-up only)


def run_backtest(df: pd.DataFrame, strategy: Strategy, cfg: BacktestConfig) -> dict:
    df = df[[k for k in ("open", "high", "low", "close", "volume") if k in df]].dropna(subset=["open", "high", "low", "close"])
    orders = strategy.generate_orders(df)          # strategies with their own SL/TP price levels
    pre = (df.index < cfg.trade_from) if cfg.trade_from is not None else None   # warm-up candles: no entries
    if orders is not None and pre is not None and pre.any():
        orders = orders.copy()
        orders.loc[pre, "signal"] = 0
    if orders is not None:
        signals = orders["signal"].to_numpy()
        lv_sl, lv_tp = orders["sl"].to_numpy(), orders["tp"].to_numpy()
        lv_max = orders["max_entry"].to_numpy() if "max_entry" in orders else np.full(len(df), np.nan)
    else:
        signals = strategy.generate_signals(df).to_numpy().copy()
        if pre is not None:
            signals[pre] = 0
    ex = strategy.generate_exits(df)              # the strategy's own exit rule (e.g. Donchian exit channel)
    exits = ex.to_numpy() if ex is not None else None
    if strategy.multi_position and orders is not None:
        return _run_multi(df, orders, exits, cfg)
    skipped = 0
    at_close = strategy.exit_at_bar_close
    if cfg.stop_mode == "money":
        cfg = money_to_pips(cfg)
    window = parse_hours(cfg.trade_hours)
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    times = df.index
    spread, pip = cfg.spread_pips * cfg.pip, cfg.pip
    trades: list[dict] = []
    pos = None  # dict(side, entry, sl, tp, time)
    atr_mode = cfg.stop_mode == "atr"
    AA = atr(df, cfg.atr_period).to_numpy() if atr_mode else None
    A = atr(df, 14).to_numpy() if cfg.trail_atr and not atr_mode else None

    def trail_at(i):
        """(distance, activation, step) in price for bar i, or None: ATR trailing uses that bar's ATR(14).
        ATR stops: trail_atr x ATR(atr_period), starting at trail_start_r x the trade's initial risk."""
        if atr_mode:
            if not cfg.trail_atr or cfg.trail_start_r is None or np.isnan(AA[i]):
                return None
            return cfg.trail_atr * AA[i], cfg.trail_start_r * pos["risk"], ATR_TRAIL_STEP * AA[i]
        if A is not None:
            if np.isnan(A[i]):
                return None
            return cfg.trail_atr * A[i], cfg.trail_atr_start * A[i], ATR_TRAIL_STEP * A[i]
        if cfg.trail_pips:
            return cfg.trail_pips * pip, cfg.trail_activation_pips * pip, cfg.trail_step_pips * pip
        return None

    extra_cols = [k for k in (orders.columns if orders is not None else []) if k not in ("signal", "sl", "tp", "max_entry")]

    balance = float(cfg.initial_balance or 0.0)
    sized = bool(cfg.risk_percent) and cfg.stop_mode != "money"   # $ stops already fix the risk (as live)

    def lots_for(risk_price):
        if not sized or risk_price <= 0 or cfg.pip_value_per_lot <= 0:
            return cfg.lots
        v = balance * cfg.risk_percent / 100 / (risk_price / pip * cfg.pip_value_per_lot)
        v = np.floor(v / cfg.volume_step + 1e-9) * cfg.volume_step
        return round(float(max(cfg.volume_min, min(cfg.volume_max, v))), 8)

    def close(i, price, reason):
        nonlocal pos, balance
        sign = 1 if pos["side"] == Side.BUY else -1
        pips = sign * (price - pos["entry"]) / pip - cfg.commission_pips
        lots = pos["lots"]
        profit = round(pips * cfg.pip_value_per_lot * lots, 2)
        risk_money = pos["risk"] / pip * cfg.pip_value_per_lot * lots
        bal0 = balance
        balance = round(balance + profit, 2)
        i0 = pos["i0"]
        hi, lo = float(h[i0:i + 1].max()), float(l[i0:i + 1].min())
        r6 = lambda v: None if v is None or v != v else round(float(v), 6)  # noqa: E731
        t = {"entry_time": str(pos["time"]), "exit_time": str(times[i]), "side": pos["side"].value,
             "entry": round(pos["entry"], 6), "exit": round(price, 6), "reason": reason,
             "pips": round(pips, 1),
             "profit": profit, "lots": lots, "balance": balance,
             "risk_pct": round(100 * risk_money / bal0, 1) if bal0 > 0 else None,
             # for the trade chart / diagnosis: stops at entry and at exit, best / worst price while open
             "sl0": r6(pos["sl0"]), "sl": r6(pos["sl"]), "tp": r6(pos["tp"]), "bars": i - i0,
             "mfe_pips": round(((hi - pos["entry"]) if sign == 1 else (pos["entry"] - lo - spread)) / pip, 1),
             "mae_pips": round(((lo - pos["entry"]) if sign == 1 else (pos["entry"] - hi - spread)) / pip, 1)}
        for k, v in pos.get("extra", {}).items():
            t[k] = v
        trades.append(t)
        pos = None

    for i in range(1, len(df)):
        sig = signals[i - 1]
        # 0) the strategy's exit rule fired at the previous close: exit at this bar's open (before any new entry)
        if pos is not None and exits is not None:
            e = exits[i - 1]
            if e == 2 or (e == 1 and pos["side"] == Side.BUY) or (e == -1 and pos["side"] == Side.SELL):
                close(i, o[i] if pos["side"] == Side.BUY else o[i] + spread, "exit rule")
        # 1) act on previous bar's signal at this bar's open
        if sig != 0 and not in_hours(window, times[i]):
            sig = 0                     # outside trading hours: no new entries (open trades are kept)
        if sig != 0 and cfg.initial_balance and balance <= 0:
            sig = 0                     # account blown: no more trades
        if sig != 0:
            side = Side.BUY if sig > 0 else Side.SELL
            if pos and pos["side"] != side and cfg.close_on_opposite:
                close(i, o[i] if pos["side"] == Side.BUY else o[i] + spread, "opposite")
            if pos is None:
                entry = o[i] + spread if side == Side.BUY else o[i]
                s = 1 if side == Side.BUY else -1
                if orders is not None:
                    sl_px, tp_px, mx = lv_sl[i - 1], lv_tp[i - 1], lv_max[i - 1]
                    exit_now = o[i] if side == Side.BUY else o[i] + spread
                    bad = ((not np.isnan(mx)) and (entry > mx if s == 1 else entry < mx))                         or (sl_px >= exit_now if s == 1 else sl_px <= exit_now)                         or ((not np.isnan(tp_px)) and (tp_px <= exit_now if s == 1 else tp_px >= exit_now))
                    if bad:
                        skipped += 1        # same rule as live: price ran away / already past SL or TP
                    else:
                        pos = {"side": side, "entry": entry, "time": times[i], "sl": sl_px, "i0": i,
                               "risk": abs(entry - sl_px), "tp": None if np.isnan(tp_px) else tp_px,
                               "extra": {k: (v.item() if hasattr(v, "item") else v) for k in extra_cols
                                         if (v := orders[k].iloc[i - 1]) == v and v != ""}}
                elif atr_mode:
                    a = AA[i - 1]                     # ATR of the signal candle (known when the order is sent)
                    if a == a and a > 0:
                        d = cfg.sl_atr * a
                        pos = {"side": side, "entry": entry, "time": times[i], "i0": i, "risk": d,
                               "sl": entry - s * d, "tp": entry + s * cfg.rr * d if cfg.rr else None}
                else:
                    pos = {"side": side, "entry": entry, "time": times[i], "i0": i, "risk": cfg.sl_pips * pip,
                           "sl": entry - s * cfg.sl_pips * pip,
                           "tp": entry + s * cfg.tp_pips * pip if cfg.tp_pips else None}
                if pos is not None and "lots" not in pos:
                    pos["lots"] = lots_for(pos["risk"])
        if pos is None:
            continue
        pos.setdefault("sl0", pos["sl"])
        # 2) SL / TP inside this bar
        if pos["side"] == Side.BUY:
            if l[i] <= pos["sl"]:
                close(i, min(pos["sl"], o[i]), "sl"); continue  # gap through SL fills at open
            if pos["tp"] and h[i] >= pos["tp"]:
                close(i, max(pos["tp"], o[i]), "tp"); continue
            exit_px = c[i]
        else:
            if h[i] + spread >= pos["sl"]:
                close(i, max(pos["sl"], o[i] + spread), "sl"); continue
            if pos["tp"] and l[i] + spread <= pos["tp"]:
                close(i, min(pos["tp"], o[i] + spread), "tp"); continue
            exit_px = c[i] + spread
        # 2b) exit at this bar's close (with the dollar trail that may have locked profit inside the bar)
        if at_close:
            if trail_at(i):
                buy = pos["side"] == Side.BUY
                best = h[i] if buy else l[i] + spread               # most favourable close-side price in the bar
                lock = compute_trailing_sl(pos["side"], pos["entry"], best, pos["sl"], *trail_at(i))
                worst = l[i] if buy else h[i] + spread
                if lock is not None and (worst <= lock if buy else worst >= lock):
                    close(i, lock, "trail"); continue
            close(i, exit_px, "candle close"); continue
        # 3) time stop and break-even on bar close
        if cfg.max_hold_bars and i - pos["i0"] >= cfg.max_hold_bars:
            close(i, exit_px, "time"); continue
        if cfg.breakeven_r:
            be = breakeven_sl(pos["side"] == Side.BUY, pos["entry"], exit_px, pos["sl"], pos["risk"],
                              cfg.breakeven_r, buffer=0.1 * pip)
            if be is not None:
                pos["sl"] = be
        # 4) trailing on bar close (ATR stops: from the bar's best price, i.e. the highest high / lowest low)
        if trail_at(i):
            ref = (h[i] if pos["side"] == Side.BUY else l[i] + spread) if atr_mode else exit_px
            new_sl = compute_trailing_sl(pos["side"], pos["entry"], ref, pos["sl"], *trail_at(i))
            if new_sl is not None:
                pos["sl"] = new_sl

    if pos is not None:
        last = len(df) - 1
        close(last, c[last] if pos["side"] == Side.BUY else c[last] + spread, "end")

    stats = _stats(trades, cfg)
    if orders is not None:
        stats["signals_skipped"] = skipped
    return {"stats": stats, "trades": trades, "equity_curve": _equity_curve(trades, cfg.initial_balance or 0.0)}


def _run_multi(df: pd.DataFrame, orders: pd.DataFrame, exits, cfg: BacktestConfig) -> dict:
    """Several positions at once (grid strategies): every signal opens a new trade with its own SL / TP until
    cfg.max_positions are open. Same fills as the single-position loop: entry at the next open, SL before TP inside
    a bar, gaps fill at the open, ask = bid + spread."""
    if cfg.stop_mode == "money":
        cfg = money_to_pips(cfg)
    window = parse_hours(cfg.trade_hours)
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    times = df.index
    sig_a, sl_a, tp_a = orders["signal"].to_numpy(), orders["sl"].to_numpy(), orders["tp"].to_numpy()
    # optional (martingale baskets): per-signal lot multiplier and basket level (level k needs k open same-side trades)
    lm_a = orders["lot_mult"].to_numpy(dtype=float) if "lot_mult" in orders else None
    lv_a = orders["level"].to_numpy() if "level" in orders else None
    spread, pip = cfg.spread_pips * cfg.pip, cfg.pip
    balance = float(cfg.initial_balance or 0.0)
    sized = bool(cfg.risk_percent)
    trades, open_, skipped = [], [], 0
    maxn = max(1, int(cfg.max_positions or 1))

    def lots_for(risk_price, mult=1.0):
        if not sized or risk_price <= 0 or cfg.pip_value_per_lot <= 0:
            v = cfg.lots * mult
        else:
            v = balance * cfg.risk_percent / 100 / (risk_price / pip * cfg.pip_value_per_lot) * mult
        v = np.floor(v / cfg.volume_step + 1e-9) * cfg.volume_step
        return round(float(max(cfg.volume_min, min(cfg.volume_max, v))), 8)

    def close(pos, i, price, reason):
        nonlocal balance
        sign = 1 if pos["side"] == Side.BUY else -1
        pips = sign * (price - pos["entry"]) / pip - cfg.commission_pips
        profit = round(pips * cfg.pip_value_per_lot * pos["lots"], 2)
        bal0 = balance
        balance = round(balance + profit, 2)
        i0 = pos["i0"]
        hi, lo = float(h[i0:i + 1].max()), float(l[i0:i + 1].min())
        risk_money = pos["risk"] / pip * cfg.pip_value_per_lot * pos["lots"]
        trades.append({"entry_time": str(pos["time"]), "exit_time": str(times[i]), "side": pos["side"].value,
                       "entry": round(pos["entry"], 6), "exit": round(price, 6), "reason": reason,
                       "pips": round(pips, 1), "profit": profit, "lots": pos["lots"], "balance": balance,
                       "risk_pct": round(100 * risk_money / bal0, 1) if bal0 > 0 else None,
                       "sl0": round(float(pos["sl"]), 6), "sl": round(float(pos["sl"]), 6),
                       "tp": round(float(pos["tp"]), 6) if pos["tp"] is not None else None, "bars": i - i0,
                       "mfe_pips": round(((hi - pos["entry"]) if sign == 1 else (pos["entry"] - lo - spread)) / pip, 1),
                       "mae_pips": round(((lo - pos["entry"]) if sign == 1 else (pos["entry"] - hi - spread)) / pip, 1),
                       "open_at_entry": pos["n"]})

    for i in range(1, len(df)):
        # 0) the strategy's exit rule at the previous close
        if exits is not None and open_:
            e = exits[i - 1]
            for pos in list(open_):
                if e == 2 or (e == 1 and pos["side"] == Side.BUY) or (e == -1 and pos["side"] == Side.SELL):
                    close(pos, i, o[i] if pos["side"] == Side.BUY else o[i] + spread, "exit rule")
                    open_.remove(pos)
        # 1) the previous candle's signal: a new trade at this open
        sig = sig_a[i - 1]
        if sig != 0 and not in_hours(window, times[i]):
            sig = 0
        if sig != 0 and cfg.initial_balance and balance <= 0:
            sig = 0
        if sig != 0:
            side = Side.BUY if sig > 0 else Side.SELL
            if cfg.close_on_opposite:
                for pos in [p for p in open_ if p["side"] != side]:
                    close(pos, i, o[i] if pos["side"] == Side.BUY else o[i] + spread, "opposite")
                    open_.remove(pos)
            s = 1 if side == Side.BUY else -1
            entry = o[i] + spread if s == 1 else o[i]
            exit_now = o[i] if s == 1 else o[i] + spread
            sl_px, tp_px = sl_a[i - 1], tp_a[i - 1]
            bad = (sl_px >= exit_now if s == 1 else sl_px <= exit_now) or \
                  ((not np.isnan(tp_px)) and (tp_px <= exit_now if s == 1 else tp_px >= exit_now))
            out_of_sync = lv_a is not None and int(lv_a[i - 1]) >= 0 and \
                int(lv_a[i - 1]) != sum(1 for p_ in open_ if p_["side"] == side)
            if len(open_) >= maxn or bad or out_of_sync:
                skipped += 1
            else:
                risk = abs(entry - sl_px)
                mult = float(lm_a[i - 1]) if lm_a is not None and np.isfinite(lm_a[i - 1]) else 1.0
                open_.append({"side": side, "entry": entry, "time": times[i], "i0": i, "sl": sl_px, "risk": risk,
                              "tp": None if np.isnan(tp_px) else tp_px, "lots": lots_for(risk, mult),
                              "n": len(open_) + 1})
        # 2) SL / TP inside this bar, then the time stop at its close
        for pos in list(open_):
            if pos["side"] == Side.BUY:
                if l[i] <= pos["sl"]:
                    close(pos, i, min(pos["sl"], o[i]), "sl"); open_.remove(pos); continue
                if pos["tp"] is not None and h[i] >= pos["tp"]:
                    close(pos, i, max(pos["tp"], o[i]), "tp"); open_.remove(pos); continue
                px = c[i]
            else:
                if h[i] + spread >= pos["sl"]:
                    close(pos, i, max(pos["sl"], o[i] + spread), "sl"); open_.remove(pos); continue
                if pos["tp"] is not None and l[i] + spread <= pos["tp"]:
                    close(pos, i, min(pos["tp"], o[i] + spread), "tp"); open_.remove(pos); continue
                px = c[i] + spread
            if cfg.max_hold_bars and i - pos["i0"] >= cfg.max_hold_bars:
                close(pos, i, px, "time"); open_.remove(pos)

    last = len(df) - 1
    for pos in open_:
        close(pos, last, c[last] if pos["side"] == Side.BUY else c[last] + spread, "end")
    trades.sort(key=lambda t: (t["exit_time"], t["entry_time"]))
    bal = float(cfg.initial_balance or 0.0)
    for t in trades:                                # balance in exit order (trades overlap)
        bal = round(bal + t["profit"], 2)
        t["balance"] = bal
    stats = _stats(trades, cfg)
    stats["signals_skipped"] = skipped
    stats["max_positions"] = maxn
    return {"stats": stats, "trades": trades, "equity_curve": _equity_curve(trades, cfg.initial_balance or 0.0)}


def money_to_pips(cfg: BacktestConfig) -> BacktestConfig:
    """$ stops -> pip stops at cfg.lots (same mapping as models.resolve_stops)."""
    per_pip = cfg.pip_value_per_lot * cfg.lots
    if per_pip <= 0:
        raise ValueError("No pip value for this symbol: can't convert $ stops to pips")
    p = lambda m: m / per_pip  # noqa: E731
    start = cfg.trail_start_money
    return BacktestConfig(**{**cfg.__dict__, "stop_mode": "pips", "sl_pips": p(cfg.sl_money),
                             "tp_pips": p(cfg.tp_money) if cfg.tp_money else None,
                             "trail_pips": p(start - cfg.trail_lock_money) if start else None,
                             "trail_activation_pips": p(start) if start else 0,
                             "trail_step_pips": p(cfg.trail_step_money) if start else 0})


def _equity_curve(trades: list[dict], start: float = 0.0) -> list[dict]:
    eq, out = float(start), []
    for t in trades:
        eq += t["profit"]
        out.append({"time": t["exit_time"], "equity": round(eq, 2)})
    return out


def _stats(trades: list[dict], cfg: BacktestConfig) -> dict:
    if not trades:
        return {"trades": 0}
    pips = np.array([t["pips"] for t in trades])
    wins, losses = pips[pips > 0], pips[pips <= 0]
    cum = np.cumsum(pips)
    max_dd = float(np.max(np.maximum.accumulate(np.concatenate([[0], cum]))[1:] - cum))
    gross_loss = -losses.sum()
    start = float(cfg.initial_balance or 0.0)
    bal = start + np.cumsum([t["profit"] for t in trades])
    peak = np.maximum.accumulate(np.concatenate([[start], bal]))[1:]
    dd_money = peak - bal
    k = int(np.argmax(dd_money))
    final = float(bal[-1])
    lots = [t["lots"] for t in trades]
    risk = [t["risk_pct"] for t in trades if t.get("risk_pct") is not None]
    money = {
        "initial_balance": round(start, 2),
        "final_balance": round(final, 2),
        "return_pct": round(100 * (final - start) / start, 1) if start > 0 else None,
        "max_drawdown_money": round(float(dd_money[k]), 2),
        "max_drawdown_pct": round(100 * float(dd_money[k]) / float(peak[k]), 1) if peak[k] > 0 else None,
        "lots": f"{min(lots):g}" if min(lots) == max(lots) else f"{min(lots):g}-{max(lots):g}",
        "max_risk_per_trade_pct": max(risk) if risk else None,
        "account_blown": bool(start > 0 and (bal <= 0).any()),
    }
    return {**money,
        "trades": len(trades),
        "win_rate_pct": round(100 * len(wins) / len(trades), 1),
        "net_pips": round(float(pips.sum()), 1),
        "net_profit": round(final - start, 2),
        "profit_factor": round(float(wins.sum() / gross_loss), 2) if gross_loss > 0 else None,
        "avg_win_pips": round(float(wins.mean()), 1) if len(wins) else 0,
        "avg_loss_pips": round(float(losses.mean()), 1) if len(losses) else 0,
        "max_drawdown_pips": round(max_dd, 1),
        "expectancy_pips": round(float(pips.mean()), 2),
    }


# ---------- data helpers ----------
def load_csv(path: str | Path) -> pd.DataFrame:
    """Load OHLC CSV. Accepts a 'time'/'datetime'/'date' column (or MT5 export <DATE>,<TIME>)."""
    df = pd.read_csv(path, sep=None, engine="python")
    df.columns = [c.strip("<>").lower() for c in df.columns]
    if "date" in df.columns and "time" in df.columns:
        df["dt"] = pd.to_datetime(df["date"].astype(str) + " " + df["time"].astype(str), utc=True)
    else:
        col = next(c for c in ("time", "datetime", "date", "timestamp") if c in df.columns)
        df["dt"] = pd.to_datetime(df[col], utc=True)
    df = df.set_index("dt").sort_index()
    return df[["open", "high", "low", "close"]].astype(float)


def synthetic_bars(n: int = 5000, start: float = 1.08, seed: int = 1, freq: str = "15min") -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", periods=n, freq=freq, tz="UTC")
    close = start * np.exp(np.cumsum(rng.normal(0, 0.0007, n)))
    open_ = np.concatenate([[start], close[:-1]])
    wick = np.abs(rng.normal(0, 0.0004, n)) * close
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + wick,
                         "low": np.minimum(open_, close) - wick, "close": close}, index=idx)
