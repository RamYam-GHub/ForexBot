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
    "rsi_reversion": [
        {"id": "rsi_trend200", "title": "Trend filter EMA 200 (buy dips in uptrends only)",
         "why": "Without it the strategy lost on every timeframe in our tests. With it, M5–H4 turned profitable on gold.",
         "source": "backtest", "refs": ["own", "tharp_mr"], "change": {"params": {"trend_ema": 200}}},
        {"id": "rsi_adx25", "title": "Range filter: only trade when ADX < 25",
         "why": "Mean reversion fails in strong trends. A low-ADX regime filter is the textbook fix.",
         "source": "research", "refs": ["tharp_mr", "mr_guide"], "change": {"params": {"adx_max": 25}}},
        {"id": "rsi_25_75", "title": "Stricter levels 25 / 75", "why": "Fewer but more stretched signals.",
         "source": "backtest", "refs": ["own"], "change": {"params": {"oversold": 25, "overbought": 75}}},
        {"id": "rsi_to_h1", "title": "Move to H1 with the trend filter",
         "why": "Best result for this strategy in our tests (gold H1 PF 2.1).", "source": "backtest", "refs": ["own"],
         "change": {"timeframe": "H1", "params": {"trend_ema": 200}, "stops_atr": {"sl": 1.5, "tp": 3.0, "trail": 1.5, "act": 1.0}}},
    ],
    "session_fib_breakout": [
        {"id": "fib_tp1", "title": "Take profit at the 2.0 level (tp_extension 1.0)",
         "why": "Made gold profitable in our M1 tests (PF 1.00 → 1.17).", "source": "backtest", "refs": ["own"],
         "change": {"params": {"tp_extension": 1.0}}},
        {"id": "fib_minrange", "title": "Skip sessions with a tiny range (< 50% of normal)",
         "why": "Breakouts from unusually narrow ranges fail more often.", "source": "research", "refs": ["orb"],
         "change": {"params": {"min_range_pct": 0.5}}},
        {"id": "fib_no_asia", "title": "Drop the 05:30 IST (Asian) session",
         "why": "Low liquidity: breakouts tend to reverse. London-open breakouts are the classic version.",
         "source": "research", "refs": ["london_bo", "orb"], "change": {"params": {"sessions": "12:30,17:30"}}},
        {"id": "fib_one_day", "title": "One trade per day", "why": "Helped EURUSD in our tests (PF 1.17).",
         "source": "backtest", "refs": ["own"], "change": {"params": {"one_trade_per_day": True}}},
        {"id": "fib_sl_edge", "title": "SL at the far end of the range (sl_level 0)",
         "why": "Helped EURUSD (PF 1.13) but hurt gold. The advisor tests it per bot.", "source": "backtest",
         "refs": ["own"], "change": {"params": {"sl_level": 0.0}}},
    ],
    "donchian_breakout": [
        {"id": "don_long", "title": "Long only (gold)", "why": "Public tests found that gold's breakout edge comes mostly from the "
         "long side, because of its long-term uptrend.", "source": "research", "refs": ["donchian_gold"],
         "change": {"params": {"long_only": True}}},
        {"id": "don_55", "title": "Turtle system 2: 55-candle channel", "why": "Fewer, stronger breakouts.",
         "source": "research", "refs": ["turtle", "donchian_qs"], "change": {"params": {"period": 55}}},
        {"id": "don_trend200", "title": "Trend filter EMA 200", "why": "Only trade breakouts in the direction of the major trend.",
         "source": "research", "refs": ["whipsaw"], "change": {"params": {"trend_ema": 200}}},
    ],
    "bollinger_reversion": [
        {"id": "bb_adx20", "title": "Stricter range filter: ADX < 20", "why": "Only fade moves in clearly quiet markets.",
         "source": "research", "refs": ["tharp_mr", "mr_guide"], "change": {"params": {"adx_max": 20}}},
        {"id": "bb_trend200", "title": "Trend filter EMA 200", "why": "Buy lower-band dips only in uptrends.",
         "source": "research", "refs": ["mr_guide"], "change": {"params": {"trend_ema": 200}}},
        {"id": "bb_std25", "title": "Wider bands (2.5 σ)", "why": "Fewer, more stretched signals.", "source": "research",
         "refs": ["mr_guide"], "change": {"params": {"std": 2.5}}},
    ],
}

# Research notes recorded in the recommendations log (source = research). Add new entries when
# new sources are studied; the advisor seeds each one once (by id).
RESEARCH_LOG = [
    {"id": "research-2026-12-02-donchian", "date": "2026-12-02", "strategy": "donchian_breakout",
     "title": "New strategy built: Donchian channel breakout (Turtle-style)",
     "detail": "Built from the Turtle trading rules (20/55-candle channel breakouts with ATR stops). Practitioner tests report "
               "it is profitable on gold, largely because of gold's uptrend (so a long-only option was added), and "
               "negative on EURUSD H4 in 2026. Backtest it on your symbol before running it.",
     "refs": ["turtle", "donchian_qs", "donchian_gold"]},
    {"id": "research-2026-12-02-bollinger", "date": "2026-12-02", "strategy": "bollinger_reversion",
     "title": "New strategy built: Bollinger Band reversion with ADX range filter",
     "detail": "A standard mean-reversion system. Sources agree that a regime filter (low ADX or ATR below average) is "
               "essential, and typical results are a 55–65% win rate with a profit factor of about 1.2–1.8. No independent "
               "forex study was found, so rely on your own backtests.",
     "refs": ["tharp_mr", "mr_guide"]},
    {"id": "research-2026-12-02-adx", "date": "2026-12-02", "strategy": "sma_cross",
     "title": "Research: ADX filters on MA crossovers are not proven",
     "detail": "ADX is widely promoted as a whipsaw filter, but no rigorous study confirms it improves MA crossovers, and "
               "Tharp's DMI test found the ADX filter made results worse. A price-distance or trend filter did better "
               "(StockCharts). The ADX idea is therefore only recommended when the advisor's backtest on your bot "
               "shows a real improvement.",
     "refs": ["tharp_adx", "whipsaw"]},
    {"id": "research-2026-12-02-session", "date": "2026-12-02", "strategy": "session_fib_breakout",
     "title": "Research: range-breakout management (time stop, break-even, session choice)",
     "detail": "London/opening-range breakout write-ups use a time stop when the breakout doesn't follow through, move the "
               "stop to break-even after a partial target, and favour the London open over the Asian session. These "
               "became the time stop, break-even, range filter and drop-Asia ideas.",
     "refs": ["london_bo", "time_stop", "orb"]},
]


def ideas_for(strategy: str) -> list[dict]:
    out = []
    for i in BY_STRATEGY.get(strategy, []) + GENERIC:
        out.append({**i, "refs": [REFS[r] for r in i.get("refs", []) if r in REFS],
                    "generic": i in GENERIC})
    return out


def get_idea(strategy: str, idea_id: str) -> dict | None:
    return next((i for i in ideas_for(strategy) if i["id"] == idea_id), None)
