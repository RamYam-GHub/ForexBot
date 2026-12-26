import numpy as np
import pandas as pd

from app.indicators import atr, ema
from app.strategies.amtbl import rsi
from app.strategies.base import Strategy, register
from app.strategies.supertrend_adx import dmi

MAX_MULT = 2.0        # hard caps: never more aggressive than the classic doubling, never more than 8 levels
MAX_LEVELS = 8


@register
class Martingale(Strategy):
    """Grid & Martingale with safety caps. A basket starts with one trade on a pullback in the trend; each time price
    moves one grid step further against it another trade is added, `multiplier` times larger than the last. The whole
    basket closes together once price is back `tp_steps` beyond its weighted average price. Caps: at most `max_levels`
    trades, multiplier ≤ 2, and a hard stop shared by every trade of the basket (set at the broker), plus a cool-down
    after a stopped basket and no new trades while a strong trend runs against the basket."""
    name = "martingale"
    description = ("Grid & Martingale with safety caps: starts a basket on a pullback in the trend, adds a larger trade "
                   "(× multiplier) every grid step against it, closes the whole basket a little beyond its average "
                   "price. At most max_levels trades, multiplier ≤ 2, and one hard basket stop on every trade.")
    sets_own_stops = True
    multi_position = True
    default_params = {"step_atr": 1.0, "atr_len": 14, "multiplier": 1.5, "max_levels": 5, "tp_steps": 0.3,
                      "basket_sl_steps": 1.0, "trend_ema": 200, "rsi_len": 14, "rsi_buy": 40, "rsi_sell": 60,
                      "adx_len": 14, "adx_max": 30, "cooldown_bars": 20, "sides": "both"}
    param_choices = {"sides": ["both", "buy", "sell"]}
    editable_defaults = True
    bot_defaults = {"max_positions": 5, "close_on_opposite": False, "trail_pips": None, "breakeven_r": None,
                    "risk_percent": None, "lots": 0.01}
    guide_hide = ["trail"]
    rules = [
        "Basket start: with no basket open, a BUY basket starts at the close of a candle that is above the "
        "`trend_ema` (200) EMA while RSI(`rsi_len`, 14) is below `rsi_buy` (40), a pullback in an up-trend. A SELL "
        "basket is the mirror (below the EMA, RSI above `rsi_sell`, 60). `trend_ema` 0 = no trend filter. Only one "
        "basket is open at a time.",
        "Grid: the step is `step_atr` (1.0) × ATR(`atr_len`, 14) measured when the basket starts, fixed for the "
        "whole basket. Level k is k steps below the first BUY (above the first SELL).",
        "Martingale: each time a candle closes at or beyond the next level, one more trade opens, `multiplier` (1.5) "
        "times the previous size: level k = Lots × multiplier^k (rounded down to the broker's lot step). The "
        "multiplier is capped at 2 (the classic doubling).",
        "Basket take profit: the basket's weighted average price moves toward the latest, larger trades. When a "
        "candle closes `tp_steps` (0.3) steps beyond that average in the trade's direction, every trade of the "
        "basket is closed together (exit rule).",
        "Safety caps: at most `max_levels` (5, capped at 8) trades per basket, so the bot's Max positions should be at "
        "least this. Every trade carries the same hard stop loss at the broker, `basket_sl_steps` (1) step beyond the "
        "last level, so the worst case is known before the first trade opens. After a stopped basket no new basket "
        "starts for `cooldown_bars` (20) candles.",
        "Trend guard: while ADX(`adx_len`, 14) is at or above `adx_max` (30) and the DI lines point against the basket "
        "(−DI above +DI for a BUY basket), no basket starts and no level is added (0 = off).",
    ]
    notes = [
        "Martingale wins often and loses rarely but big: most baskets close with a small profit after a small bounce, "
        "while one long move against it reaches the basket stop and loses many wins at once. The win rate says "
        "nothing about the risk; check the worst basket loss in the backtest.",
        "Worst case per basket at Lots 0.01 on gold with a $5 step, multiplier 1.5 and 5 levels: about 0.12 lot open "
        "and roughly −$80 at the basket stop. With multiplier 2 the same basket holds 0.31 lot and loses about −$200. "
        "Size Lots so the worst basket is a small part of the balance.",
        "The bot's SL / TP / trailing fields are not used: the grid sets the stop, the exit rule takes the profit.",
        "Live: a level is only added when the bot's open trades match the basket (same side, one trade per earlier "
        "level). If they don't (e.g. a trade was closed by hand, or the bot started mid-basket) the bot skips the "
        "level and waits for the next fresh basket.",
        "Backtest before running it, and prefer the paper account: this is a high-risk method.",
    ]
    param_info = {
        "step_atr": "Grid step between levels, in ATR (measured at the basket start).",
        "atr_len": "ATR length for the grid step.",
        "multiplier": "Each new level is this many times the previous lot size (1.0–2.0).",
        "max_levels": "Most trades in one basket, the first included (1–8).",
        "tp_steps": "Close the basket when price is this many steps beyond its average price.",
        "basket_sl_steps": "Hard stop for every trade, this many steps beyond the last level (> 0).",
        "trend_ema": "Trend filter EMA: BUY baskets above it, SELL baskets below. 0 = off.",
        "rsi_len": "RSI length of the pullback trigger.",
        "rsi_buy": "Start a BUY basket when RSI is below this.",
        "rsi_sell": "Start a SELL basket when RSI is above this.",
        "adx_len": "ADX length of the trend guard.",
        "adx_max": "No new trades while ADX ≥ this and the trend runs against the basket. 0 = off.",
        "cooldown_bars": "Candles to wait after a basket hit its stop.",
        "sides": "Which baskets to trade: both, buy or sell.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if not 1.0 <= float(p["multiplier"]) <= MAX_MULT:
            raise ValueError(f"martingale: multiplier must be between 1.0 and {MAX_MULT:g}")
        if not 1 <= int(p["max_levels"]) <= MAX_LEVELS:
            raise ValueError(f"martingale: max_levels must be between 1 and {MAX_LEVELS}")
        if float(p["basket_sl_steps"]) <= 0:
            raise ValueError("martingale: basket_sl_steps must be > 0 (the basket stop can't be switched off)")
        if float(p["step_atr"]) <= 0 or float(p["tp_steps"]) <= 0:
            raise ValueError("martingale: step_atr and tp_steps must be > 0")
        if p["sides"] not in ("both", "buy", "sell"):
            raise ValueError("martingale: sides must be both, buy or sell")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["trend_ema"]), int(p["atr_len"]), int(p["adx_len"]) * 3, int(p["rsi_len"])) + 20

    # ---- the basket simulation (price only, so backtest and live derive the same state) ----
    def _simulate(self, df: pd.DataFrame) -> dict:
        p = self.params
        n = len(df)
        c, h, lo = (df[k].to_numpy(dtype=float) for k in ("close", "high", "low"))
        a = atr(df, int(p["atr_len"])).to_numpy(dtype=float)
        r = rsi(df["close"], int(p["rsi_len"])).to_numpy(dtype=float)
        te = int(p["trend_ema"])
        e = ema(df["close"], te).to_numpy(dtype=float) if te else None
        pdi, mdi, adx = (s.to_numpy(dtype=float) for s in dmi(df, int(p["adx_len"])))
        adx_max = float(p["adx_max"])
        mult, maxl = float(p["multiplier"]), int(p["max_levels"])
        tp_s, sl_s, step_k = float(p["tp_steps"]), float(p["basket_sl_steps"]), float(p["step_atr"])
        cool = int(p["cooldown_bars"])
        sides = p["sides"]

        sig = np.zeros(n, dtype=int)
        lvl = np.full(n, -1, dtype=int)
        lm = np.full(n, np.nan)
        sl = np.full(n, np.nan)
        ex = np.zeros(n, dtype=int)
        avg_a, stop_a, next_a = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
        side_a = np.zeros(n, dtype=int)
        b = None                 # open basket: {s, first, step, k, w, wp, stop}
        wait_until = -1
        start = self.min_bars - 1
        for i in range(start, n):
            if not np.isfinite(a[i]) or a[i] <= 0:
                continue
            against = bool(adx_max) and adx[i] >= adx_max
            if b is not None:
                s = b["s"]
                # hard basket stop inside this candle (the broker closes every trade there)
                if (s == 1 and lo[i] <= b["stop"]) or (s == -1 and h[i] >= b["stop"]):
                    b = None
                    wait_until = i + cool
                    continue
                avg = b["wp"] / b["w"]
                if (c[i] - avg) * s >= tp_s * b["step"]:
                    ex[i] = s
                    b = None
                    continue
                nxt = b["first"] - s * b["k"] * b["step"]
                guard = against and ((s == 1 and mdi[i] > pdi[i]) or (s == -1 and pdi[i] > mdi[i]))
                if b["k"] < maxl and (c[i] - nxt) * s <= 0 and not guard:
                    m = mult ** b["k"]
                    sig[i], lvl[i], lm[i], sl[i] = s, b["k"], m, b["stop"]
                    b["w"] += m
                    b["wp"] += m * c[i]
                    b["k"] += 1
                avg_a[i], stop_a[i], side_a[i] = b["wp"] / b["w"], b["stop"], s
                next_a[i] = b["first"] - s * b["k"] * b["step"] if b["k"] < maxl else np.nan
                continue
            if i <= wait_until:
                continue
            for s in (1, -1):
                if (s == 1 and sides == "sell") or (s == -1 and sides == "buy"):
                    continue
                trend_ok = e is None or (c[i] > e[i] if s == 1 else c[i] < e[i])
                pull = r[i] < float(p["rsi_buy"]) if s == 1 else r[i] > float(p["rsi_sell"])
                guard = against and ((s == 1 and mdi[i] > pdi[i]) or (s == -1 and pdi[i] > mdi[i]))
                if trend_ok and pull and not guard:
                    step = step_k * a[i]
                    stop = c[i] - s * (maxl - 1 + sl_s) * step
                    b = {"s": s, "first": c[i], "step": step, "k": 1, "w": 1.0, "wp": c[i], "stop": stop}
                    sig[i], lvl[i], lm[i], sl[i] = s, 0, 1.0, stop
                    avg_a[i], stop_a[i], side_a[i] = c[i], stop, s
                    next_a[i] = c[i] - s * step if maxl > 1 else np.nan
                    break
        idx = df.index
        return {"signal": pd.Series(sig, idx), "level": pd.Series(lvl, idx), "lot_mult": pd.Series(lm, idx),
                "sl": pd.Series(sl, idx), "exit": pd.Series(ex, idx), "avg": pd.Series(avg_a, idx),
                "stop": pd.Series(stop_a, idx), "next": pd.Series(next_a, idx), "side": pd.Series(side_a, idx),
                "basket": b}

    def generate_orders(self, df: pd.DataFrame) -> pd.DataFrame:
        s = self._simulate(df)
        return pd.DataFrame({"signal": s["signal"], "sl": s["sl"], "tp": np.nan, "level": s["level"],
                             "lot_mult": s["lot_mult"]}, index=df.index)

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self.generate_orders(df)["signal"]

    def generate_exits(self, df: pd.DataFrame) -> pd.Series:
        return self._simulate(df)["exit"]

    def plan_stops(self, df: pd.DataFrame) -> dict | None:
        p = self.params
        a = atr(df, int(p["atr_len"])).iloc[-1]
        if not np.isfinite(a) or a <= 0:
            return None
        step = float(p["step_atr"]) * a
        maxl = int(p["max_levels"])
        return {"sl": (maxl - 1 + float(p["basket_sl_steps"])) * step, "tp": None,
                "how": (f"Basket stop {maxl - 1 + float(p['basket_sl_steps']):g} grid steps "
                        f"({p['step_atr']} × ATR each) from the first trade; the basket closes "
                        f"{p['tp_steps']} step beyond its average price.")}

    def indicators(self, df):
        p = self.params
        s = self._simulate(df)
        ov = {"Basket average": s["avg"], "Basket stop": s["stop"], "Next level": s["next"]}
        if int(p["trend_ema"]):
            ov[f"EMA {p['trend_ema']}"] = ema(df["close"], int(p["trend_ema"]))
        pan = {f"RSI {p['rsi_len']}": {"values": rsi(df["close"], int(p["rsi_len"])),
                                       "levels": [float(p["rsi_buy"]), float(p["rsi_sell"])], "range": [0, 100]}}
        return {"overlays": ov, "panels": pan}

    def explain_state(self, df, pip):
        p = self.params
        s = self._simulate(df)
        b = s["basket"]
        mult, maxl = float(p["multiplier"]), int(p["max_levels"])
        if b is None:
            r = rsi(df["close"], int(p["rsi_len"])).iloc[-1]
            return ["No basket open.",
                    f"RSI {r:.1f}: a BUY basket starts below {p['rsi_buy']} above the {p['trend_ema']} EMA, a SELL "
                    f"basket above {p['rsi_sell']} below it."]
        side = "BUY" if b["s"] == 1 else "SELL"
        weights = [mult ** k for k in range(b["k"])]
        lines = [f"{side} basket open: {b['k']} of {maxl} levels, sizes × " + ", ".join(f"{w:g}" for w in weights) +
                 f" of Lots. Grid step {b['step'] / pip:.1f} pips.",
                 f"Average price {b['wp'] / b['w']:.5f}; the basket closes at a close beyond "
                 f"{b['wp'] / b['w'] + b['s'] * float(p['tp_steps']) * b['step']:.5f}.",
                 f"Hard basket stop {b['stop']:.5f} on every trade."]
        if b["k"] < maxl:
            lines.append(f"Next level (× {mult ** b['k']:g}) at a close beyond "
                         f"{b['first'] - b['s'] * b['k'] * b['step']:.5f}.")
        else:
            lines.append("All levels are open: no more trades; the basket ends at its target or its stop.")
        return lines
