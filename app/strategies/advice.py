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

    # ------------------------------------------------------------------ RSI reversion
    "rsi_reversion": {
        "source": SOURCE,
        "tf": {
            "M1": {"rating": "avoid", "params": {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 200}, **WIDE,
                   "close_on_opposite": True,
                   "summary": "Without a trend filter it loses. With trend_ema = 200 and wide stops it was positive, but only on 7 weeks of data.",
                   "details": ["Default settings (no filter): PF 0.88–0.98 on gold, ~0.3 on EURUSD.",
                               "If you keep an M1 bot, at least set `trend_ema` to 200 and widen stops to 3× ATR. M5 or higher is safer."],
                   "evidence": "XAUUSD trend 200 wide: PF 1.37 (96 trades, 7 weeks); no filter: PF 0.88–0.98 (~1,200 trades). EURUSD: PF 0.2–0.6."},
            "M5": {"rating": "ok", "params": {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 200}, **FIXED,
                   "close_on_opposite": True,
                   "summary": "Positive with the 200-EMA trend filter, so it only buys dips in uptrends and sells rallies in downtrends.",
                   "details": ["Stricter 25/75 levels with wide stops: PF 1.54, but only 23 trades.",
                               "EURUSD stays slightly negative (PF ~0.9) even with the filter."],
                   "evidence": "XAUUSD trend 200 fixed: PF 1.24 (131 trades, 8.5 months); no filter: PF 0.93–0.98."},
            "M15": {"rating": "ok", "params": {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 200}, **TRAIL,
                    "close_on_opposite": True,
                    "summary": "The trend filter turns a big loser into a profitable setup; trailing works best here.",
                    "details": ["Without the filter it was one of the worst setups tested (PF 0.82–0.89).",
                                "EURUSD (your running EURUSD bot uses this TF): no filter + trailing gave PF 0.70; only no filter with wide "
                                "stops reached PF 1.03. Consider M30/H1 or another strategy for EURUSD."],
                    "evidence": "XAUUSD trend 200 trail: PF 1.24, 46% wins (67 trades, 15 months); 25/75: PF 2.1 (12 trades, small sample)."},
            "M30": {"rating": "good", "params": {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 200}, **FIXED,
                    "close_on_opposite": True,
                    "summary": "Good: with the 200-EMA filter and fixed SL 1.5× / TP 3× ATR it was clearly profitable.",
                    "details": ["25/75 levels: PF 3.6 but only 14 trades, so treat that as a hint, not proof.",
                                "EURUSD: break-even at best (PF 1.03 with wide stops)."],
                    "evidence": "XAUUSD trend 200 fixed: PF 1.71 (50 trades, 20 months); no filter: PF 0.92–0.97."},
            "H1": {"rating": "good", "params": {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 200}, **TRAIL,
                   "close_on_opposite": True,
                   "summary": "Best result for this strategy: 200-EMA filter plus trailing stop, small drawdown.",
                   "details": ["Do not use 25/75 here (9 trades, almost all lost).",
                               "EURUSD: break-even with the filter (PF 0.78–1.0)."],
                   "evidence": "XAUUSD trend 200 trail: PF 2.1, 53% wins (49 trades, 3.4 years); no filter: PF 0.82–0.88."},
            "H4": {"rating": "ok", "params": {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 200}, **WIDE,
                   "close_on_opposite": True,
                   "summary": "Profitable with the filter and wide stops, but only ~4 trades a year.",
                   "details": ["Without the filter it lost heavily (PF 0.68) on gold."],
                   "evidence": "XAUUSD trend 200 wide: PF 2.7 (18 trades, 5 years); fixed: PF 2.0 (22 trades)."},
            "D1": {"rating": "avoid", "params": {"period": 14, "oversold": 30, "overbought": 70, "trend_ema": 200}, **TRAIL,
                   "close_on_opposite": True,
                   "summary": "Too few signals with the filter (2–4 in 11 years) and losing without it.",
                   "details": ["Use H1–H4 instead."],
                   "evidence": "XAUUSD no filter: PF 0.35–0.88 (39–56 trades); trend 200: 3–4 trades. EURUSD: PF 0–0.95."},
        },
        "improvements": [
            "Always set `trend_ema` (200 tested). Without it this strategy lost money on every timeframe and both symbols.",
            "Use it on gold (XAUUSD). On EURUSD it was break-even or worse on every timeframe tested.",
            "Exit faster: mean-reversion bounces are short, so an exit when RSI crosses 50 (or TP at 1–1.5× SL) often beats a far TP.",
            "Add a time stop: close trades that haven't reached TP after ~20 candles, because the bounce has failed.",
            "Skip signals in the hour around big news (US CPI, NFP, FOMC): RSI extremes during news usually keep going.",
        ],
    },

    # ------------------------------------------------------------------ session fib breakout
    "session_fib_breakout": {
        "source": SOURCE + " This strategy only runs on M1 (it is built on 60 one-minute candles per range).",
        "tf": {
            "M1": {"rating": "ok", "params": {"tp_extension": 1.0}, "own_stops": True, "close_on_opposite": False,
                   "summary": "Default settings were break-even on gold. Taking profit at the 2.0 level (`tp_extension` 1.0) made it profitable.",
                   "details": ["XAUUSD: `tp_extension` 1.0 → PF 1.17. Moving the SL to the range edge (`sl_level` 0) made it worse (PF 0.88).",
                               "EURUSD: the opposite: SL at the range edge (`sl_level` 0, PF 1.13) or `one_trade_per_day` (PF 1.17) helped, a far TP hurt.",
                               "Only 7 weeks of M1 history were available (~95 trades), so re-check the backtest every few weeks."],
                   "evidence": "XAUUSD default: PF 1.00 (97 trades); tp_extension 1.0: PF 1.17 (91 trades, +8,100 pips); one trade/day: PF 0.97."},
        },
        "improvements": [
            "On XAUUSD set `tp_extension` to 1.0. On EURUSD use `sl_level` 0.0 or `one_trade_per_day` true instead.",
            "Skip sessions whose range is tiny compared with ATR (e.g. range < 0.5× H1 ATR): breakouts from very narrow ranges fail more often.",
            "Try dropping the 05:30 IST (Asian) session on EURUSD: liquidity is low and breakouts tend to reverse.",
            "Move the SL to break-even once price reaches the 1.0 level, instead of trailing; this matches how the levels are built.",
        ],
    },

    # ------------------------------------------------------------------ Donchian breakout (built 2026-12-02)
    "donchian_breakout": {
        "source": SOURCE + " Built on 2 Dec 2026 from Turtle-trading research; tested the same way.",
        "tf": {
            "M1": {"rating": "avoid", "params": {"period": 55}, **WIDE, "close_on_opposite": True,
                   "summary": "Loses on every setting: 1-minute breakouts are mostly noise plus spread.",
                   "evidence": "XAUUSD: PF 0.74–0.89 (650–2,560 trades). EURUSD: PF 0.26–0.65."},
            "M5": {"rating": "avoid", "params": {"period": 20, "trend_ema": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "Break-even at best on gold, losing on EURUSD.",
                   "evidence": "XAUUSD best: trend 200 + wide stops, PF 1.00 (1,226 trades). EURUSD: PF 0.46–0.79."},
            "M15": {"rating": "ok", "params": {"period": 55}, **WIDE, "close_on_opposite": True,
                    "summary": "Gold only: the 55-candle channel with wide stops becomes profitable.",
                    "evidence": "XAUUSD 55 wide: PF 1.23 (527 trades, 15 months); 20: PF 0.97–1.05. EURUSD: PF 0.62–0.85."},
            "M30": {"rating": "ok", "params": {"period": 55}, **WIDE, "close_on_opposite": True,
                    "summary": "Gold: profitable on every setting tested; 55 candles with wide stops was best.",
                    "evidence": "XAUUSD 55 wide: PF 1.19 (331 trades); all settings PF 1.02–1.23. EURUSD: PF 0.71–0.79."},
            "H1": {"rating": "good", "params": {"period": 55}, **WIDE, "close_on_opposite": True,
                   "summary": "Good on gold: every setting was profitable, best with the 55-candle channel and wide stops.",
                   "details": ["EURUSD stayed slightly negative (PF 0.71–0.95), which matches published tests."],
                   "evidence": "XAUUSD 55 wide: PF 1.34, 279 trades over 3.4 years; all settings PF 1.10–1.45."},
            "H4": {"rating": "good", "params": {"period": 20, "trend_ema": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "Strongest result: the 20-candle channel with the 200-EMA trend filter and wide stops.",
                   "details": ["Long-only also did well on gold (its long-term uptrend). EURUSD: about break-even (PF 0.8–1.04)."],
                   "evidence": "XAUUSD trend 200 wide: PF 1.76, 44% wins, 133 trades over 5 years; all settings PF 1.22–2.45."},
            "D1": {"rating": "ok", "params": {"period": 20, "long_only": True}, **FIXED, "close_on_opposite": True,
                   "summary": "Very profitable on gold, but only ~3 trades a year, and long-only rides gold's uptrend.",
                   "details": ["EURUSD: trend 200 + wide stops PF 1.21 (66 trades over 11 years)."],
                   "evidence": "XAUUSD long-only fixed: PF 2.57 (32 trades, 11 years); all settings PF 1.46–9.0 on few trades."},
        },
        "improvements": [
            "Use it on gold from H1 up. That is where both our backtests and published tests found the edge.",
            "Give trades room: wide ATR stops (3× SL, 6× TP) won on most timeframes, because breakout systems profit from a few big trends.",
            "Consider long-only on gold, but remember that this relies on gold's long-term uptrend continuing.",
        ],
    },

    # ------------------------------------------------------------------ Bollinger reversion (built 2026-12-02)
    "bollinger_reversion": {
        "source": SOURCE + " Built on 2 Dec 2026 from mean-reversion research; tested the same way.",
        "tf": {
            "M1": {"rating": "avoid", "params": {"trend_ema": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "Loses or breaks even. Spread is too large for 1-minute band fades.",
                   "evidence": "XAUUSD best: trend 200 wide, PF 1.03 (329 trades); others PF 0.84–0.93. EURUSD: PF 0.23–0.67."},
            "M5": {"rating": "weak", "params": {}, **WIDE, "close_on_opposite": True,
                   "summary": "Slightly positive on gold with wide stops, but drawdowns are large.",
                   "evidence": "XAUUSD default wide: PF 1.06 (1,138 trades, 50% wins). EURUSD: PF 0.59–0.90."},
            "M15": {"rating": "weak", "params": {"trend_ema": 200}, **WIDE, "close_on_opposite": True,
                    "summary": "About break-even; only the trend-filtered version is positive.",
                    "evidence": "XAUUSD trend 200 wide: PF 1.08 (204 trades). EURUSD: PF 0.55–0.93."},
            "M30": {"rating": "ok", "params": {"adx_max": 20}, **WIDE, "close_on_opposite": True,
                    "summary": "The stricter ADX < 20 range filter makes it profitable on gold. That supports the research on regime filters.",
                    "evidence": "XAUUSD ADX 20 wide: PF 1.17, 50% wins (194 trades). EURUSD ADX 20: PF 1.00."},
            "H1": {"rating": "good", "params": {"trend_ema": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "Good on gold with the 200-EMA trend filter (buy lower-band dips in uptrends) and wide stops.",
                   "details": ["Without a filter it loses (PF 0.86–0.95). EURUSD: PF 0.58–0.94."],
                   "evidence": "XAUUSD trend 200 wide: PF 1.48 (99 trades, 3.4 years)."},
            "H4": {"rating": "ok", "params": {"trend_ema": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "Strong on gold with the trend filter, but only ~6 trades a year. On EURUSD the default settings worked.",
                   "evidence": "XAUUSD trend 200 wide: PF 2.38 (31 trades, 5 years). EURUSD default wide: PF 1.16 (214 trades)."},
            "D1": {"rating": "weak", "params": {"trend_ema": 200}, **WIDE, "close_on_opposite": True,
                   "summary": "Too few signals to rely on.", "evidence": "XAUUSD: 15 trades in 11 years, PF 1.11. EURUSD: PF 1.18 (27 trades)."},
        },
        "improvements": [
            "Always use a regime filter: the trend EMA 200 (H1–H4) or ADX < 20 (M30). Unfiltered band fades lost on almost every test.",
            "EURUSD H4 is the one EURUSD setup in this whole study that was positive with default settings (PF 1.16, 214 trades).",
        ],
    },
}
