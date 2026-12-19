import numpy as np
import pandas as pd

from app.strategies.base import Strategy, register


def session_day(index: pd.DatetimeIndex, start_hour: int = 0) -> pd.DatetimeIndex:
    """Session label of each candle: sessions start at start_hour UTC (0 = midnight, 7 = London, 13 = New York)."""
    off = pd.Timedelta(hours=int(start_hour))
    return (index - off).floor("D") + off


def session_vwap(df: pd.DataFrame, k: float, start_hour: int = 0):
    """VWAP anchored at each session start (00:00 UTC by default, as on the chart), its ± k standard-deviation bands and the candle's
    number in the session. Typical price (H+L+C)/3 weighted by tick volume; without volume every candle counts the same."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    v = df["volume"].astype(float) if "volume" in df and float(df["volume"].sum()) > 0 else pd.Series(1.0, index=df.index)
    v = v.clip(lower=1e-9)
    day = session_day(df.index, start_hour)
    g = lambda s: s.groupby(day).cumsum()
    cv = g(v)
    vwap = g(tp * v) / cv
    var = (g(tp * tp * v) / cv - vwap * vwap).clip(lower=0)
    sd = np.sqrt(var)
    n = pd.Series(1, index=df.index).groupby(day).cumsum()
    return vwap, vwap + k * sd, vwap - k * sd, n


@register
class VwapBot(Strategy):
    """VWAP Trading Bot, the two classic intraday VWAP setups. "pullback" (default): trade with the session's
    direction, buying a dip to VWAP that holds when VWAP is rising (and the mirror), target the outer band.
    "reversion": fade a stretch beyond the ± k σ VWAP band and target VWAP. Session = the UTC day."""
    name = "vwap_bot"
    description = ("VWAP Trading Bot: intraday. Pullback mode BUYs a dip to a rising session VWAP that holds and "
                   "exits at the upper band; reversion mode fades closes beyond the ± 2σ bands back to VWAP. Market order.")
    default_params = {"mode": "pullback", "band_mult": 2.0, "slope_len": 10, "min_session_bars": 3, "session_exit": True,
                      "session_hour": 0}
    timeframes = ["M1", "M5", "M15", "M30", "H1"]
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 14,
                    "sl_atr": 1.5, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}
    rules = [
        "Calculates the session VWAP: the average of the typical price (high + low + close) ÷ 3 weighted by tick "
        "volume, restarting every day at `session_hour` UTC (0 = 00:00 UTC, 05:30 IST), and bands `band_mult` (2.0) volume-weighted standard "
        "deviations above and below it. The first `min_session_bars` (3) candles of a session give no signals.",
        "Pullback mode (`mode` = pullback): BUY at the close of a candle whose low touched VWAP but which closed above "
        "it, after the previous close was also above VWAP, while VWAP is higher than `slope_len` (10) candles ago. "
        "SELL on the mirror (high touched VWAP, close below a falling VWAP). Exit: a BUY closes when a candle closes "
        "at or above the upper band (target) or below VWAP (the trend failed); a SELL the mirror.",
        "Reversion mode (`mode` = reversion): BUY at the first close below the lower band, SELL at the first close "
        "above the upper band. Exit: a BUY closes when a candle closes at or above VWAP; a SELL at or below it.",
        "With `session_exit` = true every trade is also closed at the last candle of the session: VWAP restarts "
        "there, so the setup no longer exists.",
        "Entry is a market order. The exits above are the strategy's own exit rule, checked at each candle close; "
        "stops are the bot's own (default SL 1.5 × ATR, no take profit).",
    ]
    notes = [
        "VWAP is the price institutions benchmark their fills against, so it often acts as support in an up-day and "
        "resistance in a down-day. Pullback mode trades with that; reversion mode fades over-extension.",
        "Intraday only (M1–H1). Tick volume is used as volume; for forex, gold and CFD crypto that is the usual "
        "approximation.",
        "Pullback mode needs a trending session; reversion mode works in ranging sessions and fails on trend days. "
        "The Timeframe tips say which tested best where.",
    ]
    param_info = {
        "mode": "pullback = buy dips to a rising VWAP / sell rallies to a falling one; reversion = fade the ± bands.",
        "band_mult": "Band width in volume-weighted standard deviations (targets in pullback mode, entries in reversion).",
        "slope_len": "Pullback mode: VWAP must be higher (BUY) / lower (SELL) than this many candles ago.",
        "min_session_bars": "No signals in the first this many candles of a session (VWAP is unstable there).",
        "session_exit": "Close trades at the last candle of the session (true / false).",
        "session_hour": "Hour (UTC) the VWAP session starts: 0 = midnight (as on the chart), 7 = London open, 13 = New York open.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if p["mode"] not in ("pullback", "reversion"):
            raise ValueError("vwap_bot: 'mode' must be pullback or reversion")
        if float(p["band_mult"]) <= 0 or int(p["slope_len"]) < 1:
            raise ValueError("vwap_bot: 'band_mult' must be above 0 and 'slope_len' at least 1")
        p["session_exit"] = str(p["session_exit"]).lower() in ("1", "true", "yes", "on")

    @property
    def min_bars(self) -> int:
        return 300

    def _vw(self, df):
        return session_vwap(df, float(self.params["band_mult"]), int(self.params["session_hour"]))

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        vwap, up, lo, n = self._vw(df)
        c, h, l = df["close"], df["high"], df["low"]
        day = session_day(df.index, int(p["session_hour"]))
        same = pd.Series(day == np.roll(day, 1), index=df.index)    # previous candle is in the same session
        ok = (n > int(p["min_session_bars"])) & same
        if p["mode"] == "pullback":
            k = int(p["slope_len"])
            rising = (vwap > vwap.shift(k)) & (n > k)
            buy = ok & rising & (l <= vwap) & (c > vwap) & (c.shift(1) > vwap.shift(1))
            sell = ok & (vwap < vwap.shift(k)) & (n > k) & (h >= vwap) & (c < vwap) & (c.shift(1) < vwap.shift(1))
        else:
            buy = ok & (c < lo) & ~(c.shift(1) < lo.shift(1))
            sell = ok & (c > up) & ~(c.shift(1) > up.shift(1))
        return pd.Series(np.where(buy.fillna(False), 1, np.where(sell.fillna(False), -1, 0)), index=df.index, dtype=int)

    def generate_exits(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        vwap, up, lo, n = self._vw(df)
        c = df["close"]
        if p["mode"] == "pullback":
            lx, sx = (c >= up) | (c < vwap), (c <= lo) | (c > vwap)
        else:
            lx, sx = c >= vwap, c <= vwap
        lx, sx = lx.fillna(False).to_numpy(), sx.fillna(False).to_numpy()
        out = np.where(lx & sx, 2, np.where(lx, 1, np.where(sx, -1, 0)))
        if p["session_exit"] and len(df) > 1:
            step = pd.Series(df.index).diff().median()
            h = int(p["session_hour"])
            last = session_day(df.index + step, h) != session_day(df.index, h)   # this candle ends the session
            out = np.where(last, 2, out)
        return pd.Series(out, index=df.index, dtype=int)

    def indicators(self, df):
        vwap, up, lo, _ = self._vw(df)
        k = self.params["band_mult"]
        return {"overlays": {"VWAP": vwap, f"VWAP +{k}σ": up, f"VWAP −{k}σ": lo}, "panels": {}}

    def explain_state(self, df, pip):
        p = self.params
        vwap, up, lo, n = self._vw(df)
        c = df["close"].iloc[-1]
        lines = [f"Session VWAP {vwap.iloc[-1]:.5f} (candle {int(n.iloc[-1])} of today's UTC session), bands "
                 f"{lo.iloc[-1]:.5f} – {up.iloc[-1]:.5f}. Close {c:.5f} is {'ABOVE' if c > vwap.iloc[-1] else 'BELOW'} VWAP "
                 f"by {abs(c - vwap.iloc[-1]) / pip:.1f} pips."]
        if p["mode"] == "pullback":
            k = int(p["slope_len"])
            d = "rising" if vwap.iloc[-1] > vwap.iloc[-1 - k] else "falling"
            lines.append(f"VWAP is {d} over the last {k} candles: only {'BUY dips to' if d == 'rising' else 'SELL rallies to'} "
                         "VWAP count.")
            lines.append(f"Next signal: {'BUY when a candle dips to VWAP and closes above it' if d == 'rising' else 'SELL when a candle rallies to VWAP and closes below it'}.")
        else:
            lines.append(f"Next signal: BUY on a close below {lo.iloc[-1]:.5f}, SELL on a close above {up.iloc[-1]:.5f}; "
                         "exit back at VWAP.")
        return lines
