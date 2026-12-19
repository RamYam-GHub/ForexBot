import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategies.rsi_reversion import wilder_rsi


def test_buys_dips_only_in_an_up_trend():
    df = synthetic_bars(4000, start=2000, freq="1h")
    s = create_strategy("rsi_reversion", {"rsi_len": 2, "oversold": 10, "overbought": 90, "exit_ma": 5, "exit_rsi": 0})
    sig = s.generate_signals(df)
    r, t = wilder_rsi(df["close"], 2), df["close"].rolling(200).mean()
    assert (sig == 1).any() and (sig == -1).any()
    assert (r[sig == 1] < 10).all() and (df["close"][sig == 1] > t[sig == 1]).all()
    assert (r[sig == -1] > 90).all() and (df["close"][sig == -1] < t[sig == -1]).all()


def test_exit_on_close_above_exit_sma():
    df = synthetic_bars(500, start=2000, freq="1h")
    ex = create_strategy("rsi_reversion", {"rsi_len": 2, "oversold": 10, "overbought": 90, "exit_ma": 5, "exit_rsi": 0}).generate_exits(df)
    m = df["close"].rolling(5).mean()
    assert ((ex == 1) == (df["close"] > m)).iloc[10:].all()


def test_default_exits_at_rsi_50():
    df = synthetic_bars(500, start=2000, freq="1h")
    ex = create_strategy("rsi_reversion").generate_exits(df)
    r = wilder_rsi(df["close"], 14)
    assert ((ex == 1) == (r > 50)).iloc[30:].all() and ((ex == -1) == (r < 50)).iloc[30:].all()


def test_rsi_extremes():
    up = pd.Series(np.arange(30, dtype=float))
    assert wilder_rsi(up, 2).iloc[-1] == 100 and wilder_rsi(-up, 2).iloc[-1] == 0


def test_backtest_trades_end_mostly_by_exit_rule():
    df = synthetic_bars(4000, start=2000, freq="1h")
    s = create_strategy("rsi_reversion")
    r = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=2, stop_mode="atr", sl_atr=5, rr=None,
                                           max_hold_bars=20, close_on_opposite=True))
    reasons = [t["reason"] for t in r["trades"]]
    assert reasons and reasons.count("exit rule") > len(reasons) / 2
