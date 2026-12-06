import numpy as np
import pandas as pd

from app.strategies.base import Strategy, register


@register
class CandleChase(Strategy):
    """One trade per candle in the direction of the candle that just closed."""
    name = "candle_chase"
    description = ("Candle chase (M1, M5 or M15): as each candle closes, open a trade in its direction (bullish = BUY, "
                   "bearish = SELL) and close it at the next candle close. Picking it sets the stops in dollars.")
    default_params = {}
    timeframes = ["M1", "M5", "M15"]
    exit_at_bar_close = True
    # filled into the bot / backtest forms when the strategy is picked (change the timeframe to M5 / M15 afterwards)
    bot_defaults = {"timeframe": "M1", "lots": 0.1, "max_positions": 1, "close_on_opposite": True,
                    "risk_percent": None, "max_hold_bars": None, "breakeven_r": None,
                    "stop_mode": "money", "sl_money": 5, "tp_money": None,
                    "trail_start_money": 7, "trail_lock_money": 5, "trail_step_money": 2}
    rules = [
        "As soon as a candle closes (and the next one starts), look at that candle: close above open = bullish → BUY; "
        "close below open = bearish → SELL. A candle with no body (doji) gives no trade.",
        "Exit: the trade is closed at the close of the candle it was opened in (or earlier by its SL / TP / trailing "
        "stop). If the new candle gives a signal, the next trade opens right away.",
        "Picking this strategy fills the bot form with: Lots 0.1, Stops in = Dollars, SL $5, no TP, trailing from +$7 "
        "that locks $5, then moves the SL $2 for every further $2 of profit ($9 → locks $7, $11 → $9, ...). "
        "You can change any of them on the form.",
        "Timeframe: M1 (default), M5 or M15. The trade always lasts one candle: 1, 5 or 15 minutes.",
    ]
    notes = [
        "On M5 / M15 a candle moves several times further than on M1, so a $5 stop at 0.1 lot is hit far more often "
        "inside the candle. Widen SL $ / Trail start $ (or lower Lots) for the bigger timeframe and backtest each one.",
        "Very high trade frequency: up to one trade per candle (60 an hour on M1, 12 on M5, 4 on M15), so spread and commission decide the result. "
        "Use it only on symbols with a tight spread and backtest with a realistic spread first.",
        "Momentum-following: it does best in steady, trending bursts and loses in choppy, alternating candles.",
        "The engine checks for a new candle every few seconds (POLL_SECONDS, default 5), so entries happen "
        "0-5 seconds after the candle closes.",
        "Dollar stops are converted to price using the broker's pip value for the symbol and the lot size, so "
        "the same $5 is a few pips on EURUSD and a different distance on gold or indices.",
    ]

    @property
    def min_bars(self) -> int:
        return 3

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
