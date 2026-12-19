import numpy as np
import pandas as pd

from app.strategies.base import Strategy, register


def wilder_rsi(s: pd.Series, n: int) -> pd.Series:
    """RSI with Wilder smoothing; 100 when there were no down moves, 0 when there were no up moves."""
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    r = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    return r.mask((dn == 0) & (up > 0), 100.0).mask((up == 0) & (dn > 0), 0.0)


@register
class RsiReversion(Strategy):
    """RSI Mean Reversion Bot: buy oversold pullbacks inside an up-trend (close above the 200 SMA) and sell
    overbought rallies inside a down-trend, exit when RSI is back to neutral, wide stop plus a time stop. Defaults to
    RSI(14) 30 / 70 with an exit at RSI 50, which beat Larry Connors' RSI(2) (10 / 90, exit above the 5 SMA) on
    forex, gold and BTC in our backtests; the RSI(2) version is one parameter change away."""
    name = "rsi_reversion"
    description = ("RSI Mean Reversion Bot: in an up-trend BUY when RSI(14) drops below 30, exit when RSI is back "
                   "above 50; SELL the mirror in a down-trend. Market order.")
    default_params = {"rsi_len": 14, "oversold": 30, "overbought": 70, "trend_len": 200, "exit_ma": 0, "exit_rsi": 50}
    # wide catastrophe stop and no take profit: the exit rule takes the bounce; a time stop ends stuck trades
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 14,
                    "sl_atr": 5, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None,
                    "max_hold_bars": 20}
    rules = [
        "Calculates RSI(`rsi_len`, 14) of the close with Wilder smoothing and the trend SMA (`trend_len`, 200).",
        "BUY at the close of a candle where RSI drops below `oversold` (30) (it was at or above it at the previous "
        "close) while the close is above the trend SMA: a pullback inside an up-trend.",
        "SELL on the mirror: RSI rises above `overbought` (70) while the close is below the trend SMA.",
        "Exit: a BUY closes when a candle closes above the exit SMA (the bounce has come); a SELL when a candle "
        "closes below it (`exit_ma`, off by default). With `exit_rsi` > 0 (50) a BUY exits when RSI rises above "
        "`exit_rsi` and a SELL when it falls below 100 − `exit_rsi`. This is the strategy's own exit rule, checked "
        "at every candle close.",
        "Entry is a market order. Stops are the bot's own: by default a wide 5 × ATR safety stop, no take profit "
        "and a 20-candle time stop.",
    ]
    notes = [
        "Mean reversion: it wins often (typically 60–75 %) with small gains, and the rare large loss comes when a "
        "pullback turns into a crash. That is why the trend filter matters: only buy dips in an up-trend.",
        "Tight stops hurt this strategy (Connors found stops lowered results): the pullback often deepens before it "
        "bounces. Keep the stop wide and let the exit SMA and the time stop end trades.",
        "Connors' RSI(2) version (rsi_len 2, oversold 10, overbought 90, exit_ma 5, exit_rsi 0) is built for stock "
        "indices. In our tests it traded 10–20 times more often and only broke even on forex and gold after the "
        "spread; on BTCUSD M15 and H4 the stricter 5 / 95 levels did work.",
        "See the Timeframe tips for the timeframes and settings that tested best.",
    ]
    param_info = {
        "rsi_len": "Candles in the RSI. 2 = Connors' short-term RSI; 14 = the classic RSI.",
        "oversold": "BUY when RSI drops below this (in an up-trend).",
        "overbought": "SELL when RSI rises above this (in a down-trend).",
        "trend_len": "Trend filter SMA: BUY only above it, SELL only below it. 0 = off (buys and sells everywhere).",
        "exit_ma": "Exit SMA: a BUY exits on a close above it, a SELL on a close below it. 0 = off.",
        "exit_rsi": "Also exit a BUY when RSI rises above this (a SELL below 100 − this). 0 = off.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if int(p["rsi_len"]) < 2:
            raise ValueError("rsi_reversion: 'rsi_len' must be at least 2")
        if not 0 < float(p["oversold"]) < float(p["overbought"]) < 100:
            raise ValueError("rsi_reversion: need 0 < oversold < overbought < 100")
        if not int(p["exit_ma"]) and not float(p["exit_rsi"]):
            raise ValueError("rsi_reversion: set exit_ma or exit_rsi, or trades only end at the SL / time stop")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["trend_len"]), int(p["exit_ma"]), int(p["rsi_len"]) * 10, 20) + 5

    def _rsi(self, df):
        return wilder_rsi(df["close"], int(self.params["rsi_len"]))

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        r, c = self._rsi(df), df["close"]
        lo, hi = float(p["oversold"]), float(p["overbought"])
        buy = (r < lo) & (r.shift(1) >= lo)
        sell = (r > hi) & (r.shift(1) <= hi)
        if int(p["trend_len"]):
            t = c.rolling(int(p["trend_len"])).mean()
            buy &= c > t
            sell &= c < t
        return pd.Series(np.where(buy.fillna(False), 1, np.where(sell.fillna(False), -1, 0)), index=df.index, dtype=int)

    def generate_exits(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        c = df["close"]
        lx = pd.Series(False, index=df.index)
        sx = pd.Series(False, index=df.index)
        if int(p["exit_ma"]):
            m = c.rolling(int(p["exit_ma"])).mean()
            lx |= c > m
            sx |= c < m
        if float(p["exit_rsi"]):
            r = self._rsi(df)
            lx |= r > float(p["exit_rsi"])
            sx |= r < 100 - float(p["exit_rsi"])
        lx, sx = lx.fillna(False).to_numpy(), sx.fillna(False).to_numpy()
        return pd.Series(np.where(lx & sx, 2, np.where(lx, 1, np.where(sx, -1, 0))), index=df.index, dtype=int)

    def indicators(self, df):
        p = self.params
        c = df["close"]
        ov = {}
        if int(p["trend_len"]):
            ov[f"SMA {p['trend_len']}"] = c.rolling(int(p["trend_len"])).mean()
        if int(p["exit_ma"]):
            ov[f"Exit SMA {p['exit_ma']}"] = c.rolling(int(p["exit_ma"])).mean()
        levels = [float(p["oversold"]), float(p["overbought"])]
        return {"overlays": ov, "panels": {f"RSI {p['rsi_len']}": {"values": self._rsi(df), "levels": levels, "range": [0, 100]}}}

    def explain_state(self, df, pip):
        p = self.params
        c = df["close"]
        r = self._rsi(df).iloc[-1]
        lines = [f"RSI({p['rsi_len']}) = {r:.1f} (BUY below {p['oversold']}, SELL above {p['overbought']})."]
        side = None
        if int(p["trend_len"]):
            t = c.rolling(int(p["trend_len"])).mean().iloc[-1]
            side = "BUY" if c.iloc[-1] > t else "SELL"
            lines.append(f"Close {c.iloc[-1]:.5f} is {'ABOVE' if side == 'BUY' else 'BELOW'} SMA {p['trend_len']} "
                         f"({t:.5f}): only {'BUY dips' if side == 'BUY' else 'SELL rallies'} count.")
        if int(p["exit_ma"]):
            m = c.rolling(int(p["exit_ma"])).mean().iloc[-1]
            lines.append(f"Exit SMA {p['exit_ma']} = {m:.5f}: an open BUY exits on a close above it, a SELL on a close below it.")
        nxt = {"BUY": f"BUY when RSI({p['rsi_len']}) drops below {p['oversold']}",
               "SELL": f"SELL when RSI({p['rsi_len']}) rises above {p['overbought']}"}
        lines.append("Next signal: " + (nxt[side] if side else f"{nxt['BUY']} or {nxt['SELL']}") + ".")
        return lines
