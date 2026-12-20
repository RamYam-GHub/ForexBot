import numpy as np
import pandas as pd

from app.indicators import atr
from app.strategies.base import Strategy, register
from app.strategies.supertrend_adx import dmi


@register
class Grid(Strategy):
    """Grid Trading Bot (range trading): splits the recent range into evenly spaced grid lines, buys each time price
    falls through a line in the lower half and sells each time it rises through a line in the upper half, each trade
    taking profit one grid step back toward the middle. Several trades can be open at once (one per line crossed).
    Only trades while ADX says the market is ranging; every trade has a hard stop beyond the range."""
    name = "grid"
    description = ("Grid Trading Bot: divides the last 100 candles' range into 10 grid lines; BUYs each line crossed "
                   "downward in the lower half and SELLs each line crossed upward in the upper half, TP one line back "
                   "toward the middle, SL beyond the range. Only while ADX < 25. Market orders, several at once.")
    sets_own_stops = True
    multi_position = True
    default_params = {"lookback": 100, "grid_lines": 10, "adx_len": 14, "adx_max": 25, "min_step_atr": 0.5,
                      "sl_steps": 1.0, "tp_steps": 1.0}
    bot_defaults = {"max_positions": 3, "close_on_opposite": False, "trail_pips": None, "breakeven_r": None,
                    "risk_percent": None}
    guide_hide = ["trail"]
    rules = [
        "The range is the highest high and lowest low of the last `lookback` (100) closed candles. It is divided into "
        "`grid_lines` (10) equal steps; the grid lines are the step boundaries, the middle line splits buy lines "
        "(below) from sell lines (above).",
        "Regime filter: trades are opened only while ADX(`adx_len`, 14) is below `adx_max` (25), i.e. the market is "
        "ranging, not trending (0 = off). A step smaller than `min_step_atr` (0.5) × ATR(14) is too tight to beat the "
        "spread, so no grid is traded then.",
        "BUY at the close of a candle that closes below a buy line it was above at the previous close (price fell "
        "through the line) while still inside the range. SELL when a candle closes above a sell line it was below. "
        "One trade per candle; several can be open at once, up to the bot's Max positions (default 3).",
        "Each trade's take profit is `tp_steps` (1) grid step back toward the middle from the line crossed, and its "
        "stop loss is `sl_steps` (1) step beyond the range low (BUY) or high (SELL).",
        "Close on opposite is off: buys and sells from both halves of the grid can be open at the same time.",
    ]
    notes = [
        "Grids earn many small profits while price swings inside a range, and lose when a trend breaks out of it: "
        "several open trades then hit their stops together. The ADX filter and the stop beyond the range limit that.",
        "Risk adds up: with 5 trades open, a breakout loses 5 stops at once. Size the lots and Max positions so that "
        "this is affordable.",
        "SL and TP come from the grid, so the bot's SL / TP / trailing fields are not used.",
        "In our backtests grids lost money on M5–H1 for gold, EURUSD and BTCUSD (profit factor 0.75–1.04), despite "
        "winning about 70 % of trades: the few range breakouts cost more than all the small wins. Only gold H4 without "
        "the ADX filter was profitable (PF 1.20). Backtest your symbol and timeframe before running it.",
        "See the Timeframe tips for the settings and timeframes that tested best.",
    ]
    param_info = {
        "lookback": "Candles used to measure the range.",
        "grid_lines": "Number of grid steps the range is divided into (even numbers keep a middle line).",
        "adx_len": "ADX length of the regime filter.",
        "adx_max": "Only trade while ADX is below this (ranging market). 0 = off.",
        "min_step_atr": "Skip when one grid step is smaller than this × ATR(14).",
        "sl_steps": "Stop loss distance beyond the range edge, in grid steps.",
        "tp_steps": "Take profit distance from the crossed line, in grid steps.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if int(p["lookback"]) < 10 or int(p["grid_lines"]) < 2:
            raise ValueError("grid: lookback ≥ 10 and grid_lines ≥ 2 are required")
        if float(p["tp_steps"]) <= 0 or float(p["sl_steps"]) < 0:
            raise ValueError("grid: tp_steps > 0 and sl_steps ≥ 0 are required")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["lookback"]), int(p["adx_len"]) * 3) + 20

    def _grid(self, df):
        p = self.params
        n = int(p["grid_lines"])
        hi = df["high"].rolling(int(p["lookback"])).max().shift(1)      # the range known before this candle
        lo = df["low"].rolling(int(p["lookback"])).min().shift(1)
        step = (hi - lo) / n
        mid = lo + step * (n // 2)
        return hi, lo, step, mid

    def generate_orders(self, df: pd.DataFrame) -> pd.DataFrame:
        p = self.params
        hi, lo, step, mid = self._grid(df)
        c = df["close"]
        ok = step > 0
        if float(p["min_step_atr"]):
            ok &= step >= float(p["min_step_atr"]) * atr(df, 14)
        if float(p["adx_max"]):
            _, _, adx = dmi(df, int(p["adx_len"]))
            ok &= adx < float(p["adx_max"])
        # grid index of this close and of the previous close, on the same grid (this candle's)
        k_now = np.floor((c - lo) / step)
        k_prev = np.floor((c.shift(1) - lo) / step)
        inside = (c > lo) & (c < hi)
        n2 = int(p["grid_lines"]) // 2
        # fell through line k_prev (a line strictly below the middle line or the middle line itself is a buy line)
        buy = ok & inside & (k_now < k_prev) & (k_prev <= n2)
        sell = ok & inside & (k_now > k_prev) & (k_now >= n2)
        line_b = lo + step * k_prev                     # the highest line crossed going down
        line_s = lo + step * k_now                      # the highest line crossed going up
        tp_s, sl_s = float(p["tp_steps"]), float(p["sl_steps"])
        sig = np.where(buy, 1, np.where(sell, -1, 0))
        sl = np.where(buy, lo - sl_s * step, np.where(sell, hi + sl_s * step, np.nan))
        tp = np.where(buy, line_b + tp_s * step, np.where(sell, line_s - tp_s * step, np.nan))
        return pd.DataFrame({"signal": sig.astype(int), "sl": sl, "tp": tp}, index=df.index)

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self.generate_orders(df)["signal"]

    def indicators(self, df):
        p = self.params
        hi, lo, step, mid = self._grid(df)
        ov = {"Range high": hi, "Range low": lo, "Grid middle": mid}
        _, _, adx = dmi(df, int(p["adx_len"]))
        pan = {f"ADX {p['adx_len']}": {"values": adx, "levels": [float(p["adx_max"])] if float(p["adx_max"]) else [],
                                       "range": [0, 60]}}
        return {"overlays": ov, "panels": pan}

    def explain_state(self, df, pip):
        p = self.params
        hi, lo, step, mid = self._grid(df)
        c = df["close"].iloc[-1]
        h, l, s = hi.iloc[-1], lo.iloc[-1], step.iloc[-1]
        _, _, adx = dmi(df, int(p["adx_len"]))
        a = adx.iloc[-1]
        k = int(np.floor((c - l) / s)) if s > 0 else 0
        lines = [f"Range of the last {p['lookback']} candles: {l:.5f} – {h:.5f}; {p['grid_lines']} steps of "
                 f"{s / pip:.1f} pips, middle {mid.iloc[-1]:.5f}. Price is in step {k + 1} of {p['grid_lines']}.",
                 f"ADX {a:.1f}: " + (("ranging, the grid is active." if a < float(p["adx_max"]) else
                                      f"trending (≥ {p['adx_max']}), no new grid trades.") if float(p["adx_max"]) else
                                     "filter off.")]
        n = int(p["grid_lines"])
        if not l < c < h:
            lines.append("Price is outside the range: no grid trades until it is back inside.")
        elif c < mid.iloc[-1]:
            lines.append(f"Next BUY when a candle closes below {l + s * k:.5f} (TP one step higher, SL {l - float(p['sl_steps']) * s:.5f}).")
        elif k + 1 < n:
            lines.append(f"Next SELL when a candle closes above {l + s * (k + 1):.5f} (TP one step lower, SL {h + float(p['sl_steps']) * s:.5f}).")
        else:
            lines.append("Price is in the top step: the next sell line is the range high, where the grid stops.")
        return lines
