import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategies.orb import opening_ranges


def _bars(n=20000):
    return synthetic_bars(n, start=2000, freq="5min")


def test_range_is_the_first_30_minutes_after_the_open():
    df = _bars(3000)
    g, el, hi, lo, tf = opening_ranges(df, 7, 0, 30)
    assert tf == 5
    day = df.index[(df.index.hour == 7) & (df.index.minute == 0)][1]
    r = df[day:day + pd.Timedelta(minutes=25)]
    after = day + pd.Timedelta(minutes=30)
    assert hi[after] == r["high"].max() and lo[after] == r["low"].min()
    assert np.isnan(hi[day + pd.Timedelta(minutes=10)])          # unknown while the range forms


def test_one_breakout_per_day_after_the_range():
    df = _bars()
    s = create_strategy("orb", {"open_hour": 7, "max_range_mult": 0})
    sig = s.generate_signals(df)
    g, el, hi, lo, _ = opening_ranges(df, 7, 0, 30)
    b, x = sig == 1, sig == -1
    assert b.any() and x.any()
    assert (df["close"][b] > hi[b]).all() and (df["close"][x] < lo[x]).all()
    assert (el[sig != 0] >= 30).all() and (el[sig != 0] < 30 + 180).all()
    assert (sig != 0).groupby(g).sum().max() == 1


def test_trades_close_the_same_day():
    df = _bars()
    s = create_strategy("orb", {"open_hour": 7, "max_range_mult": 0, "fail_exit": "none"})
    r = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=1, stop_mode="atr", sl_atr=50, rr=None,
                                           close_on_opposite=True))
    tr = r["trades"]
    assert tr and all(t["reason"] in ("exit rule", "end") for t in tr)
    for t in tr:
        if t["reason"] == "end":            # still open when the data ends
            continue
        a, b = pd.Timestamp(t["entry_time"]), pd.Timestamp(t["exit_time"])
        assert b - a <= pd.Timedelta(hours=8) and b.hour == 15 and b.minute == 0


def test_bad_params_are_rejected():
    import pytest
    for p in ({"exit_hours": 0.25}, {"fail_exit": "x"}, {"open_hour": 24}):
        with pytest.raises(ValueError):
            create_strategy("orb", p)
