"""Catalog of improvement ideas. Each idea is an *actionable* change (strategy params, bot rules, stops,
timeframe) that the advisor can backtest against a bot's current settings and that can be applied
with one click. Sources: our own backtests (app/strategies/advice.py) and industry / practitioner
material found online (refs). Nothing is applied automatically.

change kinds:
  params    : merged into the bot's strategy params
  bot       : bot settings (trade_hours, max_hold_bars, breakeven_r, max_positions, close_on_opposite, ...)
  stops_atr : SL / TP / trailing sized from the current ATR of the bot's timeframe {sl, tp, trail, act}
  timeframe : move the bot to another timeframe (stops re-sized from that timeframe's ATR)
"""

REFS = {
    "turtle": {"title": "Donchian channel (Wikipedia)", "url": "https://en.wikipedia.org/wiki/Donchian_channel"},
    "donchian_qs": {"title": "Donchian breakout strategy (Quantified Strategies)",
                    "url": "https://quantifiedstrategies.substack.com/p/donchian-breakout-strategy"},
    "donchian_gold": {"title": "Donchian Trend Engine: gold vs EURUSD tests (MQL5 blog)",
                      "url": "https://www.mql5.com/en/blogs/post/773712"},
    "tharp_mr": {"title": "Van Tharp et al., Mechanical Trading Systems: mean reversion with ADX filter",
                 "url": "https://www.oreilly.com/library/view/mechanical-trading-systems/9780471730972/chapter04-sec007.html"},
    "tharp_adx": {"title": "Mechanical Trading Systems: DMI with ADX (ADX filter can hurt, test it)",
                  "url": "https://www.oreilly.com/library/view/mechanical-trading-systems/9780471730972/chapter03-sec012.html"},
    "mr_guide": {"title": "Mean reversion backtesting guide: regime filters (Backtrex)",
                 "url": "https://backtrex.com/en/blog/mean-reversion-strategy-backtesting-guide"},
    "whipsaw": {"title": "Reduce whipsaws with a simple filter (StockCharts)",
                "url": "https://articles.stockcharts.com/article/articles-chartwatchers-2022-02-reduce-whipsaws-and-improve-pe-590/"},
    "london_bo": {"title": "London breakout strategy: breakeven & targets (DailyForex)",
                  "url": "https://www.dailyforex.com/forex-articles/london-breakout-strategy/210474"},
    "time_stop": {"title": "London range breakout with a time stop (TradingView idea)",
                  "url": "https://in.tradingview.com/chart/EURAUD/O8s3VFzb-EURAUD-15M-BIG-BEN-BREAKOUT-TRADING-STRATEGY"},
    "orb": {"title": "Opening range breakout (FOREX.com academy)",
            "url": "https://www.forex.com/ie/trading-academy/courses/advanced-trading-strategies/open-range-breakout/"},
    "own": {"title": "Our backtests on Vantage history (Timeframe tips)", "url": "/strategies"},
}

GENERIC = [
    {"id": "atr_stops", "title": "Size SL / TP / trailing from ATR",
     "why": "Fixed pip stops are too tight on volatile days and too wide on quiet ones. 1.5× ATR SL, 3× ATR TP and a "
            "1.5× ATR trail scale with the market. This is the stop plan behind the Good ratings in Timeframe tips.",
     "source": "backtest", "refs": ["own", "turtle"],
     "change": {"stops_atr": {"sl": 1.5, "tp": 3.0, "trail": 1.5, "act": 1.0}}},
    {"id": "atr_stops_wide", "title": "Wide ATR stops (SL 3× / TP 6×, no trailing)",
     "why": "Slow trend systems need room. The wide plan won on many M30–H4 tests and on gold breakouts.",
     "source": "backtest", "refs": ["own"],
     "change": {"stops_atr": {"sl": 3.0, "tp": 6.0, "trail": None}}},
    {"id": "hours_ldn_ny", "title": "Only enter during London + New York (07:00–20:00 UTC)",
     "why": "Most forex and gold volume is in the London/NY sessions. Asian-session signals are thinner and reverse more.",
     "source": "research", "refs": ["london_bo", "orb"], "change": {"bot": {"trade_hours": "07:00-20:00"}}},
    {"id": "time_stop", "title": "Time stop: close after 20 candles",
     "why": "If a trade hasn't worked after a while, the reason for entering is usually gone. Practitioner breakout "
            "systems use time stops instead of waiting for the SL.",
     "source": "research", "refs": ["time_stop"], "change": {"bot": {"max_hold_bars": 20}}},
    {"id": "breakeven_1r", "title": "Move SL to break-even at +1R",
     "why": "Once the trade has gained as much as it risked, lock the entry so a winner can't turn into a full loss.",
     "source": "research", "refs": ["london_bo"], "change": {"bot": {"breakeven_r": 1.0}}},
]

BY_STRATEGY = {
    "sma_cross": [
        {"id": "sma_trend200", "title": "Trend filter: trade crosses only in the 200-EMA direction",
         "why": "Filters counter-trend crosses, which are most of the whipsaws.", "source": "research",
         "refs": ["whipsaw"], "change": {"params": {"trend_ema": 200}}},
        {"id": "sma_adx20", "title": "ADX filter: only trade when ADX ≥ 20",
         "why": "Widely recommended against sideways whipsaws, but the evidence is mixed (it hurt in Tharp's DMI tests), "
                "so the advisor only suggests it when your backtest improves.",
         "source": "research", "refs": ["tharp_adx"], "change": {"params": {"adx_min": 20}}},
        {"id": "sma_50_200", "title": "Slower pair 50/200",
         "why": "The best intraday pair in our gold backtests (M30 PF 1.67, H1 PF 1.35).", "source": "backtest",
         "refs": ["own"], "change": {"params": {"fast": 50, "slow": 200}}},
        {"id": "sma_to_h1", "title": "Move to H1", "why": "Crossovers lose on M1–M5 (spread + noise); every pair was profitable on gold H1.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H1", "stops_atr": {"sl": 1.5, "tp": 3.0, "trail": 1.5, "act": 1.0}}},
    ],
    "ema_cross_trend": [
        {"id": "ect_to_h4", "title": "Move to H4 with SL 2× / TP 4× ATR and no ADX filter",
         "why": "The best timeframe in our backtests: gold PF 1.56 (306 trades since 2007), EURUSD PF 1.35. Below H1 "
                "the spread and noise cut it to break-even or worse.",
         "source": "backtest", "refs": ["own"],
         "change": {"timeframe": "H4", "params": {"adx_min": 0}, "stops_atr": {"sl": 2.0, "tp": 4.0, "trail": None}}},
        {"id": "ect_stops_15_45", "title": "ATR stops: SL 1.5× ATR, TP 4.5× ATR",
         "why": "The strategy wins only 25–40% of trades, so it needs a target about 3× the stop. SL below 1× ATR was "
                "hit by normal noise and lost on almost every timeframe.",
         "source": "backtest", "refs": ["own"], "change": {"stops_atr": {"sl": 1.5, "tp": 4.5, "trail": None}}},
        {"id": "ect_adx25", "title": "Stricter trend filter: ADX ≥ 25 (H1 and below)",
         "why": "On gold H1 it turned the defaults (losing) into PF 1.26. On H4/D1 leave ADX off: it removes good trends there.",
         "source": "backtest", "refs": ["own", "tharp_adx"], "change": {"params": {"adx_min": 25}}},
        {"id": "ect_12_26", "title": "Slower pair 12/26 (MACD lengths)",
         "why": "Fewer, cleaner crosses: the best D1 setting on both symbols (gold PF 1.97, EURUSD PF 1.52).",
         "source": "backtest", "refs": ["own"], "change": {"params": {"fast": 12, "slow": 26}}},
    ],
    "bb_breakout": [
        {"id": "bbb_to_h4", "title": "Move to H4",
         "why": "The best timeframe in our backtests with the defaults: gold PF 1.44 (204 trades since 2007), EURUSD PF 1.32. "
                "Below H4 it is about break-even on gold and loses on EURUSD.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H4"}},
        {"id": "bbb_wide_trend", "title": "2.5 standard deviation bands with the 200 EMA trend filter",
         "why": "Across all timeframes both cut false breakouts: average PF 1.14 with 2.5 bands vs 1.07 with 2.0, and 1.12 "
                "with the trend filter vs 1.08 without.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"std": 2.5, "trend_ema": 200}}},
        {"id": "bbb_squeeze", "title": "Require a Squeeze before the breakout",
         "why": "Bollinger's volatility-breakout rule: breakouts after the narrowest bands in months are the ones that "
                "run. Average PF 1.13 with the Squeeze vs 1.08 without.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"squeeze_pct": 20, "squeeze_within": 10}}},
        {"id": "bbb_volume", "title": "Confirm the breakout with volume (vol_mult 1.5)",
         "why": "Bollinger recommends a volume confirmation against head-fakes. Not tested here (MT5 tick volume only): "
                "backtest it on your bot before using it.",
         "source": "research", "refs": [], "change": {"params": {"vol_mult": 1.5}}},
    ],
    "turtle": [
        {"id": "tur_d1_s2", "title": "Move to D1 with System 2 (55 / 20)",
         "why": "The Turtles' own timeframe and the best results in our backtests: gold PF 1.96 (77 trades since 2007), "
                "EURUSD PF 1.41, BTCUSD PF 4.48 (39 trades). Below H4 it was break-even or worse.",
         "source": "backtest", "refs": ["own"],
         "change": {"timeframe": "D1", "params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}}},
        {"id": "tur_s2", "title": "System 2: 55-candle entry, 20-candle exit, no filter",
         "why": "Fewer, longer trends. Best on D1 for every symbol and on H4 for EURUSD and BTCUSD; on gold H4 keep System 1.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"entry_len": 55, "exit_len": 20, "skip_after_win": False}}},
        {"id": "tur_h4_s1", "title": "Move to H4 with the classic System 1 (20 / 10 with the filter)",
         "why": "Profitable on both gold (PF 1.20, 409 trades) and EURUSD (PF 1.19, 1,338 trades), with many more trades than D1.",
         "source": "backtest", "refs": ["own"],
         "change": {"timeframe": "H4", "params": {"entry_len": 20, "exit_len": 10, "skip_after_win": True}}},
    ],
    "rsi_reversion": [
        {"id": "rsi_h1", "title": "Move to H1",
         "why": "The timeframe that worked on both symbols with the defaults: EURUSD PF 1.36 (252 trades), gold PF 1.15. "
                "Below M30 the spread eats most of the edge.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H1"}},
        {"id": "rsi_14", "title": "Classic RSI(14) 30 / 70, exit at RSI 50",
         "why": "On forex and gold it beat Connors' RSI(2): RSI(2) trades 10–20× more often and only broke even after the spread.",
         "source": "backtest", "refs": ["own"],
         "change": {"params": {"rsi_len": 14, "oversold": 30, "overbought": 70, "exit_ma": 0, "exit_rsi": 50}}},
        {"id": "rsi_2_strict", "title": "RSI(2) with strict 5 / 95 levels (BTCUSD)",
         "why": "The best BTCUSD setting: H4 PF 1.31 on 361 trades, M15 PF 1.20 on 2,090 trades.",
         "source": "backtest", "refs": ["own"],
         "change": {"params": {"rsi_len": 2, "oversold": 5, "overbought": 95, "exit_ma": 5, "exit_rsi": 0}}},
        {"id": "rsi_trend", "title": "Keep the 200 SMA trend filter on",
         "why": "Without it RSI(2) lost on every symbol and timeframe tested: buying dips in a down-trend is the classic way "
                "mean reversion blows up.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"trend_len": 200}}},
    ],
    "vwap_bot": [
        {"id": "vwap_gold_h1", "title": "Pullback mode on H1",
         "why": "The only clearly profitable setting on gold: PF 1.13 on 2,148 trades since 2007. Lower timeframes broke "
                "even or lost after the spread.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H1", "params": {"mode": "pullback", "band_mult": 2.0}}},
        {"id": "vwap_btc_m5", "title": "BTCUSD: reversion mode, 2.5σ bands, M5",
         "why": "PF 1.14 on 1,398 trades over a year with a 1 × ATR stop (set SL × ATR to 1): fading big stretches back to VWAP.",
         "source": "backtest", "refs": ["own"],
         "change": {"timeframe": "M5", "params": {"mode": "reversion", "band_mult": 2.5}}},
        {"id": "vwap_midnight", "title": "Keep the session at midnight UTC (session_hour 0)",
         "why": "London (07:00) and New York (13:00) anchored sessions made results worse on all three symbols.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"session_hour": 0}}},
    ],
    "supertrend_adx": [
        {"id": "sta_h4", "title": "Move to H4",
         "why": "The best timeframe in our backtests: gold PF 1.37 (323 trades since 2007), BTCUSD PF 1.29, EURUSD PF 1.09. "
                "Below M30 it lost on every symbol.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H4"}},
        {"id": "sta_adx20", "title": "ADX threshold 20 instead of 25",
         "why": "ADX ≥ 25 waited too long and missed the start of trends: gold H4 PF 1.13 vs 1.37, gold H1 0.88 vs 1.12.",
         "source": "backtest", "refs": ["own", "tharp_adx"], "change": {"params": {"adx_min": 20}}},
        {"id": "sta_mult4", "title": "Wider Supertrend (multiplier 4)",
         "why": "Fewer whipsaws on BTCUSD: H1 PF 1.25 with multiplier 4 and break-even, vs about 1.0 with 3.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"st_mult": 4.0}}},
    ],
    "macd_momentum": [
        {"id": "macd_run", "title": "Let trades run: no exit on the opposite MACD cross",
         "why": "The textbook cross exit cut the winners short: gold H4 PF 1.04 → 2.89, EURUSD H4 1.15 → 1.43, BTCUSD H4 "
                "1.34 → 3.01 without it (with break-even at +1R).",
         "source": "backtest", "refs": ["own"], "change": {"params": {"exit_on_cross": False}}},
        {"id": "macd_h4", "title": "Move to H4",
         "why": "The best timeframe on all three symbols in our backtests. Below M15 it lost on EURUSD and broke even on gold.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H4"}},
        {"id": "macd_nozf_h1", "title": "Gold H1: take every signal-line cross (no zero filter)",
         "why": "PF 1.23 on 2,130 trades since 2007, vs 1.08 with the zero-line filter.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H1", "params": {"zero_filter": False, "exit_on_cross": True}}},
    ],    "orb": [
        {"id": "orb_gold_m5", "title": "Gold: 08:00 UTC open, 30-minute range on M5",
         "why": "The best ORB result in our backtests: PF 1.25 on 353 trades over 1.4 years (M15: PF 1.16 over 4 years).",
         "source": "backtest", "refs": ["own"],
         "change": {"timeframe": "M5", "params": {"open_hour": 8, "open_minute": 0, "range_minutes": 30, "max_range_mult": 0}}},
        {"id": "orb_eur_london", "title": "EURUSD: 07:00 UTC open with a 15-minute range",
         "why": "The only EURUSD setting that made money: PF 1.16 on M5, 1.15 on M15 (978 trades).",
         "source": "backtest", "refs": ["own"],
         "change": {"params": {"open_hour": 7, "open_minute": 0, "range_minutes": 15, "max_range_mult": 0}}},
        {"id": "orb_nofilter", "title": "Turn the range-width filter off",
         "why": "Skipping wide-range days removed the best breakouts: gold M5 PF 1.25 → 0.98 with the filter at 2×.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"max_range_mult": 0}}},
    ],
    "piptrix": [
        {"id": "pip_gold_m30", "title": "Gold: run PIPTrix on M30",
         "why": "Its best gold result: PF 1.76 on 59 trades over 8.7 years with break-even at +1R (M15 defaults lost, PF 0.70).",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "M30", "params": {}}},
        {"id": "pip_touch", "title": "Enter on the first touch of the gap (confirm = touch)",
         "why": "On gold M15 and H1 the 'close in the trade's direction' rule skipped good entries: PF 0.70 → 1.09 (M15), 0.64 → 1.32 (H1).",
         "source": "backtest", "refs": ["own"], "change": {"params": {"confirm": "touch"}}},
        {"id": "pip_rr3", "title": "Take profit at 3R instead of the next liquidity",
         "why": "For EURUSD and BTCUSD on M5 / M15 a fixed 3R target did better: EURUSD M15 PF 1.26 → 1.93, BTCUSD M15 PF 1.50 with break-even.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"tp_mode": "rr", "rr": 3.0}}},
    ],
    "grid": [
        {"id": "grid_gold_h4", "title": "Gold H4 without the ADX filter",
         "why": "The only profitable grid in our backtests: PF 1.20 on 2,008 trades since 2007 with 3 positions; every "
                "timeframe below H4 lost money.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H4", "params": {"adx_max": 0}}},
        {"id": "grid_fewer", "title": "Fewer grid levels open at once",
         "why": "More open positions multiplied the losses when a range broke: gold H4 with ADX < 25 went from PF 1.06 "
                "with 1 position to 0.99 with 5.",
         "source": "backtest", "refs": ["own"], "change": {"bot": {"max_positions": 1}}},
    ],
    "martingale": [
        {"id": "mg_mult15", "title": "Don't double: multiplier 1.5",
         "why": "On BTCUSD M15 doubling lowered the profit factor (1.16 → 1.07) and raised the worst basket from −$89 to −$148.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"multiplier": 1.5}}},
        {"id": "mg_btc_m15", "title": "BTCUSD: run it on M15",
         "why": "The only timeframe where the defaults made money on BTCUSD (PF 1.16 on 1,613 baskets); M30 lost on every setting.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "M15"}},
        {"id": "mg_lvl3", "title": "Fewer levels: 3",
         "why": "A smaller worst case: on BTCUSD H4 three levels cut the worst basket to −$90 and did best there (PF 1.17).",
         "source": "backtest", "refs": ["own"], "change": {"params": {"max_levels": 3}}},
    ],
    "atr_breakout": [
        {"id": "atrb_h4", "title": "Move to H4",
         "why": "Profitable on all three symbols in our backtests: gold PF 1.52, EURUSD 1.40, BTCUSD 1.88. Below M30 it lost.",
         "source": "backtest", "refs": ["own"], "change": {"timeframe": "H4"}},
        {"id": "atrb_k25", "title": "Wider channel: 2.5 × ATR",
         "why": "Fewer false breakouts: gold H1 PF 0.99 → 1.15, EURUSD H4 1.28 → 1.40.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"k": 2.5}}},
        {"id": "atrb_run", "title": "Let trades run past the EMA (no middle-line exit)",
         "why": "With break-even at +1R this worked best on D1 (gold PF 3.16, EURUSD 1.96) and BTCUSD H4 (PF 1.88).",
         "source": "backtest", "refs": ["own"], "change": {"params": {"exit_mid": False}, "bot": {"breakeven_r": 1.0}}},
    ],
}

# Research notes recorded in the recommendations log (source = research). Add new entries when
# new sources are studied; the advisor seeds each one once (by id).
RESEARCH_LOG = [
    {"id": "research-2026-12-02-adx", "date": "2026-12-02", "strategy": "sma_cross",
     "title": "Research: ADX filters on MA crossovers are not proven",
     "detail": "ADX is widely promoted as a whipsaw filter, but no rigorous study confirms it improves MA crossovers, and "
               "Tharp's DMI test found the ADX filter made results worse. A price-distance or trend filter did better "
               "(StockCharts). The ADX idea is therefore only recommended when the advisor's backtest on your bot "
               "shows a real improvement.",
     "refs": ["tharp_adx", "whipsaw"]},
]


def ideas_for(strategy: str) -> list[dict]:
    out = []
    for i in BY_STRATEGY.get(strategy, []) + GENERIC:
        out.append({**i, "refs": [REFS[r] for r in i.get("refs", []) if r in REFS],
                    "generic": i in GENERIC})
    return out


def get_idea(strategy: str, idea_id: str) -> dict | None:
    return next((i for i in ideas_for(strategy) if i["id"] == idea_id), None)
