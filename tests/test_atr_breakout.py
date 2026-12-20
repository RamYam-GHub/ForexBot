from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.indicators import atr, ema, true_range
from app.strategies import create_strategy


def _df():
    return synthetic_bars(5000, start=2000, freq="1h")


def test_channel_breakouts_close_beyond_ema_plus_k_atr():
    df = _df()
    sig = create_strategy("atr_breakout", {"k": 2.0}).generate_signals(df)
    m, a = ema(df["close"], 20), atr(df, 14)
    b, x = sig == 1, sig == -1
    assert b.any() and x.any()
    assert (df["close"][b] > (m + 2 * a)[b]).all() and (df["close"][x] < (m - 2 * a)[x]).all()
    prev = df["close"].shift(1) <= (m + 2 * a).shift(1)
    assert prev[b].all()                                 # only the first close beyond the band


def test_expansion_candles():
    df = _df()
    sig = create_strategy("atr_breakout", {"mode": "expansion", "k": 1.5}).generate_signals(df)
    tr, a = true_range(df), atr(df, 14).shift(1)
    b = sig == 1
    assert b.any()
    assert (tr[b] >= 1.5 * a[b]).all() and (df["close"][b] > df["high"].shift(1)[b]).all()
    assert ((df["high"] - df["close"])[b] <= 0.25 * (df["high"] - df["low"])[b] + 1e-12).all()


def test_exit_on_the_middle_line_and_backtest():
    df = _df()
    s = create_strategy("atr_breakout")
    ex, m, c = s.generate_exits(df), ema(df["close"], 20), df["close"]
    assert ((ex == 1) == ((c < m) & (c.shift(1) >= m.shift(1)))).all()
    assert (create_strategy("atr_breakout", {"exit_mid": False}).generate_exits(df) == 0).all()
    r = run_backtest(df, s, BacktestConfig(pip=0.1, spread_pips=2, stop_mode="atr", sl_atr=2, rr=None))
    assert any(t["reason"] == "exit rule" for t in r["trades"])
