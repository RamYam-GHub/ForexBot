from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.indicators import ema
from app.strategies import create_strategy
from app.strategies.macd_momentum import macd


def test_buys_are_crosses_below_zero_in_an_up_trend():
    df = synthetic_bars(4000, start=2000, freq="1h")
    sig = create_strategy("macd_momentum").generate_signals(df)
    m, s, _ = macd(df["close"], 12, 26, 9)
    t = ema(df["close"], 200)
    b, x = sig == 1, sig == -1
    assert b.any() and x.any()
    assert (m[b] > s[b]).all() and (m.shift(1)[b] <= s.shift(1)[b]).all() and (m[b] < 0).all()
    assert (df["close"][b] > t[b]).all() and (df["close"][x] < t[x]).all() and (m[x] > 0).all()


def test_zero_line_entries():
    df = synthetic_bars(4000, start=2000, freq="1h")
    sig = create_strategy("macd_momentum", {"entry": "zero", "trend_ema": 0}).generate_signals(df)
    m, _, _ = macd(df["close"], 12, 26, 9)
    assert (m[sig == 1] > 0).all() and (m.shift(1)[sig == 1] <= 0).all()


def test_exit_on_opposite_cross_and_can_be_switched_off():
    df = synthetic_bars(3000, start=2000, freq="1h")
    s = create_strategy("macd_momentum", {"exit_on_cross": True})
    m, sl, _ = macd(df["close"], 12, 26, 9)
    ex = s.generate_exits(df)
    assert ((ex == 1) == ((m < sl) & (m.shift(1) >= sl.shift(1)))).all()
    assert (create_strategy("macd_momentum").generate_exits(df) == 0).all()        # default: no cross exit
    r = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=2, stop_mode="atr", sl_atr=2, rr=None, close_on_opposite=True))
    assert any(t["reason"] == "exit rule" for t in r["trades"])
