import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategies.amtbl import supertrend
from app.strategies.supertrend_adx import dmi, supertrend_line


def test_supertrend_matches_the_existing_one():
    df = synthetic_bars(2000, start=2000, freq="1h")
    d, line = supertrend_line(df, 10, 3.0)
    assert (d.dropna() == supertrend(df, 10, 3.0).dropna()).all()
    up = d == 1
    assert (line[up] <= df["close"][up]).all() and (line[d == -1] >= df["close"][d == -1]).all()


def test_entries_are_confirmed_by_adx_and_di():
    df = synthetic_bars(4000, start=2000, freq="1h")
    s = create_strategy("supertrend_adx")
    sig = s.generate_signals(df)
    d, _ = supertrend_line(df, 10, 3.0)
    pdi, mdi, adx = dmi(df, 14)
    b, x = sig == 1, sig == -1
    assert b.any() and x.any()
    assert (d[b] == 1).all() and (adx[b] >= 20).all() and (pdi[b] > mdi[b]).all()
    assert (d[x] == -1).all() and (adx[x] >= 20).all() and (mdi[x] > pdi[x]).all()


def test_one_entry_per_supertrend_leg_and_flip_exit():
    df = synthetic_bars(4000, start=2000, freq="1h")
    s = create_strategy("supertrend_adx")
    sig, ex = s.generate_signals(df), s.generate_exits(df)
    d, _ = supertrend_line(df, 10, 3.0)
    leg = (d.ne(d.shift(1))).cumsum()
    assert (sig != 0).groupby(leg).sum().max() <= 1
    assert ((ex != 0) == (d.ne(d.shift(1)) & d.shift(1).notna())).iloc[50:].all()


def test_backtest_runs_with_exit_rule():
    df = synthetic_bars(4000, start=2000, freq="1h")
    r = run_backtest(df, create_strategy("supertrend_adx"),
                     BacktestConfig(pip=0.1, spread_pips=2, stop_mode="atr", sl_atr=3, rr=None, close_on_opposite=True))
    assert any(t["reason"] == "exit rule" for t in r["trades"])
