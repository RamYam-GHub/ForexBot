"""Plain-English review of one backtest trade: why it lost (or what it left on the table), and what setting would
address it. Rule-based and deterministic, from the trade's own numbers and the candles around it.

Each finding: {"level": "loss" | "warn" | "good" | "info", "title": ..., "why": ..., "fix": ...}.
"""
import pandas as pd

from app.indicators import adx, atr, ema

REASON_TEXT = {"sl": "the stop loss", "tp": "the take profit", "trail": "the trailing stop",
               "opposite": "an opposite signal", "time": "the time stop", "candle close": "the candle close",
               "end": "the end of the test data"}


def review(trade: dict, df: pd.DataFrame, entry_i: int, exit_i: int, pip: float, spread_pips: float,
           strategy: str, params: dict, cfg) -> dict:
    buy = trade["side"] == "buy"
    sign = 1 if buy else -1
    entry, exit_px, pips = float(trade["entry"]), float(trade["exit"]), float(trade["pips"])
    sl0 = trade.get("sl0")
    tp = trade.get("tp")
    risk = abs(entry - sl0) / pip if sl0 else None
    reward = abs(tp - entry) / pip if tp else None
    mfe, mae = trade.get("mfe_pips"), trade.get("mae_pips")
    held = max(0, exit_i - entry_i)
    a = atr(df, 14)
    atr_p = float(a.iloc[max(entry_i - 1, 0)]) / pip if len(df) > 15 and pd.notna(a.iloc[max(entry_i - 1, 0)]) else None
    out = []

    def add(level, title, why, fix=""):
        out.append({"level": level, "title": title, "why": why, "fix": fix})

    won = pips > 0
    ended = REASON_TEXT.get(trade["reason"], trade["reason"])
    r_mult = (pips / risk) if risk else None
    head = (f"{'Won' if won else 'Lost' if pips < 0 else 'Flat'} {pips:+.1f} pips"
            + (f" ({r_mult:+.2f}R)" if r_mult is not None else "") + f", closed by {ended} "
            + (_within(held).replace("within", "after") if held else "in the candle it opened") + ".")

    # ---------------------------------------------------------------- losers
    if not won:
        if risk and atr_p and risk < 1.0 * atr_p and trade["reason"] in ("sl", "trail") and held <= 3:
            add("loss", "Stop loss too tight for the market's normal movement",
                f"The stop was {risk:.1f} pips away, only {risk / atr_p:.1f}× the average candle range (ATR {atr_p:.1f} "
                f"pips), and it was hit {_within(held)}: ordinary noise took it out.",
                "Give the stop at least 1.5× ATR: raise SL pips (or $), use ATR-based stops (the advisor's 'ATR stops' "
                "idea), or for amtbl raise sl_atr_buffer. Use Risk % so a wider stop keeps the same money at risk.")
        if mfe is not None and risk and mfe >= risk and trade["reason"] in ("sl", "opposite", "time", "candle close", "trail"):
            add("loss", "It was a winner first, then gave it all back",
                f"Price went {mfe:+.1f} pips in favour (≥ 1R) before reversing to {ended}.",
                "Protect open profit: set Break-even at R = 1, add a trailing stop (Trail ATR × 2 adapts to volatility), "
                "or take profit nearer (lower TP / rr).")
        elif mfe is not None and risk and mfe < 0.3 * risk:
            add("loss", "Wrong from the start: price never moved in its favour",
                f"Best point was only {mfe:+.1f} pips ({mfe / risk:.2f}R). The entry signal itself was wrong here.",
                _entry_fix(strategy))
        trend = _trend(df, entry_i)
        if trend and trend != sign:
            add("loss", "Trade against the bigger Trend",
                f"At entry the price was {'below' if trend < 0 else 'above'} its 200-candle EMA and that EMA was "
                f"{'falling' if trend < 0 else 'rising'}, but this was a {'BUY' if buy else 'SELL'}.",
                _trend_fix(strategy))
        x = _adx(df, entry_i)
        if x is not None and x < (18 if strategy == "amtbl" else 20):
            add("warn", "Sideways market (weak trend)",
                f"ADX(14) was {x:.0f} at entry (below 20 = no clear trend): crossover and breakout signals whipsaw.",
                "Filter weak trends: sma_cross adx_min 20, ema_cross_trend adx_min 25, or amtbl min_score 80.")
        if spread_pips and risk and spread_pips / risk >= 0.15:
            add("warn", "The spread ate a big part of the risk",
                f"Spread {spread_pips:.1f} pips is {spread_pips / risk * 100:.0f}% of the {risk:.1f}-pip stop: the trade "
                "starts that far behind.",
                "Use wider stops on a higher timeframe, trade the low-spread hours (Trading hours), or a lower-spread symbol.")
        if trade["reason"] == "sl" and sl0 and sign * (trade["sl"] - exit_px) > pip:
            add("info", "Price gapped through the stop",
                f"It filled at {exit_px} beyond the stop {trade['sl']}: the candle opened past it (gap / news).",
                "Avoid holding through weekends and major news, or size smaller.")
        if trade["reason"] == "opposite":
            add("info", "Closed by the next opposite signal at a loss",
                "Close on opposite = Yes closed it as soon as the strategy flipped direction.",
                "Try Close on opposite = No so only SL / TP / trailing end the trade, and compare backtests.")
        if trade["reason"] == "time":
            add("info", "Closed by the time stop",
                f"It was still open after {held} candles (Time stop).", "Raise or clear Time stop (candles).")
        hour = pd.Timestamp(trade["entry_time"]).hour
        if not cfg.trade_hours and (hour < 6 or hour >= 21):
            add("warn", "Entered in the quiet Asian / late session",
                f"Entry at {hour:02d}:{pd.Timestamp(trade['entry_time']).minute:02d} UTC "
                f"({_ist(pd.Timestamp(trade['entry_time']))} IST), when liquidity is thin and breakouts often fail.",
                "Set Trading hours (UTC) to 07:00-20:00 (London + New York = 12:30-01:30 IST) and compare backtests.")
        if not any(f["level"] == "loss" for f in out):
            add("info", "Normal loss within the plan",
                "No clear mistake: the setup was valid and the stop did its job. Every strategy has losing trades; judge "
                "it on many trades (profit factor, drawdown), not one.", "No change needed for this trade alone.")
    # ---------------------------------------------------------------- winners
    else:
        if trade["reason"] == "tp" and mfe is not None and reward and mfe > 1.5 * reward:
            add("good", "Exited well before the move ended",
                f"Took {pips:+.1f} pips at the target, but price ran {mfe:+.1f} pips in favour while open.",
                "Let winners run: a farther TP (rr / trend_rr) with a trailing stop (Trail ATR ×).")
        elif trade["reason"] in ("trail", "sl") and mfe is not None and mfe > 0 and pips < 0.5 * mfe:
            add("warn", "The trailing stop gave back more than half the move",
                f"Peak {mfe:+.1f} pips, kept {pips:+.1f}.", "Trail closer (smaller Trail ATR × or trail pips) once in profit.")
        else:
            add("good", "Worked as planned", f"Captured {pips:+.1f} of the {mfe:+.1f} pips available." if mfe else "", "")
    if trade.get("score") is not None:
        add("info", f"Setup score {trade['score']:.0f}" + (f" ({trade['engine']} engine)" if trade.get("engine") else ""),
            "80+ = strong, 70-79 = conditional.",
            "If most 70-79 trades lose in this backtest, raise min_score to 80." if trade["score"] < 80 and not won else "")
    return {"headline": head, "atr_pips": None if atr_p is None else round(atr_p, 1),
            "risk_pips": None if risk is None else round(risk, 1), "findings": out}


def _ist(t):
    t = t + pd.Timedelta(hours=5, minutes=30)                    # India Standard Time, UTC+5:30, no DST
    return f"{t.hour:02d}:{t.minute:02d}"


def _within(held):
    return "in the candle it opened" if held == 0 else f"within {held} candle{'s' if held != 1 else ''}"


def _trend(df, i):
    if i < 210:
        return None
    e = ema(df["close"].iloc[:i], 200)
    c, now, before = float(df["close"].iloc[i - 1]), float(e.iloc[-1]), float(e.iloc[-11])
    if c > now and now > before:
        return 1
    if c < now and now < before:
        return -1
    return None


def _adx(df, i):
    if i < 40:
        return None
    v = adx(df.iloc[:i])
    return None if v.empty or pd.isna(v.iloc[-1]) else float(v.iloc[-1])


def _entry_fix(strategy):
    if strategy == "sma_cross":
        return "Add the trend filter (trend_ema 200) or slower averages (fast 50 / slow 200), or move to H1."
    if strategy == "ema_cross_trend":
        return "Raise adx_min to 25 so only strong trends trade, use the slower 12/26 pair, or move to H4."
    if strategy == "amtbl":
        return "Raise min_score to 80 so only the strongest setups trade, or limit it to one engine (engines)."
    if strategy == "atr_breakout":
        return ("A false breakout: the volatility expansion faded. Use the wider 2.5 × ATR channel or move to H4, where "
                "breakouts held far more often.")
    if strategy == "grid":
        return ("The range broke: the grid's stop beyond the range was hit. Grids only worked on gold H4 in our "
                "backtests; keep Max positions low so a breakout costs fewer stops at once.")
    if strategy == "martingale":
        return ("The basket reached its hard stop: price kept moving against every level. Use fewer levels "
                "(max_levels 3), a lower multiplier, a wider step (step_atr 2) or keep the ADX trend guard on, and "
                "size Lots so the worst basket is a small part of the balance.")
    if strategy == "orb":
        return ("A failed breakout: price closed back inside the opening range. Try the 08:00 UTC open with a 30-minute "
                "range (gold) or 07:00 with 15 minutes (EURUSD), and keep fail_exit = opposite so failures are cut early.")
    if strategy == "macd_momentum":
        return ("The momentum turn faded. Keep the 200 EMA filter and the zero-line filter on, use break-even at +1R, "
                "or move to H4 where MACD signals were far more reliable.")
    if strategy == "supertrend_adx":
        return ("A whipsaw: the Supertrend flipped and flipped back. Use a wider Supertrend (st_mult 4) or a higher "
                "timeframe (H4); keep adx_min at 20.")
    if strategy == "vwap_bot":
        return ("Price went straight through VWAP instead of bouncing (or kept stretching past the band). Trade pullback "
                "mode on H1 only, or require a wider band (band_mult 2.5) in reversion mode.")
    if strategy == "rsi_reversion":
        return ("The pullback kept going instead of bouncing. Use stricter levels (oversold 25 / overbought 75 with "
                "RSI(14), or 5 / 95 with RSI(2)), keep the stop wide (5 × ATR), or trade H1.")
    if strategy == "turtle":
        return ("A failed breakout, which is normal for trend following (most Turtle trades are small losses). To get "
                "fewer of them, use System 2 (entry_len 55, exit_len 20) or a higher timeframe (D1).")
    if strategy == "bb_breakout":
        return ("A head-fake breakout: require a Squeeze (squeeze_pct 20, or 10 for a tighter one), confirm with volume "
                "(vol_mult 1.5), or use wider bands (std 2.5) so only stronger pushes count.")
    return "Add a trend or strength filter to the strategy, or trade a higher timeframe."


def _trend_fix(strategy):
    if strategy == "ema_cross_trend":
        return ("Keep trend_ema at 200 (the default) so it only buys above / sells below the 200 EMA; if it is 0, "
                "the trend filter is off.")
    if strategy == "sma_cross":
        return "Set trend_ema to 200 so it only buys above / sells below the 200 EMA."
    if strategy == "rsi_reversion":
        return "Keep trend_len at 200 so it only buys dips above the 200 SMA and sells rallies below it."
    if strategy == "turtle":
        return "Use the longer System 2 channels (entry_len 55) so only breakouts in an established trend are taken."
    if strategy == "bb_breakout":
        return "Set trend_ema to 200 so it only takes breakouts in the direction of the 200 EMA."
    if strategy == "amtbl":
        return ("Turn on amtbl's trend filter: set trend_ema to 200 (the default) so it never buys below a falling "
                "200 EMA or sells above a rising one. Re-run the backtest: trades like this one disappear.")
    return "Add a 200-EMA trend filter."
