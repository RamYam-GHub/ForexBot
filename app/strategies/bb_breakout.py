import numpy as np
import pandas as pd

from app.indicators import ema
from app.strategies.base import Strategy, register


def bollinger(close: pd.Series, n: int, k: float):
    """Middle (SMA n), upper and lower bands (± k population standard deviations) and BandWidth = (upper − lower) / middle."""
    mid = close.rolling(n).mean()
    sd = close.rolling(n).std(ddof=0)
    up, lo = mid + k * sd, mid - k * sd
    return mid, up, lo, (up - lo) / mid


@register
class BollingerBreakout(Strategy):
    """Bollinger Band Breakout Bot (volatility breakout): John Bollinger's "Method I". Volatility contracts
    (the Squeeze: BandWidth near its lowest of the last months), then the first close outside a band starts
    the move. Trend and volume filters are optional; exits are the bot's own (ATR) stops."""
    name = "bb_breakout"
    description = ("Bollinger Band Breakout Bot: after a Bollinger Squeeze (bands at their narrowest in months), "
                   "BUY the first close above the upper band, SELL the first close below the lower band. Market order.")
    default_params = {"period": 20, "std": 2.5, "squeeze_lookback": 120, "squeeze_pct": 20, "squeeze_within": 10,
                      "trend_ema": 200, "vol_mult": 0}
    # breakouts need room to run: ATR stops with break-even and an ATR trailing stop (the default ATR rule)
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 14,
                    "sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}
    rules = [
        "Calculates Bollinger Bands on the candle close: a middle band (SMA `period`, 20) and upper / lower bands "
        "`std` (2.5) standard deviations away, plus BandWidth = (upper − lower) ÷ middle.",
        "Squeeze: BandWidth is in the lowest `squeeze_pct` % (20) of its values over the last `squeeze_lookback` "
        "candles (120). The bands are unusually tight, so volatility is likely to expand.",
        "BUY at the close of the first candle that closes above the upper band (the previous close was inside it), "
        "when a Squeeze happened within the last `squeeze_within` candles (10).",
        "SELL on the mirror: the first close below the lower band after a Squeeze.",
        "Trend filter: BUY only above the `trend_ema` (200) EMA, SELL only below it (0 = off). With `vol_mult` > 0, "
        "the breakout candle's tick volume must be at least `vol_mult` × its 20-candle average.",
        "Entry is a market order. The strategy only decides when to enter. A trade exits by its SL, its TP, "
        "break-even, the trailing stop, or an opposite breakout (Close on opposite = Yes by default).",
    ]
    notes = [
        "Volatility runs in cycles: quiet, tight bands are followed by large moves. Waiting for a Squeeze skips most "
        "of the band pokes in an already-volatile market, which are usually reversals, not breakouts.",
        "Watch for the head-fake: a first push out of the bands that quickly reverses. The ATR stop limits the loss, "
        "and Close on opposite flips the trade if price then breaks the other band.",
        "Breakouts win less than half the time but the winners run, so the default stops are ATR-based: SL 1.5 × ATR, "
        "TP 3R, break-even at +1R and a 1 × ATR trailing stop from +1.5R.",
        "Set squeeze_pct to 0 for a plain band breakout (every first close outside a band), and see the Timeframe tips "
        "for the settings that tested best per timeframe.",
    ]
    param_info = {
        "period": "Candles in the middle band (SMA) and the standard deviation.",
        "std": "Band width in standard deviations.",
        "squeeze_lookback": "Candles of BandWidth history the Squeeze is measured against.",
        "squeeze_pct": "Squeeze = BandWidth in the lowest this % of the lookback. 0 = no Squeeze needed.",
        "squeeze_within": "The Squeeze must have happened within this many candles before the breakout.",
        "trend_ema": "Trend filter EMA length: BUY only above it, SELL only below it. 0 = off.",
        "vol_mult": "Breakout candle's tick volume must be ≥ this × its 20-candle average. 0 = off.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if int(p["period"]) < 2 or float(p["std"]) <= 0:
            raise ValueError("bb_breakout: 'period' must be at least 2 and 'std' above 0")
        if not 0 <= float(p["squeeze_pct"]) <= 100 or int(p["squeeze_within"]) < 1:
            raise ValueError("bb_breakout: 'squeeze_pct' must be 0–100 and 'squeeze_within' at least 1")

    @property
    def min_bars(self) -> int:
        p = self.params
        sq = int(p["squeeze_lookback"]) + int(p["squeeze_within"]) if float(p["squeeze_pct"]) else 0
        return max(int(p["period"]) + sq, int(p["trend_ema"]), 25) + 5

    def _bands(self, df):
        return bollinger(df["close"], int(self.params["period"]), float(self.params["std"]))

    def _squeeze(self, bw):
        p = self.params
        thr = bw.rolling(int(p["squeeze_lookback"]), min_periods=int(p["squeeze_lookback"]) // 2).quantile(float(p["squeeze_pct"]) / 100)
        return bw <= thr, thr

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        c = df["close"]
        mid, up, lo, bw = self._bands(df)
        buy = (c > up) & (c.shift(1) <= up.shift(1))
        sell = (c < lo) & (c.shift(1) >= lo.shift(1))
        if float(p["squeeze_pct"]):
            sq, _ = self._squeeze(bw)
            recent = sq.shift(1).astype(float).rolling(int(p["squeeze_within"]), min_periods=1).max() > 0
            buy &= recent
            sell &= recent
        if int(p["trend_ema"]):
            t = ema(c, int(p["trend_ema"]))
            buy &= c > t
            sell &= c < t
        if float(p["vol_mult"]) and "volume" in df and df["volume"].sum() > 0:
            loud = df["volume"] >= float(p["vol_mult"]) * df["volume"].rolling(20).mean().shift(1)
            buy &= loud
            sell &= loud
        return pd.Series(np.where(buy.fillna(False), 1, np.where(sell.fillna(False), -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        p = self.params
        mid, up, lo, bw = self._bands(df)
        ov = {f"BB {p['period']} upper": up, f"BB {p['period']} mid": mid, f"BB {p['period']} lower": lo}
        if int(p["trend_ema"]):
            ov[f"EMA {p['trend_ema']}"] = ema(df["close"], int(p["trend_ema"]))
        panel = {"values": bw * 100}
        if float(p["squeeze_pct"]):
            _, thr = self._squeeze(bw)
            panel["levels"] = [round(float(thr.iloc[-1]) * 100, 4)] if pd.notna(thr.iloc[-1]) else []
        return {"overlays": ov, "panels": {"BandWidth %": panel}}

    def explain_state(self, df, pip):
        p = self.params
        mid, up, lo, bw = self._bands(df)
        c = df["close"].iloc[-1]
        where = "ABOVE the upper band" if c > up.iloc[-1] else "BELOW the lower band" if c < lo.iloc[-1] else "inside the bands"
        lines = [f"Bands: upper {up.iloc[-1]:.5f}, middle {mid.iloc[-1]:.5f}, lower {lo.iloc[-1]:.5f} "
                 f"({(up.iloc[-1] - lo.iloc[-1]) / pip:.1f} pips wide). Close {c:.5f} is {where}."]
        if float(p["squeeze_pct"]):
            sq, thr = self._squeeze(bw)
            n = int(p["squeeze_within"])
            recent = bool(sq.iloc[-n:].any())
            lines.append(f"BandWidth {bw.iloc[-1] * 100:.3f} % (Squeeze level {thr.iloc[-1] * 100:.3f} %, lowest "
                         f"{p['squeeze_pct']} % of {p['squeeze_lookback']} candles): "
                         + ("Squeeze within the last %d candles, a breakout can trigger." % n if recent
                            else "no recent Squeeze, breakouts are ignored."))
        if int(p["trend_ema"]):
            t = ema(df["close"], int(p["trend_ema"])).iloc[-1]
            lines.append(f"Close is {'ABOVE' if c > t else 'BELOW'} EMA {p['trend_ema']} ({t:.5f}): only "
                         f"{'BUY' if c > t else 'SELL'} breakouts count.")
        lines.append(f"Next signal: BUY on a close above {up.iloc[-1]:.5f}, SELL on a close below {lo.iloc[-1]:.5f} "
                     "(the bands move each candle).")
        return lines
