import numpy as np
import pandas as pd

from app.indicators import adx
from app.strategies.base import Strategy, register


def rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0).where(gain.notna())


@register
class RsiReversion(Strategy):
    name = "rsi_reversion"
    description = ("Mean reversion: buy when RSI crosses back above the oversold level, "
                   "sell when it crosses back below the overbought level. Optional trend filter (EMA).")
    default_params = {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 0, "adx_max": 0}
    rules = [
        "Calculates RSI(period), a 0–100 momentum gauge. A low value means the price has fallen hard "
        "recently; a high value means it has risen hard.",
        "BUY when RSI was below `oversold` at the previous candle and closes at or above it now, "
        "meaning selling pressure is fading and the price may bounce.",
        "SELL when RSI was above `overbought` at the previous candle and closes at or below it now.",
        "Being oversold or overbought is not enough on its own. A signal only comes on the candle where RSI moves back out of that zone.",
        "Optional trend filter: if `trend_ema` > 0, it only BUYs when the close is above EMA(trend_ema) "
        "and only SELLs when it is below, so you trade pullbacks in the direction of the trend.",
        "The trade exits by its SL, its TP, the trailing stop, or an opposite signal (if Close on opposite = Yes).",
    ]
    notes = [
        "Mean reversion works in ranging markets. In a strong trend RSI can stay oversold or overbought "
        "for a long time, and counter-trend signals keep losing. The trend filter (e.g. 200) helps.",
        "Wider levels (25/75, 20/80) give fewer but stronger signals. A shorter period gives faster, noisier signals.",
        "It pairs well with a TP that is close to the SL (e.g. 1:1 to 1:1.5), because bounces are often short.",
    ]
    param_info = {
        "period": "Candles used to calculate RSI. 14 is standard; lower is faster and noisier.",
        "oversold": "RSI level treated as oversold. RSI crossing back above it gives a BUY.",
        "overbought": "RSI level treated as overbought. RSI crossing back below it gives a SELL.",
        "trend_ema": "EMA length for the trend filter; 0 = off. With 200, it only buys above the 200 EMA and only sells below it.",
        "adx_max": "Range filter: only trade when ADX(14) is BELOW this value (e.g. 25 = market not trending strongly). 0 = off.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        if not 0 < self.params["oversold"] < self.params["overbought"] < 100:
            raise ValueError("rsi_reversion: need 0 < oversold < overbought < 100")

    @property
    def min_bars(self) -> int:
        return max(int(self.params["period"]) * 3, int(self.params["trend_ema"]) + 5, 35 if self.params["adx_max"] else 0)

    def _ema(self, df):
        n = int(self.params["trend_ema"])
        return df["close"].ewm(span=n, adjust=False).mean() if n else None

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        r = rsi(df["close"], int(p["period"]))
        prev = r.shift(1)
        buy = (prev < p["oversold"]) & (r >= p["oversold"])
        sell = (prev > p["overbought"]) & (r <= p["overbought"])
        ema = self._ema(df)
        if ema is not None:
            buy &= df["close"] > ema
            sell &= df["close"] < ema
        if float(p["adx_max"]):
            calm = adx(df) < float(p["adx_max"])
            buy &= calm
            sell &= calm
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        p = self.params
        ema = self._ema(df)
        return {"overlays": {f"EMA {p['trend_ema']}": ema} if ema is not None else {},
                "panels": {f"RSI {p['period']}": {"values": rsi(df["close"], int(p["period"])),
                                                  "levels": [p["oversold"], p["overbought"]], "range": [0, 100]}}}

    def explain_state(self, df, pip):
        p = self.params
        r = rsi(df["close"], int(p["period"])).iloc[-1]
        if r < p["oversold"]:
            zone = f"OVERSOLD (below {p['oversold']}). A BUY comes when a candle closes with RSI back at or above {p['oversold']}."
        elif r > p["overbought"]:
            zone = f"OVERBOUGHT (above {p['overbought']}). A SELL comes when a candle closes with RSI back at or below {p['overbought']}."
        else:
            zone = (f"neutral. RSI must first drop below {p['oversold']} (for a BUY) or rise above "
                    f"{p['overbought']} (for a SELL), then cross back.")
        out = [f"RSI({p['period']}) = {r:.1f}: {zone}"]
        ema = self._ema(df)
        if ema is not None:
            c, e = df["close"].iloc[-1], ema.iloc[-1]
            out.append(f"Trend filter: close {c:.5f} is {'ABOVE' if c > e else 'BELOW'} EMA({p['trend_ema']}) "
                       f"{e:.5f}, so only {'BUY' if c > e else 'SELL'} signals are allowed right now.")
        return out
