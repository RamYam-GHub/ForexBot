"""Command-line backtest / quick parameter sweep.

Examples
  python -m scripts.backtest_cli --synthetic
  python -m scripts.backtest_cli --csv data/EURUSD_M15.csv --strategy sma_cross --params "{\"fast\":10,\"slow\":40}"
  python -m scripts.backtest_cli --mt5 EURUSD --timeframe H1 --bars 20000
  python -m scripts.backtest_cli --csv data/EURUSD_M15.csv --sweep "fast=10,20,30" "slow=50,100"
"""
import argparse
import itertools
import json

from app.backtest import BacktestConfig, load_csv, run_backtest, synthetic_bars
from app.strategies import create_strategy


def main():
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--csv")
    src.add_argument("--mt5", metavar="SYMBOL", help="Pull history from a running MT5 terminal")
    src.add_argument("--synthetic", action="store_true")
    ap.add_argument("--timeframe", default="M15")
    ap.add_argument("--bars", type=int, default=10000)
    ap.add_argument("--strategy", default="sma_cross")
    ap.add_argument("--params", default="{}")
    ap.add_argument("--sl", type=float, default=20)
    ap.add_argument("--tp", type=float, default=40)
    ap.add_argument("--trail", type=float, default=15)
    ap.add_argument("--trail-activation", type=float, default=10)
    ap.add_argument("--spread", type=float, default=1.0)
    ap.add_argument("--pip", type=float, default=0.0001, help="0.01 for JPY pairs")
    ap.add_argument("--sweep", nargs="*", default=[], help='e.g. "fast=10,20" "slow=50,100"')
    a = ap.parse_args()

    if a.csv:
        df = load_csv(a.csv)
    elif a.mt5:
        from app.brokers.mt5_broker import MT5Broker
        b = MT5Broker(None, "", "")
        b.connect()
        df = b.get_bars(a.mt5, a.timeframe, a.bars)
        a.pip = b.symbol_info(a.mt5).pip
        b.shutdown()
    else:
        df = synthetic_bars(a.bars)

    cfg = BacktestConfig(sl_pips=a.sl, tp_pips=a.tp or None, trail_pips=a.trail or None,
                         trail_activation_pips=a.trail_activation, spread_pips=a.spread, pip=a.pip)
    base = json.loads(a.params)
    grid = {k: [float(x) if "." in x else int(x) for x in v.split(",")]
            for k, v in (s.split("=", 1) for s in a.sweep)}
    combos = [dict(zip(grid, vals)) for vals in itertools.product(*grid.values())] or [{}]

    print(f"{len(df)} bars  {df.index[0]} -> {df.index[-1]}")
    rows = []
    for combo in combos:
        params = {**base, **combo}
        stats = run_backtest(df, create_strategy(a.strategy, params), cfg)["stats"]
        rows.append((params, stats))
        print(json.dumps(params), json.dumps(stats))
    if len(rows) > 1:
        best = max(rows, key=lambda r: r[1].get("net_pips", float("-inf")))
        print("\nBEST by net pips:", json.dumps(best[0]), json.dumps(best[1]))


if __name__ == "__main__":
    main()
