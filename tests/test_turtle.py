import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategies.turtle import donchian


def _bars(close):
    idx = pd.date_range("2026-01-01", periods=len(close), freq="1h", tz="UTC")
    close = np.asarray(close, float)
    return pd.DataFrame({"open": close, "high": close + 0.1, "low": close - 0.1, "close": close}, index=idx)


def test_entries_are_first_closes_beyond_the_channel():
    df = synthetic_bars(3000, start=2000, freq="1h")
    s = create_strategy("turtle", {"skip_after_win": False})
    sig = s.generate_signals(df)
    hi, lo = donchian(df, 20)
    assert (sig == 1).any() and (sig == -1).any()
    assert (df["close"][sig == 1] > hi[sig == 1]).all() and (df["close"][sig == -1] < lo[sig == -1]).all()


def test_exit_rule_closes_trades_in_backtest():
    # up-trend breakout, then a drop through the 10-candle low: the trade ends by the exit rule, not the stop
    close = np.r_[np.full(40, 100.0), np.linspace(100, 110, 30), np.linspace(110, 106, 15), np.full(20, 106.0)]
    df = _bars(close)
    s = create_strategy("turtle", {"skip_after_win": False})
    ex = s.generate_exits(df)
    assert (ex == 1).any()
    r = run_backtest(df, s, BacktestConfig(pip=0.01, spread_pips=0, stop_mode="atr", atr_period=20, sl_atr=50,
                                           rr=None, close_on_opposite=True))
    assert r["trades"] and r["trades"][0]["side"] == "buy" and r["trades"][0]["reason"] == "exit rule"
    assert r["trades"][0]["profit"] > 0


def test_system1_filter_skips_after_a_winner():
    df = synthetic_bars(4000, start=2000, freq="1h")
    f = create_strategy("turtle").generate_signals(df)
    nf = create_strategy("turtle", {"skip_after_win": False}).generate_signals(df)
    assert 0 < (f != 0).sum() < (nf != 0).sum()


def test_strategies_without_exits_report_none():
    assert create_strategy("sma_cross").generate_exits(synthetic_bars(300)) is None
    assert not create_strategy("sma_cross").has_exits and create_strategy("turtle").has_exits
