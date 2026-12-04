"""Port of the TradingView Pine strategy "3 Custom IST Fibonacci Breakout Sessions" (pinescripts/Session Hr trade.txt).

For each session (default 05:30, 12:30, 17:30 IST):
  Candle A = first `range_minutes` (60)  -> high / low define the range R
  Candle B = next `entry_window_minutes` (60) -> first touch of A-high = BUY, first touch of A-low = SELL
Levels (Fibonacci-style extensions of the A range):
  1.5  = high + 0.5 R   BUY take profit
  1.0  = high           BUY entry
  0.5  = low  + 0.5 R   stop loss for both sides
  0.0  = low            SELL entry
 -0.5  = low  - 0.5 R   SELL take profit
Runs on M1 candles. Bar times must be real UTC (the MT5 broker converts server time).
"""
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from app.strategies.base import Strategy, register

LEVEL_NAMES = ("TP 1.5", "BUY 1.0 (A high)", "SL 0.5 (mid)", "SELL 0.0 (A low)", "TP -0.5")


@register
class SessionFibBreakout(Strategy):
    name = "session_fib_breakout"
    description = ("Session breakout (from the Pine script 'Session Hr trade'): a 1-hour range candle A, then BUY at the "
                   "first touch of its high / SELL at its low during the next hour, SL at the midpoint, TP at ±0.5 range.")
    timeframes = ["M1"]
    sets_own_stops = True
    default_params = {
        "sessions": "05:30,12:30,17:30",
        "timezone": "Asia/Kolkata",
        "range_minutes": 60,
        "entry_window_minutes": 60,
        "tp_extension": 0.5,
        "sl_level": 0.5,
        "max_entry_slip": 0.25,
        "one_trade_per_day": False,
        "min_range_pct": 0,
    }
    rules = [
        "Each day, for every session start time in `sessions` (in `timezone`, IST by default):",
        "Candle A: the highest high and lowest low of the 1-minute candles in the first `range_minutes` "
        "(e.g. 05:30–06:30) define the range R = high − low.",
        "When candle A closes, the levels are fixed: 1.0 = A high (BUY entry), 0.0 = A low (SELL entry), "
        "0.5 = midpoint (stop loss), 1.5 = high + 0.5·R (BUY target) and −0.5 = low − 0.5·R (SELL target).",
        "Candle B (the next `entry_window_minutes`, e.g. 06:30–07:30): on the first 1-minute candle whose high reaches "
        "the A high → BUY; whose low reaches the A low → SELL. If both are touched in the same minute, it's a BUY when "
        "that minute opened at or below the midpoint, otherwise a SELL.",
        "Only the first touch counts: at most one trade per session. With `one_trade_per_day` = true, only the "
        "first session that triggers each day trades.",
        "The order is a market order sent when that 1-minute candle closes, so usually within about a minute of the touch. "
        "SL and TP are the fixed price levels above, so the bot's SL pips / TP pips fields are ignored.",
        "If the price has already run more than `max_entry_slip` × R beyond the entry level (or past the SL or TP) by the "
        "time the order would be sent, the trade is skipped, because the reward would be too small for the risk.",
        "If no touch happens before candle B ends, there is no trade for that session.",
    ]
    notes = [
        "Run this bot on the M1 timeframe. The strategy reads 1-minute candles, like the Pine script's lower-timeframe data.",
        "Risk:reward is 1:1 by default (entry at the range edge, SL 0.5·R away, TP 0.5·R away). Wider A ranges mean "
        "wider stops, so Risk % sizing keeps the money at risk constant.",
        "Recommended bot settings: Max positions 1, Close on opposite No (like the Pine script, which only enters when "
        "flat), and Trailing pips empty (the Pine script has no trailing stop).",
        "Differences from TradingView: the Pine script fills a limit order exactly at the level. Here the entry is the market price "
        "when the touch candle closes, so it can be a little worse. All sessions use the 'first touch' rule; the Pine script's "
        "session 1 additionally required a fresh cross.",
        "Backtest on M1 history with the live spread (leave Spread empty). Gold's spread is a large part of a small range.",
    ]
    param_info = {
        "sessions": "Comma-separated session start times (HH:MM) in `timezone`. Remove a time to disable that session, e.g. \"12:30,17:30\".",
        "timezone": "Time zone of the session times, e.g. Asia/Kolkata (IST), Europe/London, UTC.",
        "range_minutes": "Length of candle A (the range), in minutes. 60 = one hour, as in the Pine script.",
        "entry_window_minutes": "Length of candle B (the entry window after the range), in minutes.",
        "tp_extension": "Take profit distance beyond the entry level as a fraction of the range. 0.5 = the 1.5 / −0.5 levels.",
        "sl_level": "Stop loss position inside the range: 0.5 = midpoint; 0 = the opposite end of the range (wider stop).",
        "max_entry_slip": "Skip the trade if the entry would be more than this × range beyond the level. 0 = never skip.",
        "one_trade_per_day": "true = only the first session that triggers each day trades (Pine 'Maximum One Trade Per Day').",
        "min_range_pct": "Skip a session whose range is smaller than this fraction of that session's median range over the last "
                         "20 days (e.g. 0.5). Tiny ranges give breakouts that fail more often. 0 = off.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        try:
            self.tz = ZoneInfo(str(p["timezone"]))
        except Exception:
            raise ValueError(f"session_fib_breakout: unknown timezone {p['timezone']!r} (e.g. Asia/Kolkata)")
        self.a, self.b = int(p["range_minutes"]), int(p["entry_window_minutes"])
        if self.a <= 0 or self.b <= 0:
            raise ValueError("session_fib_breakout: range_minutes and entry_window_minutes must be > 0")
        starts = []
        for s in str(p["sessions"]).split(","):
            s = s.strip()
            if not s:
                continue
            try:
                hh, mm = (int(x) for x in s.split(":"))
            except ValueError:
                raise ValueError(f"session_fib_breakout: bad session time {s!r}, use HH:MM")
            m = hh * 60 + mm
            if not (0 <= hh < 24 and 0 <= mm < 60):
                raise ValueError(f"session_fib_breakout: bad session time {s!r}")
            if m + self.a + self.b > 1440:
                raise ValueError(f"session_fib_breakout: session {s} + range + window crosses midnight")
            starts.append(m)
        if not starts:
            raise ValueError("session_fib_breakout: at least one session time is required")
        self.starts = sorted(set(starts))
        if float(p["tp_extension"]) <= 0:
            raise ValueError("session_fib_breakout: tp_extension must be > 0")
        if not 0 <= float(p["sl_level"]) < 1:
            raise ValueError("session_fib_breakout: sl_level must be between 0 and 1 (0.5 = midpoint)")
        if float(p["max_entry_slip"]) < 0:
            raise ValueError("session_fib_breakout: max_entry_slip must be >= 0")

    @property
    def min_bars(self) -> int:
        # the range filter needs a few days of history to know the session's normal range
        return 1440 * 6 if float(self.params["min_range_pct"]) > 0 else self.a + self.b + 240

    # ------------------------------------------------------------------ core
    def _compute(self, df: pd.DataFrame) -> dict:
        n = len(df)
        idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
        local = idx.tz_convert(self.tz)
        mins = (local.hour * 60 + local.minute).to_numpy()
        days = (local.year * 10000 + local.month * 100 + local.day).to_numpy()
        hi, lo, op = df["high"].to_numpy(), df["low"].to_numpy(), df["open"].to_numpy()
        ext, slv = float(self.params["tp_extension"]), float(self.params["sl_level"])
        slip, one_per_day = float(self.params["max_entry_slip"]), bool(self.params["one_trade_per_day"])

        nan = np.full(n, np.nan)
        out = {"signal": np.zeros(n, dtype=int), "sl": nan.copy(), "tp": nan.copy(),
               "level": nan.copy(), "max_entry": nan.copy(), "session": np.full(n, -1)}
        lv = {k: nan.copy() for k in LEVEL_NAMES}
        windows = []  # (session no, A start idx, B indices, H, L) for explain_state
        min_pct, past = float(self.params.get("min_range_pct", 0)), {k: [] for k in range(len(self.starts))}

        for d in pd.unique(days):
            dmask = days == d
            traded = False
            for k, S in enumerate(self.starts):
                ia = np.flatnonzero(dmask & (mins >= S) & (mins < S + self.a))
                ib = np.flatnonzero(dmask & (mins >= S + self.a) & (mins < S + self.a + self.b))
                if len(ia) == 0:
                    continue
                # range must be complete: data has to start at/before the A start, and A mostly present
                if (ia[0] == 0 and mins[0] > S) or len(ia) < self.a * 0.5:
                    continue
                H, L = float(hi[ia].max()), float(lo[ia].min())
                R = H - L
                windows.append((k, ia, ib, H, L))
                if R <= 0 or len(ib) == 0:
                    continue
                hist = past[k][-20:]
                past[k].append(R)
                if min_pct > 0 and (len(hist) < 3 or R < min_pct * float(np.median(hist))):
                    continue   # range too small vs this session's normal range (or not enough history yet)
                mid = L + 0.5 * R
                levels = (H + 0.5 * R, H, mid, L, L - 0.5 * R)
                for name, v in zip(LEVEL_NAMES, levels):
                    lv[name][ib] = v
                if traded and one_per_day:
                    continue
                for j in ib:
                    bt, st = hi[j] >= H, lo[j] <= L
                    if not (bt or st):
                        continue
                    side = 1 if (bt and not st) else -1 if (st and not bt) else (1 if op[j] <= mid else -1)
                    out["signal"][j], out["session"][j] = side, k + 1
                    if side == 1:
                        out["sl"][j], out["tp"][j], out["level"][j] = L + slv * R, H + ext * R, H
                        out["max_entry"][j] = H + slip * R if slip > 0 else np.nan
                    else:
                        out["sl"][j], out["tp"][j], out["level"][j] = H - slv * R, L - ext * R, L
                        out["max_entry"][j] = L - slip * R if slip > 0 else np.nan
                    traded = True
                    break
        return {"orders": pd.DataFrame(out, index=df.index), "levels": lv, "windows": windows,
                "mins": mins, "days": days}

    def generate_orders(self, df: pd.DataFrame) -> pd.DataFrame:
        return self._compute(df)["orders"]

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self.generate_orders(df)["signal"]

    def indicators(self, df):
        lv = self._compute(df)["levels"]
        return {"overlays": {k: pd.Series(v, index=df.index) for k, v in lv.items()}, "panels": {}}

    # ------------------------------------------------------------------ explanation
    def _fmt(self, m: int) -> str:
        return f"{m // 60:02d}:{m % 60:02d}"

    def explain_state(self, df, pip):
        c = self._compute(df)
        tzname = str(self.params["timezone"])
        now = (df.index[-1] + pd.Timedelta(minutes=1)).tz_convert(self.tz)  # close time of last candle
        m, today = now.hour * 60 + now.minute, now.year * 10000 + now.month * 100 + now.day
        lines = [f"Now {now:%a %H:%M} {tzname}. Sessions: " +
                 ", ".join(f"S{k + 1} range {self._fmt(S)}–{self._fmt(S + self.a)}, entry until {self._fmt(S + self.a + self.b)}"
                           for k, S in enumerate(self.starts)) + "."]
        orders = c["orders"]
        for k, S in enumerate(self.starts):
            if S <= m < S + self.a:
                sel = (c["days"] == today) & (c["mins"] >= S)
                if sel.any():
                    H, L = df["high"].to_numpy()[sel].max(), df["low"].to_numpy()[sel].min()
                    lines.append(f"Session {k + 1}: range candle A is forming ({self._fmt(S)}–{self._fmt(S + self.a)}). So far: "
                                 f"high {H:.5g}, low {L:.5g} ({(H - L) / pip:.0f} pips). Levels are fixed at {self._fmt(S + self.a)}.")
                return lines
            if S + self.a <= m < S + self.a + self.b:
                win = [w for w in c["windows"] if w[0] == k and len(w[1]) and c["days"][w[1][0]] == today]
                if not win:
                    lines.append(f"Session {k + 1}: entry window is open, but range A is incomplete in the data (market closed?), so no trade.")
                    return lines
                _, ia, ib, H, L = win[-1]
                R = H - L
                hit = orders.iloc[ib][orders["signal"].iloc[ib] != 0] if len(ib) else orders.iloc[0:0]
                if len(hit):
                    t, row = hit.index[0], hit.iloc[0]
                    side = "BUY" if row.signal > 0 else "SELL"
                    lines.append(f"Session {k + 1}: {side} already triggered at {t.tz_convert(self.tz):%H:%M} "
                                 f"(entry level {row.level:.5g}, SL {row.sl:.5g}, TP {row.tp:.5g}). No more trades this session.")
                else:
                    ext, slv = float(self.params["tp_extension"]), float(self.params["sl_level"])
                    lines.append(f"Session {k + 1}: waiting until {self._fmt(S + self.a + self.b)}. "
                                 f"BUY if price reaches {H:.5g} (SL {L + slv * R:.5g}, TP {H + ext * R:.5g}); "
                                 f"SELL if it reaches {L:.5g} (SL {H - slv * R:.5g}, TP {L - ext * R:.5g}). "
                                 f"Range {R / pip:.0f} pips → risk {(1 - slv) * R / pip:.0f} pips, target {ext * R / pip:.0f} pips.")
                return lines
        nxt = next((S for S in self.starts if S > m), None)
        lines.append(f"Between sessions. Next range candle starts at {self._fmt(nxt)} {tzname}." if nxt is not None
                     else f"All sessions done for today. Next: {self._fmt(self.starts[0])} {tzname} tomorrow.")
        return lines
