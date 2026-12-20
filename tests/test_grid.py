import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy, list_strategies


def _df():
    return synthetic_bars(6000, start=2000, freq="15min")


def test_orders_buy_low_half_sell_high_half_with_grid_stops():
    df = _df()
    s = create_strategy("grid", {"adx_max": 0})
    o = s.generate_orders(df)
    hi, lo, step, mid = s._grid(df)
    b, x = o.signal == 1, o.signal == -1
    assert b.any() and x.any()
    assert (df.close[b] < mid[b] + 1e-9).all() and (df.close[x] > mid[x] - 1e-9).all()
    assert np.allclose(o.sl[b], lo[b] - step[b]) and np.allclose(o.sl[x], hi[x] + step[x])
    assert (o.tp[b] > df.close[b]).all() and (o.tp[x] < df.close[x]).all()
    k = (o.tp[b] - lo[b]) / step[b]
    assert np.allclose(k, np.round(k), atol=1e-6)                             # TPs sit on grid lines


def test_adx_filter_only_reduces_trades():
    df = _df()
    a = (create_strategy("grid", {"adx_max": 0}).generate_orders(df).signal != 0).sum()
    b = (create_strategy("grid").generate_orders(df).signal != 0).sum()
    assert 0 < b < a


def test_backtest_holds_several_positions_up_to_max():
    df = _df()
    s = create_strategy("grid", {"adx_max": 0})
    one = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=1, max_positions=1, close_on_opposite=False))
    five = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=1, max_positions=5, close_on_opposite=False))
    assert max(t["open_at_entry"] for t in one["trades"]) == 1
    assert max(t["open_at_entry"] for t in five["trades"]) == 5
    assert five["stats"]["trades"] > one["stats"]["trades"]
    assert {t["reason"] for t in five["trades"]} <= {"tp", "sl", "end"}
    # overlapping trades: balance follows the exit order
    assert [t["exit_time"] for t in five["trades"]] == sorted(t["exit_time"] for t in five["trades"])


def test_single_position_strategies_ignore_max_positions():
    df = _df()
    s = create_strategy("sma_cross")
    a = run_backtest(df, s, BacktestConfig(pip=0.1, max_positions=1))
    b = run_backtest(df, s, BacktestConfig(pip=0.1, max_positions=5))
    assert a["trades"] == b["trades"]


def test_listed_as_multi_position_with_own_stops():
    g = next(s for s in list_strategies() if s["name"] == "grid")
    assert g["multi_position"] and g["sets_own_stops"] and g["bot_defaults"]["close_on_opposite"] is False
