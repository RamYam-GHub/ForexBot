import numpy as np
import pandas as pd

from app.indicators import adx, atr, ema
from app.strategies.base import Strategy, register


@register
class EmaCrossTrend(Strategy):
    """EMA Crossover Trend Bot: a fast/slow EMA cross, taken only in the direction of a long trend EMA and only
    when ADX says the market is trending. Stops are sized from ATR so they follow the market's volatility."""
    name = "ema_cross_trend"
    description = ("EMA Crossover Trend Bot: BUY when EMA 9 crosses above EMA 21 with price above EMA 200 and ADX "
                   "trending; SELL on the mirror. ATR stop, 2R target, market order.")
    default_params = {"fast": 9, "slow": 21, "trend_ema": 200, "adx_min": 20, "sl_atr": 1.5, "rr": 2.0}
    sets_own_stops = True
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "risk_percent": 1.0, "stop_mode": "pips",
                    "trail_pips": None, "trail_atr": None, "breakeven_r": None, "max_hold_bars": None}
    rules = [
        "Calculates three exponential moving averages (EMA) of the candle close: fast (`fast`, 9), slow (`slow`, 21) "
        "and trend (`trend_ema`, 200), plus ADX(14) and ATR(14).",
        "BUY at the close of a candle where the fast EMA crosses above the slow EMA (it was below at the previous "
        "close), the close is above the trend EMA, and ADX(14) is at least `adx_min`.",
        "SELL on the mirror: the fast EMA crosses below the slow EMA, the close is below the trend EMA and ADX ≥ `adx_min`.",
        "Entry is a market order at the next candle's open, so there's no waiting for a limit price.",
        "Stop loss: `sl_atr` × ATR(14) (1.5) from the signal candle's close. Take profit: `rr` × that distance (2R). "
        "The bot's own SL/TP pip fields are ignored.",
        "A trade also closes on the opposite cross when Close on opposite = Yes (the default for this strategy).",
    ]
    notes = [
        "Trend-following: the 200 EMA keeps it on the side of the bigger trend and ADX keeps it out of flat markets, "
        "which cuts most of the whipsaws a plain EMA cross suffers.",
        "Expect a win rate around 35–45% with winners about twice the size of losers; the edge comes from the 2R target.",
        "Works best from M30 to H4. On M1–M5 the spread and noise eat the edge. Set adx_min to 0 to switch the ADX filter off, "
        "or trend_ema to 0 to switch the trend filter off.",
    ]
    param_info = {
        "fast": "Candles in the fast EMA. Must be smaller than slow.",
        "slow": "Candles in the slow EMA.",
        "trend_ema": "Trend filter EMA length: BUY only above it, SELL only below it. 0 = off.",
        "adx_min": "Only trade when ADX(14) is at least this value. 0 = off.",
        "sl_atr": "Stop-loss distance in ATR(14) from the signal candle's close.",
        "rr": "Take profit as a multiple of the stop distance (2 = 2R).",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if int(p["fast"]) < 1 or int(p["fast"]) >= int(p["slow"]):
            raise ValueError("ema_cross_trend: 'fast' must be at least 1 and smaller than 'slow'")
        if float(p["sl_atr"]) <= 0 or float(p["rr"]) <= 0:
            raise ValueError("ema_cross_trend: sl_atr and rr must be > 0")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["slow"]), int(p["trend_ema"]), 30 if float(p["adx_min"]) else 0, 15) + 5

    def _emas(self, df):
        return ema(df["close"], int(self.params["fast"])), ema(df["close"], int(self.params["slow"]))

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        fast, slow = self._emas(df)
        valid = pd.Series(np.arange(len(df)) >= int(p["slow"]), index=df.index)
        up, was_up = fast > slow, fast.shift(1) > slow.shift(1)
        buy, sell = valid & up & ~was_up, valid & ~up & was_up
        if int(p["trend_ema"]):
            t = ema(df["close"], int(p["trend_ema"]))
            buy &= df["close"] > t
            sell &= df["close"] < t
        if float(p["adx_min"]):
            strong = adx(df) >= float(p["adx_min"])
            buy &= strong
            sell &= strong
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def generate_orders(self, df: pd.DataFrame) -> pd.DataFrame:
        sig = self.generate_signals(df)
        risk = float(self.params["sl_atr"]) * atr(df)
        c, rr = df["close"], float(self.params["rr"])
        sl = np.where(sig == 1, c - risk, np.where(sig == -1, c + risk, np.nan))
        tp = np.where(sig == 1, c + rr * risk, np.where(sig == -1, c - rr * risk, np.nan))
        out = pd.DataFrame({"signal": sig, "sl": sl, "tp": tp}, index=df.index)
        out.loc[~np.isfinite(risk) | (risk <= 0), "signal"] = 0
        return out

    def indicators(self, df):
        p = self.params
        fast, slow = self._emas(df)
        ov = {f"EMA {p['fast']}": fast, f"EMA {p['slow']}": slow}
        if int(p["trend_ema"]):
            ov[f"EMA {p['trend_ema']}"] = ema(df["close"], int(p["trend_ema"]))
        panels = {}
        if float(p["adx_min"]):
            panels["ADX 14"] = {"values": adx(df), "levels": [float(p["adx_min"])], "range": [0, 60]}
        return {"overlays": ov, "panels": panels}

    def explain_state(self, df, pip):
        p = self.params
        fast, slow = self._emas(df)
        f, s, c = fast.iloc[-1], slow.iloc[-1], df["close"].iloc[-1]
        lines = [f"EMA {p['fast']} = {f:.5f}, EMA {p['slow']} = {s:.5f} ({'above' if f > s else 'below'} by "
                 f"{abs(f - s) / pip:.1f} pips)."]
        if int(p["trend_ema"]):
            t = ema(df["close"], int(p["trend_ema"])).iloc[-1]
            lines.append(f"Close {c:.5f} is {'ABOVE' if c > t else 'BELOW'} EMA {p['trend_ema']} ({t:.5f}): "
                         f"only {'BUY' if c > t else 'SELL'} crosses count.")
        if float(p["adx_min"]):
            a = adx(df).iloc[-1]
            lines.append(f"ADX(14) = {a:.1f}: {'trending, signals allowed' if a >= float(p['adx_min']) else 'too flat, signals blocked'} "
                         f"(needs ≥ {p['adx_min']}).")
        lines.append(f"Next signal: {'SELL when EMA ' + str(p['fast']) + ' crosses below EMA ' + str(p['slow']) if f > s else 'BUY when EMA ' + str(p['fast']) + ' crosses above EMA ' + str(p['slow'])}.")
        return lines
