from app.backtest import BacktestConfig, run_backtest, synthetic_bars
from app.strategies import create_strategy


def test_no_entries_before_trade_from():
    df = synthetic_bars(4000)
    strat = create_strategy("sma_cross", {})
    base = run_backtest(df, strat, BacktestConfig())
    cut = df.index[2500]
    r = run_backtest(df, strat, BacktestConfig(trade_from=cut))
    assert base["trades"] and any(str(t["entry_time"]) < str(cut) for t in base["trades"])
    assert r["trades"] and all(str(t["entry_time"]) >= str(cut) for t in r["trades"])
    assert len(r["trades"]) < len(base["trades"])
