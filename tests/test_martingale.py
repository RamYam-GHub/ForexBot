import numpy as np
import pandas as pd
import pytest

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy


def _cfg(**kw):
    return BacktestConfig(lots=0.01, pip=0.0001, pip_value_per_lot=10, spread_pips=1, trail_pips=None,
                          max_positions=8, close_on_opposite=False, **kw)


def test_caps_are_enforced():
    for bad in ({"multiplier": 2.5}, {"multiplier": 0.9}, {"max_levels": 9}, {"max_levels": 0},
                {"basket_sl_steps": 0}, {"step_atr": 0}, {"sides": "x"}):
        with pytest.raises(ValueError):
            create_strategy("martingale", bad)


def test_levels_grow_and_share_one_stop():
    df = synthetic_bars(8000, seed=3)
    o = create_strategy("martingale", {"multiplier": 2.0}).generate_orders(df)
    ent = o[o.signal != 0]
    assert ent.level.max() >= 2
    assert (ent.level <= 4).all()
    assert np.allclose(ent.lot_mult, 2.0 ** ent.level)
    # every level of a basket carries the stop of its first trade
    for i, row in ent[ent.level > 0].iterrows():
        first = ent.loc[:i][ent.loc[:i].level == 0].iloc[-1]
        assert row.sl == first.sl and row.signal == first.signal


def test_backtest_sizes_levels_and_closes_baskets_together():
    df = synthetic_bars(8000, seed=3)
    r = run_backtest(df, create_strategy("martingale", {"multiplier": 2.0}), _cfg())
    tr = r["trades"]
    assert tr and r["stats"]["signals_skipped"] == 0
    assert {t["reason"] for t in tr} <= {"exit rule", "sl", "end"}
    assert max(t["lots"] for t in tr) > 0.01
    by_exit = {}
    for t in tr:
        by_exit.setdefault(t["exit_time"], set()).add(t["reason"])
    assert all(len(v) == 1 for v in by_exit.values())     # a basket ends all at once, for one reason


def test_no_lookahead():
    df = synthetic_bars(3000, seed=5)
    s = create_strategy("martingale", {})
    full = s.generate_orders(df)
    cut = s.generate_orders(df.iloc[:2000])
    pd.testing.assert_frame_equal(full.iloc[:2000], cut, check_freq=False)


def test_out_of_sync_level_is_skipped():
    # a backtest that can only hold 1 position can never add level 2: those signals are skipped, not mis-sized
    df = synthetic_bars(8000, seed=3)
    r = run_backtest(df, create_strategy("martingale", {"multiplier": 2.0}), _cfg().__class__(
        lots=0.01, pip=0.0001, pip_value_per_lot=10, spread_pips=1, trail_pips=None, max_positions=1,
        close_on_opposite=False))
    assert all(t["lots"] == 0.01 for t in r["trades"])
