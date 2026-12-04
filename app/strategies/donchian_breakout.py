"""Donchian channel breakout (Turtle-style trend following).

Research basis: R. Donchian's channel rule, popularised by the Turtle traders (20/55-bar
breakouts, 2-ATR stops). Practitioner tests report it works on trending markets such as gold,
much less on EURUSD, and that gold's long-term uptrend drives a large part of the result
(hence the optional `long_only`). See app/strategies/advice.py for our own backtests.
"""
import numpy as np
import pandas as pd

from app.indicators import ema
from app.strategies.base import Strategy, register


@register
class DonchianBreakout(Strategy):
    name = "donchian_breakout"
    description = ("Trend following (Turtle-style): BUY when a candle closes above the highest high of the last N candles, "
                   "SELL when it closes below the lowest low. Optional trend filter and long-only mode.")
    default_params = {"period": 20, "trend_ema": 0, "long_only": False}
    rules = [
        "Calculates the Donchian channel: the highest high and the lowest low of the previous `period` candles "
        "(the current candle is not included).",
        "BUY when a candle closes above the channel high, i.e. a new `period`-candle high. "
        "SELL when a candle closes below the channel low.",
        "Only the first close outside the channel gives a signal. The next one needs the price to come back inside first.",
        "Optional trend filter: with `trend_ema` > 0 it only BUYs above that EMA and only SELLs below it.",
        "With `long_only` = true, SELL breakouts are ignored. That suits instruments in a long-term uptrend, such as gold.",
        "The strategy only decides the entry. Exits come from the bot's SL/TP/trailing, or an opposite breakout "
        "(Close on opposite = Yes, the classic Turtle stop-and-reverse).",
    ]
    notes = [
        "Breakout trend following wins less than half the time (often 35–45%). The profit comes from a few large trends, so "
        "give trades room: an SL of about 2–3× ATR and a trailing stop rather than a close TP.",
        "Classic settings: 20 candles (Turtle system 1) or 55 candles (system 2) on H1–D1.",
        "Public tests found it profitable on gold but weak on EURUSD, which trends less cleanly.",
    ]
    param_info = {
        "period": "Channel length in candles. 20 = Turtle system 1, 55 = system 2. Longer gives fewer, stronger breakouts.",
        "trend_ema": "Trend filter EMA length, 0 = off. With 200 it only trades breakouts in the direction of the 200 EMA.",
        "long_only": "true = only BUY breakouts (ignore SELL signals). Useful for gold's long-term uptrend.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        if int(self.params["period"]) < 2:
            raise ValueError("donchian_breakout: period must be at least 2")

    @property
    def min_bars(self) -> int:
        return max(int(self.params["period"]), int(self.params["trend_ema"])) + 5

    def _channel(self, df):
        n = int(self.params["period"])
        return df["high"].rolling(n).max().shift(1), df["low"].rolling(n).min().shift(1)

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        up, dn = self._channel(df)
        c, pc = df["close"], df["close"].shift(1)
        buy = (c > up) & ~(pc > up.shift(1))
        sell = (c < dn) & ~(pc < dn.shift(1))
        if int(self.params["trend_ema"]):
            e = ema(c, int(self.params["trend_ema"]))
            buy &= c > e
            sell &= c < e
        if self.params["long_only"]:
            sell &= False
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        up, dn = self._channel(df)
        ov = {f"High {self.params['period']}": up, f"Low {self.params['period']}": dn}
        if int(self.params["trend_ema"]):
            ov[f"EMA {self.params['trend_ema']}"] = ema(df["close"], int(self.params["trend_ema"]))
        return {"overlays": ov, "panels": {}}

    def explain_state(self, df, pip):
        up, dn = self._channel(df)
        c, u, d = df["close"].iloc[-1], up.iloc[-1], dn.iloc[-1]
        out = [f"Channel ({self.params['period']} candles): high {u:.5g}, low {d:.5g}. Last close {c:.5g}.",
               f"A BUY needs a close above {u:.5g} ({(u - c) / pip:.0f} pips away)"
               + ("." if self.params["long_only"] else f"; a SELL needs a close below {d:.5g} ({(c - d) / pip:.0f} pips away).")]
        if int(self.params["trend_ema"]):
            e = ema(df["close"], int(self.params["trend_ema"])).iloc[-1]
            out.append(f"Trend filter: close is {'ABOVE' if c > e else 'BELOW'} EMA({self.params['trend_ema']}) {e:.5g}, "
                       f"so only {'BUY' if c > e else 'SELL'} breakouts count.")
        return out
