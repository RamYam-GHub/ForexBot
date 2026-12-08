"""Test-only strategies. They exercise generic engine / backtest features that the shipped strategy (sma_cross) does
not use: exiting at every candle close with dollar stops (t_candle), and strategy-supplied SL / TP price levels on an
M1-only strategy (t_levels). Registered only while the tests run; the app never sees them."""
from typing import ClassVar

import numpy as np
import pandas as pd

from app.strategies.base import Strategy, register


@register
class TCandle(Strategy):
    """Trade in the direction of the candle that just closed; close at the next candle close (switchable)."""
    name = "t_candle"
    description = "test: candle direction, exit at candle close"
    default_params = {"exit_at_candle_close": True}
    timeframes = ["M1", "M5", "M15"]
    exit_at_bar_close = True
    bot_defaults: ClassVar[dict] = {"timeframe": "M1", "lots": 0.1, "max_positions": 1, "close_on_opposite": True,
                                    "risk_percent": None, "max_hold_bars": None, "breakeven_r": None,
                                    "stop_mode": "money", "sl_money": 5, "tp_money": None,
                                    "trail_start_money": 7, "trail_lock_money": 5, "trail_step_money": 2}

    def __init__(self, **params):
        super().__init__(**params)
        v = self.params["exit_at_candle_close"]
        if isinstance(v, str):
            v = v.strip().lower() in ("true", "1", "yes", "on")
        self.params["exit_at_candle_close"] = self.exit_at_bar_close = bool(v)

    @property
    def min_bars(self) -> int:
        return 3

    def generate_signals(self, df):
        body = df["close"] - df["open"]
        return pd.Series(np.where(body > 0, 1, np.where(body < 0, -1, 0)), index=df.index, dtype=int)


@register
class TLevels(Strategy):
    """M1 only: BUY every `every`-th candle with SL / TP as prices `sl_off` below / `tp_off` above its close."""
    name = "t_levels"
    description = "test: strategy-set SL / TP levels"
    default_params = {"every": 50, "sl_off": 0.002, "tp_off": 0.004}
    timeframes = ["M1"]
    sets_own_stops = True

    @property
    def min_bars(self) -> int:
        return 10

    def generate_orders(self, df):
        n, p = len(df), self.params
        sig = np.zeros(n, dtype=int)
        sig[np.arange(n) % int(p["every"]) == int(p["every"]) - 1] = 1
        c = df["close"].to_numpy()
        on = sig != 0
        return pd.DataFrame({"signal": sig, "sl": np.where(on, c - p["sl_off"], np.nan),
                             "tp": np.where(on, c + p["tp_off"], np.nan),
                             "max_entry": np.where(on, c + 0.25 * p["sl_off"], np.nan)}, index=df.index)

    def generate_signals(self, df):
        return self.generate_orders(df)["signal"]

    def indicators(self, df):
        return {"overlays": {"Level": df["close"].rolling(5).mean()}, "panels": {}}
