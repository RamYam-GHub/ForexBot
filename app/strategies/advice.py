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
    # ------------------------------------------------------------------ EMA cross trend
    "ema_cross_trend": {
        "source": ("From backtests on Vantage MT5 history run on 19 Dec 2026: XAUUSD and EURUSD, spread 28 / 1 pips, "
                   "0.01 lot, close-on-opposite = Yes. Tested EMA 9/21, 12/26 and 20/50, ADX filter off / 20 / 25, and "
                   "stops of 0.75, 1, 1.5 and 2 × ATR(14) with TP at 2× or 3× the stop. The suggested SL / TP below are "
                   "the best stop for each timeframe, in ATR (Apply to the form converts them to pips). History: "
                   "M1 ≈ 3 months, M5 ≈ 1.4 years, M15 ≈ 4 years, M30 ≈ 8 years, H1–D1 back to 2007 on gold. Ratings: "
                   "Good = profit factor ≥ 1.25 over a decent sample · OK = 1.1–1.25 · Weak = about break-even · "
                   "Avoid = lost money. Past results do not guarantee future ones."),
        "tf": {
            "M1": {"rating": "avoid", "params": {"fast": 20, "slow": 50, "adx_min": 25}, "sl_atr": 1.5, "tp_atr": 4.5, "trail_atr": None, "close_on_opposite": True,
                   "summary": "Loses with the defaults; only the slowest setting scraped a small profit over 3 months of data.",
                   "details": ["Defaults (9/21, ADX 20) lose at every stop size (PF 0.79–1.02). Tight stops (≤ 1 × ATR) lose most.",
                               "EURUSD lost on every setting (PF 0.21–0.61). Use H4 instead."],
                   "evidence": "XAUUSD best 20/50 ADX 25, SL 1.5 × ATR, TP 4.5 × ATR: PF 1.12 (252 trades, 3 months). EURUSD: PF < 0.62."},
            "M5": {"rating": "ok", "params": {"fast": 9, "slow": 21, "adx_min": 20}, "sl_atr": 1.5, "tp_atr": 4.5, "trail_atr": None, "close_on_opposite": True,
                   "summary": "Works on gold with an SL of 1.5 × ATR and a TP three times that. Not for EURUSD.",
                   "details": ["9/21, ADX 20, SL 1.5 × ATR, TP 4.5 × ATR: PF 1.18 on 776 trades, 26% wins.",
                               "With SL 1 × ATR / TP 3 × ATR: PF 1.08–1.12. Only 1.4 years of M5 history."],
                   "evidence": "XAUUSD PF 1.04–1.18 across stops (1.4 years). EURUSD: PF 0.49–0.84 (avoid)."},
            "M15": {"rating": "weak", "params": {"fast": 20, "slow": 50, "adx_min": 20}, "sl_atr": 2.0, "tp_atr": 4.0, "trail_atr": None, "close_on_opposite": True,
                    "summary": "About break-even at best, and only with a wide stop. The defaults lose over 4 years.",
                    "details": ["Best: 20/50, ADX 20, SL 2 × ATR, TP 4 × ATR: PF 1.05 on 538 trades.",
                                "EURUSD lost on every setting (best PF 0.91)."],
                    "evidence": "XAUUSD PF 0.71–1.05 across stops (4.2 years). EURUSD: PF 0.66–0.91."},
            "M30": {"rating": "avoid", "params": {"fast": 20, "slow": 50, "adx_min": 0}, "sl_atr": 2.0, "tp_atr": 4.0, "trail_atr": None, "close_on_opposite": True,
                    "summary": "No setting made money over 8 years on gold, at any stop size. Move to H4.",
                    "details": ["Best: 20/50, no ADX, SL 2 × ATR, TP 4 × ATR: PF 0.99 on 1,178 trades.",
                                "EURUSD at best broke even (PF 1.00)."],
                    "evidence": "XAUUSD PF 0.68–0.99 (8.7 years). EURUSD: PF 0.74–1.00."},
            "H1": {"rating": "ok", "params": {"fast": 9, "slow": 21, "adx_min": 25}, "sl_atr": 1.5, "tp_atr": 4.5, "trail_atr": None, "close_on_opposite": True,
                   "summary": "Works on gold with a stricter ADX 25 filter, SL 1.5 × ATR and TP 4.5 × ATR.",
                   "details": ["9/21, ADX 25, SL 1.5 × ATR, TP 4.5 × ATR: PF 1.26 on 203 trades (about 10 a year), 32% wins.",
                               "Tighter stops do worse here (PF 1.07 at 1 × ATR). The defaults (ADX 20) lose.",
                               "EURUSD about break-even on every setting (best PF 1.08)."],
                   "evidence": "XAUUSD best 9/21 ADX 25: PF 1.26 (203 trades, since 2007). EURUSD: best PF 1.08."},
            "H4": {"rating": "good", "params": {"fast": 9, "slow": 21, "adx_min": 0}, "sl_atr": 2.0, "tp_atr": 4.0, "trail_atr": None, "close_on_opposite": True,
                   "summary": "Best timeframe: profitable on both symbols with most settings and stop sizes.",
                   "details": ["Gold 9/21, no ADX filter, SL 2 × ATR, TP 4 × ATR: PF 1.56 on 306 trades, 38% wins.",
                               "With a tighter SL 1 × ATR / TP 3 × ATR (12/26): PF 1.32. On H4 the ADX filter isn't needed.",
                               "EURUSD: 20/50, ADX 20, SL 2 × ATR, TP 4 × ATR: PF 1.35 on 316 trades."],
                   "evidence": "XAUUSD PF up to 1.56 (since 2007); 1 × ATR stops: 1.10–1.32. EURUSD: PF up to 1.35."},
            "D1": {"rating": "good", "params": {"fast": 12, "slow": 26, "adx_min": 0}, "sl_atr": 1.5, "tp_atr": 4.5, "trail_atr": None, "close_on_opposite": True,
                   "summary": "Highest profit factor, on both symbols, but only 4–7 trades a year.",
                   "details": ["Gold 12/26, no ADX, SL 1.5 × ATR, TP 4.5 × ATR: PF 1.97 on 76 trades. EURUSD same: PF 1.52 on 139 trades.",
                               "Tight stops hurt on daily candles (PF 1.05–1.18 at 1 × ATR)."],
                   "evidence": "XAUUSD 12/26 no ADX: PF 1.97 (76 trades, since 2007). EURUSD: PF 1.52 (139 trades)."},
        },
        "improvements": [
            "Biggest gain: run it on H4 or D1. Below H1 the spread and noise cut the edge to break-even or worse.",
            "Use stops from ATR, not fixed pips: SL 1.5–2 × ATR with the TP 2–3 times the SL. Below 1 × ATR the SL is hit by normal noise.",
            "On H1 and below keep the ADX filter on (25 on H1); on H4 and D1 switch it off (adx_min = 0).",
            "It works far better on XAUUSD than on EURUSD below H4. Use EURUSD only on H4/D1.",
        ],
    },
    "bb_breakout": {
        "source": ("From backtests on Vantage MT5 history run on 19 Dec 2026: XAUUSD and EURUSD, spread 28 / 1 pips, "
                   "0.01 lot, close-on-opposite = Yes. Tested bands 20 / 2.0 and 20 / 2.5, Squeeze filter on (lowest 20 % "
                   "of 120 candles) / off, 200 EMA trend filter on / off, and ATR stops: SL 1.5 × ATR with TP 2R or 3R plus "
                   "break-even at +1R and a 1 × ATR trailing stop from +1.5R, or SL 2 × ATR / TP 3R without trailing. "
                   "History: M1 ≈ 3 months, M5 ≈ 1.4 years, M15 ≈ 4 years, M30 ≈ 8 years, H1–D1 back to 2007 on gold. "
                   "Ratings: Good = profit factor ≥ 1.25 over a decent sample · OK = 1.1–1.25 · Weak = about break-even · "
                   "Avoid = lost money. Past results do not guarantee future ones."),
        "tf": {
            "M1": {"rating": "avoid", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "Loses: on M1 most band breaks are noise and the spread takes what is left.",
                   "details": ["Defaults: XAUUSD PF 0.95 on 972 trades (3 months). EURUSD PF 0.35.",
                               "No tested setting made a real profit. Use H4 or D1."],
                   "evidence": "XAUUSD PF 0.92–1.06, EURUSD PF 0.35–0.58 across all 24 settings."},
            "M5": {"rating": "weak", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "Small edge on gold only, about break-even after costs. Not for EURUSD.",
                   "details": ["Defaults: XAUUSD PF 1.08 on 1,086 trades (1.4 years), 42% wins.",
                               "EURUSD lost on every setting (PF 0.54–0.78)."],
                   "evidence": "XAUUSD PF 0.98–1.10; EURUSD PF < 0.8."},
            "M15": {"rating": "ok", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                    "summary": "Modest profit on gold with the defaults over 4 years. EURUSD loses.",
                    "details": ["Defaults: XAUUSD PF 1.13 on 1,231 trades, 42% wins.",
                                "Wider bands (2.5) and the trend filter both helped; without them PF 1.05."],
                    "evidence": "XAUUSD PF 1.05–1.13 (4.2 years). EURUSD PF 0.72–0.85."},
            "M30": {"rating": "weak", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                    "summary": "About break-even over 8 years on gold; EURUSD loses.",
                    "details": ["Defaults: XAUUSD PF 1.04 on 1,359 trades, with deep drawdowns.",
                                "Best tested: PF 1.06. Move to H4."],
                    "evidence": "XAUUSD PF 1.01–1.06. EURUSD PF 0.77–0.94."},
            "H1": {"rating": "weak", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "Break-even over 19 years on gold and 16 on EURUSD. Use H4 or D1.",
                   "details": ["Defaults: XAUUSD PF 1.03 on 778 trades; EURUSD PF 0.99 on 1,566.",
                               "Best tested on gold: PF 1.09 (no Squeeze filter, SL 2 × ATR, no trailing)."],
                   "evidence": "XAUUSD PF 0.98–1.09; EURUSD PF 0.91–1.02."},
            "H4": {"rating": "good", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "Works on both symbols: the Squeeze breakouts have room to run and the trailing stop keeps the gains.",
                   "details": ["Defaults: XAUUSD PF 1.44 on 204 trades since 2007, 47% wins.",
                               "EURUSD PF 1.32 on 583 trades, 49% wins.",
                               "Bands at 2.5 and the 200 EMA filter each added profit; 2.0 bands without filters: PF 1.05–1.11."],
                   "evidence": "XAUUSD PF 1.05–1.49, EURUSD PF 1.11–1.32 across settings; best with 2.5 bands + 200 EMA."},
            "D1": {"rating": "good", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "The strongest results, but only 3–4 trades a year.",
                   "details": ["Defaults: XAUUSD PF 2.47 on 58 trades since 2007, 57% wins.",
                               "EURUSD PF 1.43 on 83 trades, 53% wins.",
                               "Small samples: treat the exact numbers with caution."],
                   "evidence": "XAUUSD PF 1.92–2.75; EURUSD PF 1.10–1.56."},
        },
        "improvements": [
            "Biggest gain: run it on H4 or D1. Below H4 most band breaks are noise, and EURUSD loses there.",
            "Use 2.5 standard deviation bands and the 200 EMA trend filter (the defaults): both cut false breakouts.",
            "Keep the ATR stops with break-even and trailing: breakouts win about half the time, so the winners must run.",
            "If head-fakes still hurt, require volume (vol_mult 1.5) or a tighter Squeeze (squeeze_pct 10).",
        ],
        "by_symbol": {
            "BTCUSD": {
                "source": ("BTCUSD tips from backtests on Vantage MT5 history run on 20 Dec 2026: spread $17 (1,705 pips), "
                           "0.01 lot, close-on-opposite = Yes; the same 24 settings as the general tips (bands 20 / 2.0 or 2.5, "
                           "Squeeze on / off, 200 EMA on / off, three ATR stop sets). History: M1 ≈ 2 months, M5 ≈ 1 year, "
                           "M15 ≈ 3 years, M30 ≈ 6 years, H1–D1 back to 2018. Ratings: Good = profit factor ≥ 1.25 over a "
                           "decent sample · OK = 1.1–1.25 · Weak = about break-even · Avoid = lost money. Past results do "
                           "not guarantee future ones."),
                "tf": {
                    "M1": {"rating": "avoid", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                           "summary": "Loses on every setting: the $17 spread is too large for M1 breakouts.",
                           "details": ["Defaults: PF 0.64 on 1,175 trades (2 months), 28% wins.",
                                       "Best tested: PF 0.86. Use H1 or H4."],
                           "evidence": "PF 0.61–0.86 across all 24 settings."},
                    "M5": {"rating": "avoid", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                           "summary": "Loses on every setting over a year of M5 history.",
                           "details": ["Defaults: PF 0.84 on 1,180 trades.", "Best tested: PF 0.96."],
                           "evidence": "PF 0.81–0.96 across all settings."},
                    "M15": {"rating": "weak", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 2, "rr": 3, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                            "summary": "About break-even over 3 years; only a wide stop without trailing scraped a small profit.",
                            "details": ["Defaults: PF 0.99 on 1,231 trades.",
                                        "Best: SL 2 × ATR, TP 3R, no trailing: PF 1.06 on 1,056 trades, 26% wins."],
                            "evidence": "PF 0.88–1.06 (2.9 years)."},
                    "M30": {"rating": "weak", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 2, "rr": 3, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                            "summary": "About break-even over 6 years.",
                            "details": ["Defaults: PF 1.02 on 1,291 trades.",
                                        "Best: SL 2 × ATR, TP 3R, no trailing: PF 1.08 on 1,082 trades."],
                            "evidence": "PF 0.93–1.08 (6.2 years)."},
                    "H1": {"rating": "ok", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 200}, "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                           "summary": "Profitable with the defaults over 9 years: steady, with many trades.",
                           "details": ["Defaults: PF 1.23 on 906 trades since 2018, 43% wins.",
                                       "Without the Squeeze filter: PF 1.25 on 1,475 trades, but a deeper drawdown.",
                                       "The 2.5 bands and the 200 EMA filter matter here: 2.0 bands without filters PF ≈ 1.0."],
                           "evidence": "PF 0.99–1.25 across settings; every top setting used 2.5 bands + 200 EMA + trailing."},
                    "H4": {"rating": "good", "params": {"period": 20, "std": 2.5, "squeeze_pct": 20, "trend_ema": 0},
                           "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                           "summary": "The best BTCUSD timeframe. Here the trend filter isn't needed: the Squeeze does the filtering.",
                           "details": ["Squeeze, no trend filter, default ATR stops: PF 1.34 on 304 trades since 2018, 47% wins, "
                                       "with the smallest drawdown of all settings.",
                                       "With the 200 EMA filter: also PF 1.34, but only 222 trades and a deeper drawdown.",
                                       "Without the Squeeze the results drop to PF 0.81–1.2."],
                           "evidence": "PF 0.81–1.34 across settings; the Squeeze + 2.5 bands + trailing were in every top result."},
                    "D1": {"rating": "ok", "params": {"period": 20, "std": 2.5, "squeeze_pct": 0, "trend_ema": 200},
                           "atr_stops": {"sl_atr": 1.5, "rr": 3, "trail_atr": 1, "trail_start_r": 1.5, "breakeven_r": 1}, "close_on_opposite": True,
                           "summary": "Big winners but very few trades (about 5 a year); turn the Squeeze filter off on D1.",
                           "details": ["Defaults (with Squeeze): PF 0.95 on only 26 trades.",
                                       "Without the Squeeze: PF 1.83 on 47 trades, 53% wins (SL 2 × ATR without trailing: PF 2.36 on 38).",
                                       "Small samples: treat the exact numbers with caution."],
                           "evidence": "PF 0.60–2.36; 26–55 trades per setting over 9 years."},
                },
            },
        },
    },
    "turtle": {
        "source": ("From backtests on Vantage MT5 history run on 20 Dec 2026: XAUUSD and EURUSD, spread 28 / 1 pips, 0.01 lot, close-on-opposite = Yes. Tested System 1 (20 / 10 with the skip-after-a-winner filter), System 1 without the filter, and System 2 (55 / 20), each with the 2 N stop (SL 2 × ATR(20), no TP), 2 N plus break-even at +1R, and 2 N with a 4R take profit. History: M1 ≈ 3 months, M5 ≈ 1.4 years, M15 ≈ 4 years, M30 ≈ 8 years, H1–D1 back to 2007 on gold. Ratings: Good = profit factor ≥ 1.25 over a decent sample · OK = 1.1–1.25 · Weak = about break-even · Avoid = lost money. Past results do not guarantee future ones."),
        "tf": {
            "M1": {"rating": "avoid", "params": {"entry_len": 20, "exit_len": 10, "skip_after_win": True}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "Loses on both symbols: too many false breakouts and too much spread on M1.",
                   "details": ["Every setting lost: XAUUSD PF 0.85–0.92, EURUSD PF 0.49–0.56 (3 months)."],
                   "evidence": "PF < 0.93 on all 18 settings."},
            "M5": {"rating": "avoid", "params": {"entry_len": 20, "exit_len": 10, "skip_after_win": True}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "Break-even at best on gold, clear losses on EURUSD.",
                   "details": ["XAUUSD PF 0.95–1.01, EURUSD PF 0.61–0.72 (1.4 years)."],
                   "evidence": "No setting above PF 1.01."},
            "M15": {"rating": "weak", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "A thin edge on gold only; EURUSD loses.",
                   "details": ["System 2 with the 2 N stop: XAUUSD PF 1.09 on 1,723 trades (4 years).",
                           "EURUSD lost on every setting (PF 0.72–0.84)."],
                   "evidence": "XAUUSD PF 1.00–1.09; EURUSD PF < 0.85."},
            "M30": {"rating": "weak", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "Small profit on gold with System 2; EURUSD loses.",
                   "details": ["System 2: XAUUSD PF 1.11 on 1,589 trades (8.7 years).",
                           "EURUSD PF 0.75–0.81 on every setting."],
                   "evidence": "XAUUSD PF 0.98–1.14; EURUSD PF < 0.82."},
            "H1": {"rating": "weak", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "Works on gold with System 2 and break-even, but loses on EURUSD.",
                   "details": ["System 2, 2 N stop, break-even at +1R: XAUUSD PF 1.25 on 891 trades since 2007.",
                           "EURUSD lost on every setting (PF 0.85–0.94)."],
                   "evidence": "XAUUSD PF 1.05–1.25; EURUSD PF 0.85–0.94."},
            "H4": {"rating": "ok", "params": {"entry_len": 20, "exit_len": 10, "skip_after_win": True}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "Profitable on both symbols with the classic System 1.",
                   "details": ["System 1, 2 N stop: XAUUSD PF 1.20 on 409 trades, EURUSD PF 1.19 on 1,338 trades.",
                           "System 2 helped EURUSD (PF 1.24 with break-even) but lost on gold H4 (PF 0.94–1.01)."],
                   "evidence": "XAUUSD PF 0.94–1.26; EURUSD PF 1.10–1.24."},
            "D1": {"rating": "good", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "The Turtles' own timeframe and the best results: use System 2 (55 / 20).",
                   "details": ["System 2, 2 N stop, break-even at +1R: XAUUSD PF 1.96 on 77 trades since 2007; EURUSD PF 1.41 on 166 trades.",
                           "System 1 did much worse on gold D1 (PF 0.78–1.05).",
                           "About 4–8 trades a year: be patient."],
                   "evidence": "XAUUSD PF 0.78–1.96; EURUSD PF 1.15–1.41; System 2 best on both."}
        },
        "improvements": [
            "Biggest gain: run it on D1 (the Turtles' own timeframe) with System 2 (entry_len 55, exit_len 20, skip_after_win false).",
            "On H4 keep the classic System 1 (20 / 10 with the filter); below H4 it is break-even or worse, especially on EURUSD.",
            "Don't add a take profit: the 4R target lowered most results. Break-even at +1R helped on D1 and BTCUSD.",
            "Expect 30–45 % winners and long losing streaks; size small (the 2 N stop at 0.01 lot can be large on gold and BTC).",
        ],
        "by_symbol": {
            "BTCUSD": {
                "source": ("From backtests on Vantage MT5 history run on 20 Dec 2026: BTCUSD, spread $17, 0.01 lot, close-on-opposite = Yes. Tested System 1 (20 / 10 with the skip-after-a-winner filter), System 1 without the filter, and System 2 (55 / 20), each with the 2 N stop (SL 2 × ATR(20), no TP), 2 N plus break-even at +1R, and 2 N with a 4R take profit. History: M1 ≈ 3 months, M5 ≈ 1.4 years, M15 ≈ 4 years, M30 ≈ 8 years, H1–D1 back to 2018. Ratings: Good = profit factor ≥ 1.25 over a decent sample · OK = 1.1–1.25 · Weak = about break-even · Avoid = lost money. Past results do not guarantee future ones."),
                "tf": {
                    "M1": {"rating": "avoid", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "Loses on every setting: the $17 spread is too much for M1 breakouts.",
                   "details": ["PF 0.74–0.82 (2 months)."],
                   "evidence": "PF < 0.83 on all settings."},
                    "M5": {"rating": "avoid", "params": {"entry_len": 20, "exit_len": 10, "skip_after_win": True}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "Loses on every setting.",
                   "details": ["PF 0.75–0.85 over a year."],
                   "evidence": "PF < 0.86 on all settings."},
                    "M15": {"rating": "avoid", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "Loses or breaks even on every setting.",
                   "details": ["Best: System 2, PF 0.99 on 1,688 trades (3 years)."],
                   "evidence": "PF 0.90–0.99."},
                    "M30": {"rating": "weak", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}, "close_on_opposite": True,
                   "summary": "About break-even with System 2.",
                   "details": ["System 2, 2 N stop: PF 1.06 on 1,530 trades (6 years)."],
                   "evidence": "PF 0.93–1.06."},
                    "H1": {"rating": "weak", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "A small profit with System 2 and break-even.",
                   "details": ["System 2 + break-even: PF 1.11 on 1,030 trades since 2018.",
                           "System 1: PF 1.01–1.05."],
                   "evidence": "PF 0.99–1.11."},
                    "H4": {"rating": "good", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "Works well with System 2 and break-even at +1R.",
                   "details": ["System 2, 2 N stop, break-even: PF 1.42 on 251 trades since 2018.",
                           "System 1: PF 1.18–1.19. A take profit (4R) cut the results to PF 1.05."],
                   "evidence": "PF 1.01–1.42; System 2 + break-even best."},
                    "D1": {"rating": "good", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}, "atr_stops": {"atr_period": 20, "sl_atr": 2, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": 1}, "close_on_opposite": True,
                   "summary": "Very strong but rare: about 4 trades a year.",
                   "details": ["System 2, 2 N stop, break-even: PF 4.48 on 39 trades since 2018.",
                           "System 1: PF 1.71 on 72 trades.",
                           "Small sample: treat the numbers with caution."],
                   "evidence": "PF 1.17–4.48; System 2 best."}
                },
            },
        },
    },
}
