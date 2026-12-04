"""Bollinger Band mean reversion with a range (ADX) filter.

Research basis: Bollinger-band fades are a standard mean-reversion system. Practitioner guides
(e.g. Van Tharp's 'Mechanical Trading Systems') add a regime filter, either low ADX or a trend
filter, so the system only fades moves when the market is ranging. See advice.py for our own
backtests.
"""
import numpy as np
import pandas as pd

from app.indicators import adx, ema
from app.strategies.base import Strategy, register


@register
class BollingerReversion(Strategy):
    name = "bollinger_reversion"
    description = ("Mean reversion: BUY when a candle closes back inside the lower Bollinger Band, SELL when it closes back "
                   "inside the upper band. Only trades when ADX says the market is ranging (optional trend filter).")
    default_params = {"period": 20, "std": 2.0, "adx_max": 25, "trend_ema": 0}
    rules = [
        "Bollinger Bands: middle = SMA(`period`) of the close; upper and lower bands = middle ± `std` × the standard "
        "deviation of the close over the same period.",
        "BUY when the previous candle closed below the lower band and this candle closes back above it (the stretch "
        "down is fading).",
        "SELL when the previous candle closed above the upper band and this candle closes back below it.",
        "Range filter: with `adx_max` > 0 it only trades while ADX(14) is below that level, so the market is not in a "
        "strong trend. Fading strong trends is where band systems lose most.",
        "Optional trend filter: with `trend_ema` > 0 it only BUYs above that EMA and only SELLs below it (buy dips in uptrends).",
        "Exits come from the bot's SL/TP/trailing. A target around the middle band (about 1–1.5× the SL) suits it.",
    ]
    notes = [
        "Mean reversion wins often (typically 55–65%) with small gains, so keep the TP close and the SL a bit wider than the TP.",
        "Works best on ranging pairs and quiet sessions. Avoid running it into big news, when bands get broken and keep going.",
        "2.0 standard deviations is standard. 2.5 gives fewer but more stretched signals.",
    ]
    param_info = {
        "period": "Candles for the middle SMA and the standard deviation. 20 is standard.",
        "std": "Band width in standard deviations. 2.0 is standard; higher = fewer, more extreme signals.",
        "adx_max": "Only trade when ADX(14) is below this (ranging market). 0 = off. 20–25 is typical.",
        "trend_ema": "Trend filter EMA length, 0 = off.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        if int(self.params["period"]) < 5 or float(self.params["std"]) <= 0:
            raise ValueError("bollinger_reversion: period must be >= 5 and std > 0")

    @property
    def min_bars(self) -> int:
        return max(int(self.params["period"]), int(self.params["trend_ema"]), 35) + 5

    def _bands(self, df):
        n, k = int(self.params["period"]), float(self.params["std"])
        mid = df["close"].rolling(n).mean()
        sd = df["close"].rolling(n).std(ddof=0)
        return mid, mid + k * sd, mid - k * sd

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        mid, up, lo = self._bands(df)
        c, pc = df["close"], df["close"].shift(1)
        buy = (pc < lo.shift(1)) & (c >= lo)
        sell = (pc > up.shift(1)) & (c <= up)
        if float(self.params["adx_max"]):
            calm = adx(df) < float(self.params["adx_max"])
            buy &= calm
            sell &= calm
        if int(self.params["trend_ema"]):
            e = ema(c, int(self.params["trend_ema"]))
            buy &= c > e
            sell &= c < e
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        mid, up, lo = self._bands(df)
        ov = {"BB upper": up, "BB mid": mid, "BB lower": lo}
        if int(self.params["trend_ema"]):
            ov[f"EMA {self.params['trend_ema']}"] = ema(df["close"], int(self.params["trend_ema"]))
        panels = {}
        if float(self.params["adx_max"]):
            panels["ADX 14"] = {"values": adx(df), "levels": [float(self.params["adx_max"])], "range": [0, 60]}
        return {"overlays": ov, "panels": panels}

    def explain_state(self, df, pip):
        mid, up, lo = self._bands(df)
        c = df["close"].iloc[-1]
        out = [f"Bands: upper {up.iloc[-1]:.5g}, middle {mid.iloc[-1]:.5g}, lower {lo.iloc[-1]:.5g}; last close {c:.5g}."]
        if c < lo.iloc[-1]:
            out.append("Close is BELOW the lower band: a BUY comes when a candle closes back above it.")
        elif c > up.iloc[-1]:
            out.append("Close is ABOVE the upper band: a SELL comes when a candle closes back below it.")
        else:
            out.append("Close is inside the bands: the price must first close outside a band, then back inside.")
        if float(self.params["adx_max"]):
            a = adx(df).iloc[-1]
            out.append(f"ADX(14) = {a:.1f}: {'ranging, so signals are allowed' if a < float(self.params['adx_max']) else 'trending, so signals are blocked'} "
                       f"(limit {self.params['adx_max']}).")
        return out
