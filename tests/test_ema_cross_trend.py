import numpy as np

from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy
from app.strategy_stats import pick_timeframe, summarise


def test_ema_cross_trend_signals_follow_trend_and_use_bot_stops():
    df = synthetic_bars(3000, start=2000, freq="1h")
    s = create_strategy("ema_cross_trend")
    assert not s.sets_own_stops and s.generate_orders(df) is None
    sig = s.generate_signals(df)
    assert (sig == 1).any() and (sig == -1).any()
    from app.indicators import ema
    t = ema(df["close"], 200)
    assert (df["close"][sig == 1] > t[sig == 1]).all() and (df["close"][sig == -1] < t[sig == -1]).all()
    assert create_strategy("ema_cross_trend", {"sl_atr": 1.5, "rr": 2}).params == s.params   # old params ignored


def test_card_summary_numbers():
    df = synthetic_bars(3000, start=2000, freq="1h")
    r = run_backtest(df, create_strategy("ema_cross_trend"),
                     BacktestConfig(pip=0.1, spread_pips=2, initial_balance=10_000, risk_percent=1.0, pip_value_per_lot=1))
    out = summarise(r, 1.0)
    assert out["trades"] == out["buys"] + out["sells"] == out["wins"] + out["losses"]
    assert out["curve"][0] == 10_000 and len(out["curve"]) <= 61
    assert "today_pct" in out and "annual_pct" in out


def test_pick_timeframe_prefers_best_rating():
    s = {"timeframes": None, "tf_advice": {"M5": {"rating": "ok"}, "H4": {"rating": "good"}, "H1": {"rating": "weak"}}}
    assert pick_timeframe(s)[0] == "H4"
    assert pick_timeframe({"timeframes": ["M15"], "tf_advice": {}})[0] == "M15"
