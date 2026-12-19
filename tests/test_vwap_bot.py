import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategies.vwap_bot import session_vwap


def _df(n=3000):
    df = synthetic_bars(n, start=2000, freq="15min")
    df["volume"] = np.random.default_rng(3).integers(50, 500, len(df))
    return df


def test_vwap_restarts_each_utc_day():
    df = _df(500)
    vwap, up, lo, n = session_vwap(df, 2.0)
    first = n == 1
    tp = (df["high"] + df["low"] + df["close"]) / 3
    assert np.allclose(vwap[first], tp[first])            # a session's first candle: VWAP = its typical price
    assert (up >= vwap).all() and (lo <= vwap).all()
    assert (df.index[first].hour == 0).all()


def test_pullback_buys_dips_to_a_rising_vwap():
    df = _df()
    s = create_strategy("vwap_bot")
    sig = s.generate_signals(df)
    vwap, *_ = session_vwap(df, 2.0)
    b = sig == 1
    assert b.any() and (sig == -1).any()
    assert (df["low"][b] <= vwap[b]).all() and (df["close"][b] > vwap[b]).all()
    assert (vwap[b] > vwap.shift(10)[b]).all()


def test_reversion_fades_the_bands():
    df = _df()
    sig = create_strategy("vwap_bot", {"mode": "reversion"}).generate_signals(df)
    _, up, lo, _ = session_vwap(df, 2.0)
    assert (df["close"][sig == 1] < lo[sig == 1]).all() and (df["close"][sig == -1] > up[sig == -1]).all()


def test_trades_never_cross_the_session_end():
    df = _df()
    s = create_strategy("vwap_bot")
    r = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=1, stop_mode="atr", sl_atr=1.5, rr=None,
                                           close_on_opposite=True))
    assert r["trades"]
    for t in r["trades"][:-1]:
        a, b = pd.Timestamp(t["entry_time"]), pd.Timestamp(t["exit_time"])
        assert b.floor("D") == a.floor("D") or b == b.floor("D")   # exits at the next session's first open at the latest
