import numpy as np
import pandas as pd

from app.indicators import ema
from app.strategies.base import Strategy, register


def macd(close: pd.Series, fast: int, slow: int, signal: int):
    """MACD line (EMA fast − EMA slow), its signal line (EMA of MACD) and the histogram (MACD − signal)."""
    m = ema(close, fast) - ema(close, slow)
    s = ema(m, signal)
    return m, s, m - s


@register
class MacdMomentum(Strategy):
    """MACD Momentum Bot: Gerald Appel's MACD(12, 26, 9) signal-line cross, traded the way most practitioners
    filter it: only in the direction of the 200 EMA trend, and only when the cross happens on the "wrong" side of
    the zero line (a BUY cross below zero = momentum turning up after a pullback). Exit on the opposite cross."""
    name = "macd_momentum"
    description = ("MACD Momentum Bot: BUY when MACD(12, 26, 9) crosses above its signal line below zero with price "
                   "above the 200 EMA; SELL the mirror. Trades run until the stop, break-even or an opposite signal. "
                   "Market order.")
    default_params = {"fast": 12, "slow": 26, "signal": 9, "entry": "signal", "zero_filter": True, "trend_ema": 200,
                      "exit_on_cross": False}
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 14,
                    "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": 1}
    rules = [
        "Calculates MACD = EMA(`fast`, 12) − EMA(`slow`, 26) of the close, its signal line EMA(`signal`, 9) of MACD and "
        "the histogram (MACD − signal).",
        "Entry `entry` = signal (default): BUY at the close of a candle where MACD crosses above the signal line; with "
        "`zero_filter` = true only when MACD is below zero (momentum turning up after a pullback). SELL on the mirror "
        "(cross below the signal line while MACD is above zero).",
        "Entry `entry` = zero: BUY when MACD crosses above zero, SELL when it crosses below (slower, fewer trades).",
        "Trend filter: BUY only when the close is above the `trend_ema` (200) EMA, SELL only below it. 0 = off.",
        "Exit: by default (`exit_on_cross` = false) a trade runs until its SL, break-even stop or an opposite signal "
        "(Close on opposite = Yes). With `exit_on_cross` = true a BUY also closes when MACD crosses back below its "
        "signal line and a SELL when it crosses above (the strategy's own exit rule, checked at every candle close).",
        "Entry is a market order. Stops are the bot's own: by default SL 2 × ATR, break-even at +1R and no take profit.",
    ]
    notes = [
        "Momentum: MACD measures how fast the trend's averages are separating. A signal-line cross on the far side of "
        "zero catches the moment a pullback ends and the main trend resumes.",
        "Plain MACD crosses whipsaw in ranges; the 200 EMA and the zero-line filter remove most of the bad ones.",
        "With entry = zero it becomes a slower trend follower (the 12 EMA crossing the 26 EMA).",
        "Exiting on the opposite MACD cross (the textbook exit) cut the winners short in our backtests: letting trades "
        "run to the stop / break-even / opposite signal multiplied the profit factor on H4 and D1 (gold H4 1.04 → 2.89).",
        "See the Timeframe tips for the settings and timeframes that tested best.",
    ]
    param_info = {
        "fast": "Fast EMA length.",
        "slow": "Slow EMA length. Must be larger than fast.",
        "signal": "Signal line EMA length.",
        "entry": "signal = MACD crosses its signal line; zero = MACD crosses zero.",
        "zero_filter": "Signal entries only below zero for BUY / above zero for SELL (true / false).",
        "trend_ema": "Trend filter EMA: BUY only above it, SELL only below it. 0 = off.",
        "exit_on_cross": "Also exit on the opposite MACD / signal cross (true / false). Default false: trades run until SL, break-even or an opposite signal.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        for k in ("zero_filter", "exit_on_cross"):
            p[k] = str(p[k]).lower() in ("1", "true", "yes", "on")
        if not 1 <= int(p["fast"]) < int(p["slow"]) or int(p["signal"]) < 1:
            raise ValueError("macd_momentum: need 1 ≤ fast < slow and signal ≥ 1")
        if p["entry"] not in ("signal", "zero"):
            raise ValueError("macd_momentum: 'entry' must be signal or zero")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["slow"]) * 3 + int(p["signal"]), int(p["trend_ema"])) + 5

    def _m(self, df):
        p = self.params
        return macd(df["close"], int(p["fast"]), int(p["slow"]), int(p["signal"]))

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        m, s, _ = self._m(df)
        c = df["close"]
        valid = pd.Series(np.arange(len(df)) >= int(p["slow"]) * 3, index=df.index)
        if p["entry"] == "zero":
            buy, sell = (m > 0) & (m.shift(1) <= 0), (m < 0) & (m.shift(1) >= 0)
        else:
            buy, sell = (m > s) & (m.shift(1) <= s.shift(1)), (m < s) & (m.shift(1) >= s.shift(1))
            if p["zero_filter"]:
                buy &= m < 0
                sell &= m > 0
        if int(p["trend_ema"]):
            t = ema(c, int(p["trend_ema"]))
            buy &= c > t
            sell &= c < t
        buy, sell = valid & buy, valid & sell
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def generate_exits(self, df: pd.DataFrame) -> pd.Series | None:
        if not self.params["exit_on_cross"]:
            return pd.Series(0, index=df.index, dtype=int)
        m, s, _ = self._m(df)
        lx = (m < s) & (m.shift(1) >= s.shift(1))
        sx = (m > s) & (m.shift(1) <= s.shift(1))
        return pd.Series(np.where(lx, 1, np.where(sx, -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        p = self.params
        m, s, h = self._m(df)
        ov = {f"EMA {p['trend_ema']}": ema(df["close"], int(p["trend_ema"]))} if int(p["trend_ema"]) else {}
        return {"overlays": ov,
                "panels": {f"MACD {p['fast']}/{p['slow']}": {"values": m, "levels": [0]},
                           f"Signal {p['signal']}": {"values": s, "levels": [0]},
                           "Histogram": {"values": h, "levels": [0]}}}

    def explain_state(self, df, pip):
        p = self.params
        m, s, h = self._m(df)
        c = df["close"].iloc[-1]
        lines = [f"MACD {m.iloc[-1] / pip:+.1f} pips, signal {s.iloc[-1] / pip:+.1f}, histogram {h.iloc[-1] / pip:+.1f} "
                 f"({'rising' if h.iloc[-1] > h.iloc[-2] else 'falling'} momentum). MACD is "
                 f"{'above' if m.iloc[-1] > s.iloc[-1] else 'below'} its signal line and {'above' if m.iloc[-1] > 0 else 'below'} zero."]
        side = None
        if int(p["trend_ema"]):
            t = ema(df["close"], int(p["trend_ema"])).iloc[-1]
            side = "BUY" if c > t else "SELL"
            lines.append(f"Close is {'ABOVE' if side == 'BUY' else 'BELOW'} EMA {p['trend_ema']} ({t:.5f}): only {side} signals count.")
        if p["entry"] == "zero":
            nxt = "BUY when MACD crosses above zero" if m.iloc[-1] < 0 else "SELL when MACD crosses below zero"
        else:
            nxt = ("BUY when MACD crosses above its signal line" + (" (while below zero)" if p["zero_filter"] else "")
                   if m.iloc[-1] < s.iloc[-1] else
                   "SELL when MACD crosses below its signal line" + (" (while above zero)" if p["zero_filter"] else ""))
        lines.append(f"Next signal: {nxt}" + (f", if price is still on the {side} side of the trend EMA." if side else "."))
        return lines
