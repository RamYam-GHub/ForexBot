import numpy as np
import pandas as pd

from app.indicators import atr
from app.strategies.base import Strategy, register


def donchian(df: pd.DataFrame, n: int):
    """Highest high and lowest low of the previous n candles (the current candle not included)."""
    return df["high"].rolling(n).max().shift(1), df["low"].rolling(n).min().shift(1)


@register
class TurtleDonchian(Strategy):
    """Donchian Channel / Turtle Bot (trend following), after the Turtle Traders' rules (Dennis & Eckhardt, 1983):
    enter on a breakout of the N-candle high / low, exit on a breakout of the shorter exit channel the other way,
    initial stop 2 N (N = ATR 20). System 1 = 20 / 10 with the "skip after a winning breakout" filter and a 55-candle
    failsafe; System 2 = 55 / 20 without the filter."""
    name = "turtle"
    description = ("Donchian Channel / Turtle Bot: BUY a close above the 20-candle high, SELL a close below the "
                   "20-candle low; exit when price closes beyond the 10-candle channel the other way. Market order.")
    default_params = {"entry_len": 20, "exit_len": 10, "skip_after_win": True, "failsafe_len": 55, "n_len": 20,
                      "stop_n": 2.0}
    # the Turtles' 2N stop (N = ATR 20) and no take profit: the exit channel ends the trade
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 20,
                    "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}
    rules = [
        "Calculates the Donchian channels: the highest high and lowest low of the previous `entry_len` candles (20) "
        "for entries and of the previous `exit_len` candles (10) for exits, plus N = ATR(`n_len`, 20).",
        "BUY at the close of the first candle that closes above the entry channel's high; SELL at the first close "
        "below its low.",
        "Filter (System 1, `skip_after_win` = true): a breakout is skipped if the previous breakout would have been a "
        "winning trade (entry at its close, `stop_n` × N stop, exit on the exit channel). A skipped move is still "
        "caught by the failsafe: a close beyond the `failsafe_len`-candle (55) channel is always taken.",
        "Exit: a BUY closes when a candle closes below the exit channel's low; a SELL when a candle closes above its "
        "high. This is the strategy's own exit rule, checked at every candle close.",
        "Entry is a market order. Stops are the bot's own: by default the Turtles' 2 N stop (SL 2 × ATR(20)) and no "
        "take profit, so winners run until the exit channel or an opposite breakout ends them.",
    ]
    notes = [
        "Classic trend following: it loses small and often in ranges and makes its money in a few long trends. "
        "Expect a win rate of 30–40 % and long losing streaks.",
        "System 2 (entry_len 55, exit_len 20, skip_after_win false) trades less and holds trends longer.",
        "The original Turtles added a unit every ½ N in profit (up to 4). This bot keeps one position "
        "(max_positions 1); raise it only if you understand the extra risk.",
        "Avoid a take profit: capping the winners removes the edge. See the Timeframe tips for what tested best.",
    ]
    param_info = {
        "entry_len": "Candles in the entry channel (20 = System 1, 55 = System 2).",
        "exit_len": "Candles in the exit channel (10 = System 1, 20 = System 2). Must be smaller than entry_len.",
        "skip_after_win": "System 1 filter: skip a breakout if the previous one would have won (true / false).",
        "failsafe_len": "With the filter on: a close beyond this channel is always taken. 0 = no failsafe.",
        "n_len": "Candles in N (ATR) used by the filter's 2 N stop.",
        "stop_n": "Stop of the filter's hypothetical trades, in N. Set the bot's SL × ATR to the same value.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if int(p["entry_len"]) < 2 or not 1 <= int(p["exit_len"]) < int(p["entry_len"]):
            raise ValueError("turtle: 'entry_len' must be at least 2 and 'exit_len' between 1 and entry_len − 1")
        p["skip_after_win"] = str(p["skip_after_win"]).lower() in ("1", "true", "yes", "on")
        if p["skip_after_win"] and int(p["failsafe_len"]) and int(p["failsafe_len"]) <= int(p["entry_len"]):
            raise ValueError("turtle: 'failsafe_len' must be larger than 'entry_len' (or 0)")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["entry_len"]), int(p["failsafe_len"]) if p["skip_after_win"] else 0, int(p["n_len"])) + 5

    def _breaks(self, df, n):
        hi, lo = donchian(df, n)
        c = df["close"]
        return (c > hi) & ~(c.shift(1) > hi.shift(1)), (c < lo) & ~(c.shift(1) < lo.shift(1))

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        up, dn = self._breaks(df, int(p["entry_len"]))
        raw = np.where(up, 1, np.where(dn, -1, 0))
        if not p["skip_after_win"]:
            return pd.Series(raw, index=df.index, dtype=int)
        fs = int(p["failsafe_len"])
        fup, fdn = self._breaks(df, fs) if fs else (pd.Series(False, index=df.index),) * 2
        xhi, xlo = (a.to_numpy() for a in donchian(df, int(p["exit_len"])))
        n = atr(df, int(p["n_len"])).to_numpy()
        c, h, l = (df[k].to_numpy() for k in ("close", "high", "low"))
        fup, fdn = fup.to_numpy(), fdn.to_numpy()
        out = np.zeros(len(df), dtype=int)
        last_win = False          # outcome of the last breakout's hypothetical trade
        hyp = None                # [side, entry, stop, taken] of the breakout being followed
        for i in range(len(df)):
            if hyp is not None:   # follow the last breakout to its exit (stop or exit channel)
                side, e, stop, _ = hyp
                hit = l[i] <= stop if side == 1 else h[i] >= stop
                chan = c[i] < xlo[i] if side == 1 else c[i] > xhi[i]
                if hit or chan:
                    px = stop if hit else c[i]
                    last_win, hyp = (px - e) * side > 0, None
            s = raw[i] or (1 if fup[i] else -1 if fdn[i] else 0)
            if not s:
                continue
            if hyp is not None and hyp[0] == s:
                if hyp[3]:
                    out[i] = s    # same move, already traded: harmless (max positions), re-enters after a stop
                elif (s == 1 and fup[i]) or (s == -1 and fdn[i]):
                    out[i], hyp[3] = s, True   # the skipped move reaches the failsafe channel: take it
                continue
            if hyp is not None:   # an opposite breakout ends the followed one at this close
                last_win = (c[i] - hyp[1]) * hyp[0] > 0
            take = not last_win or (s == 1 and fup[i]) or (s == -1 and fdn[i])
            if n[i] == n[i]:
                hyp = [s, c[i], c[i] - s * float(p["stop_n"]) * n[i], take]
            if take:
                out[i] = s
        return pd.Series(out, index=df.index, dtype=int)

    def generate_exits(self, df: pd.DataFrame) -> pd.Series:
        hi, lo = donchian(df, int(self.params["exit_len"]))
        c = df["close"]
        long_x, short_x = (c < lo).to_numpy(), (c > hi).to_numpy()
        return pd.Series(np.where(long_x & short_x, 2, np.where(long_x, 1, np.where(short_x, -1, 0))),
                         index=df.index, dtype=int)

    def indicators(self, df):
        p = self.params
        ehi, elo = donchian(df, int(p["entry_len"]))
        xhi, xlo = donchian(df, int(p["exit_len"]))
        return {"overlays": {f"Entry high {p['entry_len']}": ehi, f"Entry low {p['entry_len']}": elo,
                             f"Exit high {p['exit_len']}": xhi, f"Exit low {p['exit_len']}": xlo},
                "panels": {f"N = ATR {p['n_len']}": {"values": atr(df, int(p["n_len"]))}}}

    def explain_state(self, df, pip):
        p = self.params
        ehi, elo = donchian(df, int(p["entry_len"]))
        xhi, xlo = donchian(df, int(p["exit_len"]))
        c, n = df["close"].iloc[-1], atr(df, int(p["n_len"])).iloc[-1]
        lines = [f"Entry channel ({p['entry_len']} candles): high {ehi.iloc[-1]:.5f}, low {elo.iloc[-1]:.5f}. "
                 f"Close {c:.5f}.",
                 f"Exit channel ({p['exit_len']} candles): a BUY exits on a close below {xlo.iloc[-1]:.5f}, "
                 f"a SELL on a close above {xhi.iloc[-1]:.5f}.",
                 f"N = ATR({p['n_len']}) = {n / pip:.1f} pips; a {p['stop_n']} N stop = {p['stop_n'] * n / pip:.1f} pips."]
        if p["skip_after_win"]:
            sig = self.generate_signals(df)
            up, dn = self._breaks(df, int(p["entry_len"]))
            raw = (up | dn).to_numpy()
            skipped = int((raw & (sig.to_numpy() == 0)).sum())
            lines.append(f"System 1 filter on: breakouts after a winning one are skipped ({skipped} skipped in the "
                         f"loaded history); a {p['failsafe_len']}-candle breakout is always taken.")
        lines.append(f"Next signal: BUY on a close above {ehi.iloc[-1]:.5f}, SELL on a close below {elo.iloc[-1]:.5f}.")
        return lines
