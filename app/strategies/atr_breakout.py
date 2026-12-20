import numpy as np
import pandas as pd

from app.indicators import atr, ema, true_range
from app.strategies.base import Strategy, register


@register
class AtrBreakout(Strategy):
    """ATR Volatility Breakout Bot (volatility expansion): trades a move that is large compared with the recent
    average range. Two classic forms: the Keltner / Chester Keltner–Linda Raschke ATR channel breakout (close beyond
    EMA ± k × ATR), and the Larry Williams-style expansion candle (a candle whose range is k × ATR, closing at its
    extreme beyond the previous candle). Trend filter optional; exit back at the channel's middle."""
    name = "atr_breakout"
    description = ("ATR Volatility Breakout Bot: BUY when the close breaks above EMA(20) + 2.5 × ATR(14) (the ATR "
                   "channel), SELL below EMA(20) − 2.5 × ATR; exit when price closes back through the EMA. Market order.")
    default_params = {"mode": "channel", "ema_len": 20, "atr_len": 14, "k": 2.5, "close_pct": 25, "trend_ema": 0,
                      "exit_mid": True}
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 14,
                    "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": 1}
    rules = [
        "`mode` = channel (default): the ATR channel is EMA(`ema_len`, 20) ± `k` (2.5) × ATR(`atr_len`, 14). BUY at the "
        "close of the first candle that closes above the upper band, SELL at the first close below the lower band.",
        "`mode` = expansion: BUY at the close of a candle whose range (true range) is at least `k` × ATR, that closes "
        "in the top `close_pct` (25) % of its range and above the previous candle's high; SELL the mirror.",
        "Optional trend filter `trend_ema` (0 = off): BUY only above that EMA, SELL only below it.",
        "Exit rule (`exit_mid` = true): a BUY closes when a candle closes back below the EMA (the channel middle), a "
        "SELL when one closes above it.",
        "Entry is a market order. Stops are the bot's own: by default SL 2 × ATR, break-even at +1R and no take profit.",
    ]
    notes = [
        "A close far outside the normal range means volatility is expanding; such moves tend to continue for a while "
        "(momentum), unlike Bollinger bands, which widen with the move itself and lag.",
        "Expect 35–45 % winners with bigger average wins; the exit at the EMA keeps losers small once the move fades.",
        "In our backtests it worked on H4 and D1 on gold, EURUSD and BTCUSD (profit factor 1.4–1.9 on H4) and lost "
        "below M30, where the spread eats the breakouts.",
        "See the Timeframe tips for the settings and timeframes that tested best.",
    ]
    param_info = {
        "mode": "channel = close beyond EMA ± k × ATR; expansion = a single candle of k × ATR closing at its extreme.",
        "ema_len": "EMA length of the channel middle (also the exit line).",
        "atr_len": "ATR length.",
        "k": "Breakout distance (channel) or minimum candle size (expansion), in ATR.",
        "close_pct": "Expansion mode: the close must be in the top (BUY) / bottom (SELL) this % of the candle.",
        "trend_ema": "Trend filter EMA: BUY only above, SELL only below. 0 = off.",
        "exit_mid": "Exit when the close crosses back through the channel middle (true / false).",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        p["exit_mid"] = str(p["exit_mid"]).lower() in ("1", "true", "yes", "on")
        if p["mode"] not in ("channel", "expansion"):
            raise ValueError("atr_breakout: 'mode' must be channel or expansion")
        if float(p["k"]) <= 0 or int(p["atr_len"]) < 2 or int(p["ema_len"]) < 2 or not 0 < float(p["close_pct"]) <= 50:
            raise ValueError("atr_breakout: need k > 0, atr_len ≥ 2, ema_len ≥ 2 and 0 < close_pct ≤ 50")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["ema_len"]), int(p["atr_len"]) * 3, int(p["trend_ema"])) + 10

    def _bands(self, df):
        p = self.params
        m = ema(df["close"], int(p["ema_len"]))
        a = atr(df, int(p["atr_len"]))
        return m, m + float(p["k"]) * a, m - float(p["k"]) * a, a

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        c, h, l = df["close"], df["high"], df["low"]
        m, up, dn, a = self._bands(df)
        if p["mode"] == "channel":
            buy = (c > up) & (c.shift(1) <= up.shift(1))
            sell = (c < dn) & (c.shift(1) >= dn.shift(1))
        else:
            tr = true_range(df)
            rng = (h - l).replace(0, np.nan)
            q = float(p["close_pct"]) / 100
            big = tr >= float(p["k"]) * a.shift(1)          # compared with the ATR before this candle
            buy = big & ((h - c) <= q * rng) & (c > h.shift(1))
            sell = big & ((c - l) <= q * rng) & (c < l.shift(1))
        if int(p["trend_ema"]):
            t = ema(c, int(p["trend_ema"]))
            buy &= c > t
            sell &= c < t
        buy, sell = buy.fillna(False) & a.notna(), sell.fillna(False) & a.notna()
        return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=df.index, dtype=int)

    def generate_exits(self, df: pd.DataFrame) -> pd.Series:
        if not self.params["exit_mid"]:
            return pd.Series(0, index=df.index, dtype=int)
        c = df["close"]
        m, *_ = self._bands(df)
        lx = (c < m) & (c.shift(1) >= m.shift(1))
        sx = (c > m) & (c.shift(1) <= m.shift(1))
        return pd.Series(np.where(lx, 1, np.where(sx, -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        p = self.params
        m, up, dn, a = self._bands(df)
        ov = {f"EMA {p['ema_len']}": m, f"+{p['k']} ATR": up, f"−{p['k']} ATR": dn}
        if int(p["trend_ema"]):
            ov[f"EMA {p['trend_ema']}"] = ema(df["close"], int(p["trend_ema"]))
        return {"overlays": ov, "panels": {f"ATR {p['atr_len']}": {"values": a, "levels": []}}}

    def explain_state(self, df, pip):
        p = self.params
        m, up, dn, a = self._bands(df)
        c = df["close"].iloc[-1]
        lines = [f"ATR({p['atr_len']}) = {a.iloc[-1] / pip:.1f} pips. Channel: middle {m.iloc[-1]:.5f}, upper "
                 f"{up.iloc[-1]:.5f}, lower {dn.iloc[-1]:.5f}; close {c:.5f}."]
        if p["mode"] == "channel":
            lines.append(f"Next signal: BUY on a close above {up.iloc[-1]:.5f}, SELL on a close below {dn.iloc[-1]:.5f}.")
        else:
            lines.append(f"Next signal: a candle at least {float(p['k']) * a.iloc[-1] / pip:.1f} pips tall closing at "
                         f"its high above the previous high (BUY) or at its low below the previous low (SELL).")
        if p["exit_mid"]:
            lines.append(f"Open trades exit on a close back through the EMA ({m.iloc[-1]:.5f}).")
        return lines
