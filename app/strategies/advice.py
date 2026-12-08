"""Per-timeframe recommendations for each strategy, shown in the dashboard's
"Strategy details -> 6 · Timeframe tips" tab.

Source: backtests run on 2026-12-01 against Vantage MT5 history (XAUUSD and EURUSD), with
the live spread, close-on-opposite = Yes, and stops sized from ATR (median candle range of
the timeframe). Three stop plans were compared on every strategy x timeframe x params:
  trail = SL 1.5x ATR, TP 3x ATR, trailing 1.5x ATR (starts at +1x ATR)
  fixed = SL 1.5x ATR, TP 3x ATR, no trailing
  wide  = SL 3x ATR,  TP 6x ATR, no trailing
History available per timeframe: M1 ~7 weeks, M5 ~8.5 months, M15 ~15 months, M30 ~20 months,
H1 ~3.4 years, H4 ~5 years, D1 ~11 years. PF = profit factor (gross win / gross loss; > 1 = profitable).
Re-run the backtests after market conditions change; past results do not guarantee future ones.
"""

TRAIL = {"sl_atr": 1.5, "tp_atr": 3, "trail_atr": 1.5, "act_atr": 1.0}
FIXED = {"sl_atr": 1.5, "tp_atr": 3, "trail_atr": None}
WIDE = {"sl_atr": 3, "tp_atr": 6, "trail_atr": None}

SOURCE = ("From backtests on Vantage MT5 history run on 1 Dec 2026 (XAUUSD and EURUSD, live spread, stops sized "
          "from ATR). Ratings: Good = profit factor ≥ 1.25 over a decent sample · OK = 1.1–1.25 or a good result on "
          "few trades · Weak = about break-even · Avoid = lost money. Short timeframes have less history "
          "(M1 ≈ 7 weeks), so their results are less reliable.")

ADVICE = {
    # ------------------------------------------------------------------ SMA cross
    "sma_cross": {
        "source": SOURCE,
        "tf": {
            "M1": {"rating": "avoid", "params": {"fast": 50, "slow": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "Loses on every setting tested. Crosses on 1-minute candles are mostly noise and the spread eats the edge.",
                   "details": ["XAUUSD spread (~28 pips) is ~14% of a typical M1 candle; EURUSD spread is about the whole M1 candle.",
                               "Move this bot to **M30 or H1**. If you must stay on M1, use 50/200 with wide stops to cut the number of trades."],
                   "evidence": "XAUUSD 20/50: PF 0.83–0.86 (1,140 trades); 10/30: PF 0.83–0.85; 50/200: PF 0.66–0.83. EURUSD: PF 0.2–0.55."},
            "M5": {"rating": "weak", "params": {"fast": 50, "slow": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "About break-even. Only the slow 50/200 pair with wide stops stays slightly positive.",
                   "details": ["10/30 loses (PF 0.92) because it trades ~2,000 times and pays the spread each time.",
                               "Prefer M30 or higher for this strategy."],
                   "evidence": "XAUUSD 50/200 wide: PF 1.06 (305 trades); 20/50: PF 0.96–1.00. EURUSD: PF 0.41–0.94 (avoid)."},
            "M15": {"rating": "weak", "params": {"fast": 50, "slow": 200}, **WIDE, "close_on_opposite": True,
                    "summary": "Marginal. 50/200 with wide stops is the best version, but drawdowns are large compared with the profit.",
                    "details": ["Tight stops (1.5× ATR) with 50/200 lose (PF 0.72–0.79): slow crosses need room.",
                                "EURUSD loses on every setting here."],
                    "evidence": "XAUUSD 50/200 wide: PF 1.13 (187 trades); 10/30 fixed: PF 1.07; 20/50: PF 0.96–1.04. EURUSD: PF 0.64–0.85."},
            "M30": {"rating": "good", "params": {"fast": 50, "slow": 200}, **WIDE, "close_on_opposite": True,
                    "summary": "Good on gold: 50/200 with wide stops (SL 3× ATR, TP 6× ATR) was the best intraday setting.",
                    "details": ["20/50 also works (PF 1.11–1.13); 10/30 only with wide stops.",
                                "Not for EURUSD (all settings PF < 1)."],
                    "evidence": "XAUUSD 50/200 wide: PF 1.67, 46% wins, 112 trades in 20 months; 50/200 trail: PF 1.36. EURUSD: PF 0.43–0.96."},
            "H1": {"rating": "good", "params": {"fast": 50, "slow": 200}, **TRAIL, "close_on_opposite": True,
                   "summary": "Most consistent timeframe: every SMA pair was profitable on gold. 50/200 with trailing had the smallest drawdown.",
                   "details": ["Alternative: 20/50 with fixed SL 1.5× / TP 3× ATR (PF 1.27, 435 trades).",
                               "EURUSD: only 50/200 with wide stops was positive (PF 1.33, 122 trades)."],
                   "evidence": "XAUUSD 50/200 trail: PF 1.35 (118 trades, 3.4 years); 20/50 fixed: PF 1.27; 10/30: PF 1.17–1.25."},
            "H4": {"rating": "good", "params": {"fast": 20, "slow": 50}, **WIDE, "close_on_opposite": True,
                   "summary": "Good with 20/50 or 10/30 and wide stops. Avoid 50/200 here (too slow, PF < 1).",
                   "details": ["10/30 wide: PF 1.33 on 319 trades (more trades, similar quality).",
                               "EURUSD: 10/30 with trailing was positive (PF 1.17, 305 trades)."],
                   "evidence": "XAUUSD 20/50 wide: PF 1.42 (161 trades, 5 years); 10/30 wide: PF 1.33; 50/200: PF 0.70–1.03."},
            "D1": {"rating": "ok", "params": {"fast": 20, "slow": 50}, **TRAIL, "close_on_opposite": True,
                   "summary": "Works, but trades only ~5 times a year, so one bad trend change hurts a lot.",
                   "details": ["EURUSD: 10/30 with fixed stops was positive (PF 1.22, 113 trades over 11 years)."],
                   "evidence": "XAUUSD 20/50 trail: PF 1.57 (60 trades, 11 years); 10/30: PF 0.92–1.19."},
        },
        "improvements": [
            "Biggest gain: move it off M1/M5. Results improve steadily with the timeframe: losing on M1, break-even on M5–M15, profitable from M30 up.",
            "Size stops from volatility (ATR) instead of fixed pips. The Timeframe tips tab does this for you with **Apply to the form**.",
            "Add a trend-strength filter (e.g. only trade when ADX > 20, or when the slow SMA is sloping) to skip the sideways whipsaws that cause most losses.",
            "Trade only the London/New York sessions (07:00–20:00 UTC) on M15–H1. Asian-session crosses on gold are frequent and weak.",
            "Confirm with a higher timeframe: e.g. on H1, only take BUY crosses when price is above the H4 200-SMA.",
        ],
    },
}
