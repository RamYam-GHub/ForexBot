import numpy as np
import pytest

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategies.piptrix import htf_trend


@pytest.fixture(scope="module")
def df():
    return synthetic_bars(6000)


def test_orders_have_stops_on_the_right_side(df):
    o = create_strategy("piptrix", {"min_score": 0}).generate_orders(df)
    s = o[o.signal != 0]
    assert len(s) > 0
    c = df["close"].reindex(s.index)
    assert ((s.signal > 0) == (s.sl < c)).all() and ((s.signal > 0) == (s.tp > c)).all()
    assert s.score.between(0, 100).all()


def test_no_lookahead(df):
    """Signals up to a candle must not change when later candles are added."""
    s = create_strategy("piptrix", {"min_score": 0})
    full = s.generate_signals(df)
    cut = s.generate_signals(df.iloc[:4500])
    assert (full.iloc[:4500].to_numpy() == cut.to_numpy()).all()
    t_full, t_cut = htf_trend(df, "4h", 2), htf_trend(df.iloc[:4500], "4h", 2)
    assert (t_full[:4500] == t_cut).all()


def test_chart_map_shape(df):
    m = create_strategy("piptrix", {}).chart_map(df, 0.0001)
    assert len(m["zones"]) == 3 and len(m["paths"]) == 2 and m["bars"] == 24
    for z in m["zones"]:
        assert z["lo"] < z["hi"]
    for p in m["paths"]:
        assert p["pts"][0][1] == pytest.approx(float(df["close"].iloc[-1]))


def test_backtest_runs(df):
    r = run_backtest(df, create_strategy("piptrix", {"min_score": 0}), BacktestConfig(spread_pips=1, lots=0.01))
    assert r["stats"]["trades"] >= 1


@pytest.mark.parametrize("bad", [{"bias": "x"}, {"swing": 0}, {"min_score": 120}, {"htf": "M5"}])
def test_bad_params(bad, df):
    with pytest.raises(ValueError):
        s = create_strategy("piptrix", bad)
        s.generate_signals(df)       # htf below the chart's timeframe is only known with the candles
