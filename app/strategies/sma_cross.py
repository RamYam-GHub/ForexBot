import numpy as np
import pandas as pd

from app.indicators import adx, ema
from app.strategies.base import Strategy, register


@register
class SmaCross(Strategy):
    name = "sma_cross"
    description = "Buy when the fast SMA crosses above the slow SMA, sell on the cross below."
    default_params = {"fast": 20, "slow": 50, "trend_ema": 0, "adx_min": 0}
    rules = [
        "Calculates two simple moving averages (SMA) of the candle close: a fast one over the last "
        "`fast` candles and a slow one over the last `slow` candles.",
        "BUY when, at the close of a candle, the fast SMA is above the slow SMA but was below it at the "
        "previous candle's close. This is the upward cross, also called a golden cross.",
        "SELL when the fast SMA closes below the slow SMA after being above it. This is the downward cross, "
        "also called a death cross.",
        "Only the candle where the cross happens produces a signal. While the averages stay apart, there are no new signals.",
        "The strategy only decides when to enter. A trade exits by its SL, its TP, the trailing stop, "
        "or an opposite signal (if Close on opposite = Yes).",
    ]
    notes = [
        "Trend-following: it makes money when the price moves steadily in one direction, and gets "
        "whipsawed (many small losses) when the market moves sideways.",
        "Smaller periods give more, earlier but noisier signals. Larger periods give fewer, later, smoother ones.",
        "Common choices: 20/50 on M15 to H1, and 50/200 on H4 to D1. Always backtest before changing them.",
    ]
    param_info = {
        "fast": "Number of candles in the fast moving average. Must be smaller than slow.",
        "slow": "Number of candles in the slow moving average.",
        "trend_ema": "Trend filter: EMA length, 0 = off. With 200 it only BUYs above the 200 EMA and only SELLs below it.",
        "adx_min": "Trend-strength filter: only trade when ADX(14) is at least this value (e.g. 20). 0 = off.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        if int(self.params["fast"]) >= int(self.params["slow"]):
            raise ValueError("sma_cross: 'fast' must be smaller than 'slow'")

    @property
    def min_bars(self) -> int:
        return max(int(self.params["slow"]), int(self.params["trend_ema"]), 30 if self.params["adx_min"] else 0) + 5

    def _smas(self, df):
        return (df["close"].rolling(int(self.params["fast"])).mean(),
                df["close"].rolling(int(self.params["slow"])).mean())

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        fast, slow = self._smas(df)
        valid = slow.notna() & slow.shift(1).notna()
        now_above = fast > slow
        was_above = fast.shift(1) > slow.shift(1)
        buy, sell = valid & now_above & ~was_above, valid & ~now_above & was_above
        if int(self.params["trend_ema"]):
            e = ema(df["close"], int(self.params["trend_ema"]))
            buy &= df["close"] > e
            sell &= df["close"] < e
        if float(self.params["adx_min"]):
            strong = adx(df) >= float(self.params["adx_min"])
            buy &= strong
            sell &= strong
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        fast, slow = self._smas(df)
        ov = {f"SMA {self.params['fast']}": fast, f"SMA {self.params['slow']}": slow}
        if int(self.params["trend_ema"]):
            ov[f"EMA {self.params['trend_ema']}"] = ema(df["close"], int(self.params["trend_ema"]))
        panels = {}
        if float(self.params["adx_min"]):
            panels["ADX 14"] = {"values": adx(df), "levels": [float(self.params["adx_min"])], "range": [0, 60]}
        return {"overlays": ov, "panels": panels}

    def explain_state(self, df, pip):
        fast, slow = self._smas(df)
        f, s = fast.iloc[-1], slow.iloc[-1]
        gap = (f - s) / pip
        side = "ABOVE" if gap > 0 else "BELOW"
        nxt = "SELL when it closes below the slow SMA" if gap > 0 else "BUY when it closes above the slow SMA"
        trend = gap - (fast.iloc[-4] - slow.iloc[-4]) / pip
        direction = "narrowing" if abs(gap) < abs(gap - trend) else "widening"
        return [f"Fast SMA({self.params['fast']}) = {f:.5f}, slow SMA({self.params['slow']}) = {s:.5f}.",
                f"Fast is {side} slow by {abs(gap):.1f} pips (gap {direction} over the last 3 candles).",
                f"Next signal: {nxt}."]
