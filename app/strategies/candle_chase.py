import numpy as np
import pandas as pd

from app.strategies.base import Strategy, register


@register
class CandleChase(Strategy):
    """One trade per candle in the direction of the candle that just closed."""
    name = "candle_chase"
    description = ("1-minute candle chase: as each candle closes, open a trade in its direction (bullish = BUY, "
                   "bearish = SELL) and close it at the next candle close. Stop loss and trailing are set in dollars.")
    default_params = {"sl_usd": 5.0, "trail_start_usd": 7.0, "trail_lock_usd": 5.0, "trail_step_usd": 2.0}
    timeframes = ["M1"]
    exit_at_bar_close = True
    bot_defaults = {"timeframe": "M1", "lots": 0.1, "max_positions": 1, "close_on_opposite": True,
                    "risk_percent": None, "max_hold_bars": None, "breakeven_r": None}
    rules = [
        "As soon as a candle closes (and the next one starts), look at that candle: close above open = bullish → BUY; "
        "close below open = bearish → SELL. A candle with no body (doji) gives no trade.",
        "Lot size is the bot's Lots (default 0.1).",
        "Stop loss: placed so that hitting it loses `sl_usd` dollars (default $5) at the bot's lot size, spread included.",
        "Exit: the trade is closed at the close of the candle it was opened in. If the new candle gives a signal, "
        "the next trade opens right away.",
        "Trailing stop: once the open profit reaches `trail_start_usd` (default $7), the SL moves to lock "
        "`trail_lock_usd` profit (default $5). After that, every further `trail_step_usd` (default $2) of profit moves "
        "the SL up by the same $2 (profit $9 → SL locks $7, $11 → $9, ...).",
        "The bot's SL/TP/trailing pip settings, Risk % and Break-even are not used by this strategy.",
    ]
    notes = [
        "Very high trade frequency: up to one trade per minute, so spread and commission decide the result. "
        "Use it only on symbols with a tight spread and backtest with a realistic spread first.",
        "Momentum-following: it does best in steady, trending bursts and loses in choppy, alternating candles.",
        "The engine checks for a new candle every few seconds (POLL_SECONDS, default 5), so entries happen "
        "0-5 seconds after the candle closes.",
        "Dollar amounts are converted to price using the broker's pip value for the symbol and the lot size, so "
        "the same $5 is a few pips on EURUSD and a different distance on gold or indices.",
    ]
    param_info = {
        "sl_usd": "Stop loss in account currency (dollars) at the bot's lot size.",
        "trail_start_usd": "Open profit (dollars) that starts the trailing stop.",
        "trail_lock_usd": "Profit (dollars) the SL locks in when trailing starts. Must be below trail_start_usd.",
        "trail_step_usd": "After trailing starts, each further move of this many dollars moves the SL by the same amount.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if float(p["sl_usd"]) <= 0:
            raise ValueError("candle_chase: sl_usd must be above 0")
        if float(p["trail_start_usd"]) > 0 and not 0 <= float(p["trail_lock_usd"]) < float(p["trail_start_usd"]):
            raise ValueError("candle_chase: trail_lock_usd must be between 0 and trail_start_usd")
        if float(p["trail_step_usd"]) < 0:
            raise ValueError("candle_chase: trail_step_usd can't be negative")

    @property
    def min_bars(self) -> int:
        return 3

    def money_stops(self) -> dict:
        p = self.params
        return {"sl": float(p["sl_usd"]), "trail_start": float(p["trail_start_usd"]),
                "trail_lock": float(p["trail_lock_usd"]), "trail_step": float(p["trail_step_usd"])}

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        body = df["close"] - df["open"]
        return pd.Series(np.where(body > 0, 1, np.where(body < 0, -1, 0)), index=df.index, dtype=int)

    def explain_state(self, df, pip):
        o, c = float(df["open"].iloc[-1]), float(df["close"].iloc[-1])
        body = (c - o) / pip
        kind = "bullish" if body > 0 else "bearish" if body < 0 else "a doji"
        nxt = "BUY" if body > 0 else "SELL" if body < 0 else "no trade"
        return [f"Last closed candle: open {o}, close {c}, body {body:+.1f} pips ({kind}) → {nxt}.",
                "Every candle close triggers a new decision; the open trade is closed at that moment."]

