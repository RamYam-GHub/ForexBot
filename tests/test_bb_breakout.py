import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategies.bb_breakout import bollinger


def test_bb_breakout_signals_are_first_closes_outside_the_bands():
    df = synthetic_bars(3000, start=2000, freq="1h")
    s = create_strategy("bb_breakout", {"squeeze_pct": 0, "std": 2.0, "trend_ema": 0})
    assert not s.sets_own_stops and s.generate_orders(df) is None
    sig = s.generate_signals(df)
    _, up, lo, _ = bollinger(df["close"], 20, 2.0)
    assert (sig == 1).any() and (sig == -1).any()
    assert (df["close"][sig == 1] > up[sig == 1]).all() and (df["close"][sig == -1] < lo[sig == -1]).all()
    prev_in = df["close"].shift(1) <= up.shift(1)
    assert prev_in[sig == 1].all()


def test_squeeze_filter_only_removes_signals():
    df = synthetic_bars(3000, start=2000, freq="1h")
    plain = create_strategy("bb_breakout", {"squeeze_pct": 0}).generate_signals(df)
    sq = create_strategy("bb_breakout").generate_signals(df)
    assert (sq != 0).sum() < (plain != 0).sum()
    assert ((sq != 0) <= (plain != 0)).all()


def test_squeeze_breakout_is_caught():
    # quiet range then a strong rally: the first close above the upper band is a BUY
    n = 300
    rng = np.random.default_rng(1)
    close = np.r_[100 + rng.normal(0, 0.5, 200), 100 + rng.normal(0, 0.05, 60), 100 + np.cumsum(np.full(40, 0.4))]
    idx = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": close, "high": close + 0.05, "low": close - 0.05, "close": close}, index=idx)
    sig = create_strategy("bb_breakout", {"trend_ema": 0}).generate_signals(df)
    assert sig.iloc[260:265].eq(1).any() and not sig.iloc[260:].eq(-1).any()


def test_runs_with_atr_stops_in_backtest():
    df = synthetic_bars(3000, start=2000, freq="1h")
    s = create_strategy("bb_breakout")
    d = s.bot_defaults
    r = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=2, stop_mode="atr", sl_atr=d["sl_atr"], rr=d["rr"],
                                           trail_atr=d["trail_atr"], trail_start_r=d["trail_start_r"],
                                           breakeven_r=d["breakeven_r"], close_on_opposite=True))
    assert r["stats"]["trades"] > 0


def test_symbol_tips_override_general_tips():
    from app.strategies import list_strategies
    from app.strategies.base import symbol_advice
    from app.strategy_stats import pick_timeframe
    s = next(x for x in list_strategies() if x["name"] == "bb_breakout")
    assert symbol_advice(s, "BTCUSD.r")[0]["M5"]["rating"] == "avoid"      # broker suffix still matches
    assert symbol_advice(s, "XAUUSD")[0]["M5"]["rating"] == "weak"         # general tips
    assert pick_timeframe(s, "BTCUSD")[1]["params"]["trend_ema"] == 0
