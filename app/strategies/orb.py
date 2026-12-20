import numpy as np
import pandas as pd

from app.indicators import ema
from app.strategies.base import Strategy, register


def opening_ranges(df: pd.DataFrame, open_hour: int, open_minute: int, range_minutes: int):
    """Per candle: its session start, minutes since the session opened, and the opening range high / low of that
    session (NaN until the range is complete, or if candles are missing from it)."""
    t = df.index
    off = pd.Timedelta(hours=int(open_hour), minutes=int(open_minute))
    sess = (t - off).floor("D") + off
    el = (t - sess).total_seconds() / 60
    el = pd.Series(np.asarray(el), index=t)
    tf = float(pd.Series(t).diff().dt.total_seconds().median() / 60) if len(t) > 1 else 1.0
    in_r = el < range_minutes
    g = pd.Series(sess, index=t)
    hi = df["high"].where(in_r).groupby(g).transform("max")
    lo = df["low"].where(in_r).groupby(g).transform("min")
    n = in_r.astype(int).groupby(g).transform("sum")
    need = max(1, int(round(range_minutes / tf)))
    ok = (n >= need) & (el >= range_minutes)
    return g, el, hi.where(ok), lo.where(ok), tf


@register
class Orb(Strategy):
    """Opening Range Breakout (Toby Crabel / the classic intraday ORB): mark the high and low of the first minutes
    after a market opens, then trade the first candle that closes outside that range, in the breakout's direction.
    Trades are closed the same day."""
    name = "orb"
    description = ("Opening Range Breakout Bot: marks the high / low of the first 30 minutes after the London open "
                   "(08:00 UTC), BUYs the first close above it, SELLs the first close below it, and closes the trade "
                   "the same day. Market order.")
    timeframes = ["M1", "M5", "M15", "M30"]
    default_params = {"open_hour": 8, "open_minute": 0, "range_minutes": 30, "trade_hours": 3, "exit_hours": 8,
                      "one_trade": True, "fail_exit": "opposite", "max_range_mult": 0.0, "min_range_mult": 0.0,
                      "trend_ema": 0}
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 14,
                    "sl_atr": 4, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}
    rules = [
        "Each day the session opens at `open_hour`:`open_minute` UTC (default 08:00, the London open in winter; 7 in summer, 13:30 = New "
        "York stock open, 00:00 = Tokyo / midnight). The opening range is the highest high and lowest low of the "
        "candles in the first `range_minutes` (30) minutes.",
        "Optional filter: the day is skipped if the range is wider than `max_range_mult` × the median range of the last "
        "20 sessions (the move already happened; 0 = off, the default) or narrower than `min_range_mult` × that median (0 = off). Days with "
        "missing candles in the range are skipped.",
        "BUY at the close of the first candle, within `trade_hours` (3) hours after the range, that closes above the "
        "range high; SELL at the first close below the range low. With `one_trade` = true only the first breakout of "
        "the day is traded. Optional `trend_ema`: BUY only above that EMA, SELL only below it (0 = off).",
        "Exit rule: `fail_exit` = opposite closes a BUY when a candle closes back below the range low (SELL: above the "
        "high); mid = back through the middle of the range; none = off. Every trade still open is closed at the close "
        "of the last candle before `exit_hours` (8) hours after the open.",
        "Entry is a market order. Stops are the bot's own: by default a wide 4 × ATR safety stop and no take profit; "
        "the range exit and the time exit end most trades.",
    ]
    notes = [
        "The opening range captures the first battle after a big market opens; a close outside it often starts the "
        "day's trend, and the time exit keeps the bot out of overnight risk.",
        "Breakouts fail often: expect 35–45 % winners. In our backtests the edge was thin (profit factor 1.1–1.25 at "
        "best), the range-width filter and the mid-range exit made results worse, and a tight ATR stop / fixed target "
        "did worse than the wide stop with the range and time exits.",
        "Times are UTC and do not follow daylight saving: London opens at 08:00 UTC in winter and 07:00 in summer.",
        "See the Timeframe tips for the settings and timeframes that tested best.",
    ]
    param_info = {
        "open_hour": "Session open hour, UTC (7 = London, 13 = New York with open_minute 30, 0 = Tokyo).",
        "open_minute": "Session open minute.",
        "range_minutes": "Length of the opening range in minutes (15, 30, 60…). Must cover at least one candle.",
        "trade_hours": "How many hours after the range a breakout may still be traded.",
        "exit_hours": "Close open trades this many hours after the session open (1–23).",
        "one_trade": "Only the first breakout of the day (true) or one per direction (false).",
        "fail_exit": "opposite = exit when price closes back beyond the other side of the range; mid = back through its middle; none = off.",
        "max_range_mult": "Skip days whose range is wider than this × the 20-session median. 0 = off.",
        "min_range_mult": "Skip days whose range is narrower than this × the 20-session median. 0 = off.",
        "trend_ema": "Trend filter EMA (BUY only above, SELL only below). 0 = off.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        p["one_trade"] = str(p["one_trade"]).lower() in ("1", "true", "yes", "on")
        if not 0 <= int(p["open_hour"]) <= 23 or not 0 <= int(p["open_minute"]) <= 59:
            raise ValueError("orb: open_hour 0–23 and open_minute 0–59")
        if int(p["range_minutes"]) < 1 or float(p["trade_hours"]) <= 0:
            raise ValueError("orb: range_minutes ≥ 1 and trade_hours > 0 are required")
        if not int(p["range_minutes"]) / 60 < float(p["exit_hours"]) <= 23:
            raise ValueError("orb: exit_hours must be after the range and at most 23")
        if p["fail_exit"] not in ("opposite", "mid", "none"):
            raise ValueError("orb: fail_exit must be opposite, mid or none")

    @property
    def min_bars(self) -> int:
        return max(300, int(self.params["trend_ema"]) + 5)

    def _ranges(self, df):
        p = self.params
        g, el, hi, lo, tf = opening_ranges(df, int(p["open_hour"]), int(p["open_minute"]), int(p["range_minutes"]))
        width = (hi - lo)
        per = width.groupby(g).first().dropna()
        med = per.rolling(20, min_periods=5).median().shift(1)
        m = g.map(med)
        ok = width.notna()
        if float(p["max_range_mult"]):
            ok &= ~(width > float(p["max_range_mult"]) * m)
        if float(p["min_range_mult"]):
            ok &= ~(width < float(p["min_range_mult"]) * m)
        return g, el, hi, lo, ok, tf

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        g, el, hi, lo, ok, tf = self._ranges(df)
        c = df["close"]
        rm = int(p["range_minutes"])
        window = ok & (el >= rm) & (el < rm + float(p["trade_hours"]) * 60) & (el + tf <= float(p["exit_hours"]) * 60)
        up, dn = window & (c > hi), window & (c < lo)
        if int(p["trend_ema"]):
            t = ema(c, int(p["trend_ema"]))
            up_f, dn_f = up & (c > t), dn & (c < t)
        else:
            up_f, dn_f = up, dn
        if p["one_trade"]:
            # the day's first close outside the range decides; if the trend filter rejects it, there is no trade
            brk = up | dn
            first = brk & (brk.astype(int).groupby(g).cumsum() == 1)
            buy, sell = first & up_f, first & dn_f
        else:
            buy = up_f & (up_f.astype(int).groupby(g).cumsum() == 1)
            sell = dn_f & (dn_f.astype(int).groupby(g).cumsum() == 1)
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def generate_exits(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        g, el, hi, lo, ok, tf = self._ranges(df)
        c = df["close"]
        eh = float(p["exit_hours"]) * 60
        timed = (el + tf >= eh)
        lx = pd.Series(False, index=df.index)
        sx = pd.Series(False, index=df.index)
        if p["fail_exit"] != "none":
            lvl_l = lo if p["fail_exit"] == "opposite" else (hi + lo) / 2
            lvl_h = hi if p["fail_exit"] == "opposite" else (hi + lo) / 2
            lx = (c < lvl_l).fillna(False)
            sx = (c > lvl_h).fillna(False)
        both = timed | (lx & sx)
        return pd.Series(np.where(both, 2, np.where(lx, 1, np.where(sx, -1, 0))), index=df.index, dtype=int)

    def indicators(self, df):
        g, el, hi, lo, ok, tf = self._ranges(df)
        return {"overlays": {"Range high": hi, "Range low": lo}, "panels": {}}

    def explain_state(self, df, pip):
        p = self.params
        g, el, hi, lo, ok, tf = self._ranges(df)
        rm, e = int(p["range_minutes"]), el.iloc[-1]
        opn = f"{int(p['open_hour']):02d}:{int(p['open_minute']):02d} UTC"
        if e < rm:
            return [f"Session opened at {opn}; the opening range is still forming ({e:.0f} of {rm} minutes).",
                    "No signal until the range is complete."]
        if np.isnan(hi.iloc[-1]):
            return [f"No complete opening range for today's session ({opn}): candles are missing."]
        w = (hi.iloc[-1] - lo.iloc[-1]) / pip
        lines = [f"Opening range ({opn}, first {rm} min): high {hi.iloc[-1]:.5f}, low {lo.iloc[-1]:.5f} ({w:.1f} pips)."]
        if not ok.iloc[-1]:
            lines.append("Today is skipped: the range is outside the allowed width versus the last 20 sessions.")
        elif e >= rm + float(p["trade_hours"]) * 60:
            lines.append(f"The breakout window ({p['trade_hours']} h after the range) has closed for today.")
        else:
            lines.append("Next signal: BUY on a close above the range high, SELL on a close below the range low.")
        lines.append(f"Open trades are closed {p['exit_hours']} h after the open.")
        return lines
