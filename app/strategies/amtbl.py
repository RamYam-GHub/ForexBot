"""AMTBL: Adaptive Multi-Timeframe Trend, Breakout & Liquidity strategy.

Built from a ChatGPT design (shared 2026-12-09) for XAUUSD and BTCUSD. It runs on M15 candles and builds H1, H4 and D1
from them; a higher-timeframe value is only used once that higher candle has CLOSED (no look-ahead).

Layers
  1 Regime (H4):  ADX(14) > 25 and Bollinger width expanding = TREND; ADX < 20 and width below its median = RANGE;
                  anything else = no trade.
  2 Direction:    D1 close vs SMA 200, D1 EMA 8 vs 16, H4 Supertrend(10, 3), D1 RSI(14) vs 50.
  3 Setup:        TREND engine: H1 Donchian 20 / 55 breakout or continuation above the channel middle.
                  RANGE engine: M15 Bollinger(20, 2) band rejection, or a sweep of the previous day's low / high that
                  closes back inside (liquidity sweep reversal).
  4 Entry:        the M15 candle that closes beyond the recent structure (trend) or back inside the band / level (range).
  5 Score:        a 0-100 quality score (weights below); the trade is taken when it reaches `min_score`.
SL beyond the structure + an ATR buffer; TP at `rr` x risk (range) or `trend_rr` x risk (trend). Risk %, break-even,
ATR trailing (trail_atr) and session hours are bot settings.
"""
import numpy as np
import pandas as pd

from app.indicators import adx, atr, ema
from app.strategies.base import Strategy, register

_OHLCV = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
BASE_MIN = 15                                  # M15
PER_DAY = 1440 // BASE_MIN


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def supertrend(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> pd.Series:
    """+1 bullish / -1 bearish (NaN while ATR warms up)."""
    a = atr(df, n).to_numpy()
    hl2 = ((df["high"] + df["low"]) / 2).to_numpy()
    c = df["close"].to_numpy()
    up, dn = hl2 - mult * a, hl2 + mult * a
    out = np.full(len(c), np.nan)
    fu, fd, d = np.nan, np.nan, 1
    for i in range(len(c)):
        if np.isnan(a[i]):
            continue
        if np.isnan(fu):
            fu, fd = up[i], dn[i]
        else:
            fu = max(up[i], fu) if c[i - 1] > fu else up[i]
            fd = min(dn[i], fd) if c[i - 1] < fd else dn[i]
        if c[i] > fd:
            d = 1
        elif c[i] < fu:
            d = -1
        out[i] = d
    return pd.Series(out, index=df.index)


def _resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule, label="left", closed="left").agg(_OHLCV).dropna(subset=["close"])


def _on_base(values: pd.Series, rule: str, base_index: pd.DatetimeIndex) -> pd.Series:
    """Higher-timeframe values (indexed by the higher candle's start) placed on the base candles, each one from the
    moment its higher candle closed: a base candle sees the last higher candle that ENDED at or before its own close."""
    known_at = values.index + pd.Timedelta(rule)
    left = pd.DataFrame({"t": base_index + pd.Timedelta(minutes=BASE_MIN)})
    right = pd.DataFrame({"t": known_at, "v": values.to_numpy()}).dropna(subset=["t"])
    m = pd.merge_asof(left, right, on="t", direction="backward")
    return pd.Series(m["v"].to_numpy(), index=base_index)


@register
class Amtbl(Strategy):
    name = "amtbl"
    description = ("AMTBL (Adaptive Multi-Timeframe Trend, Breakout & Liquidity), built for XAUUSD and BTCUSD on M15: "
                   "the H4 regime picks a trend/breakout engine or a range/sweep-reversal engine, D1/H4 set the direction, "
                   "and a 0-100 quality score decides. SL beyond structure + ATR; range trades TP 2R, trend trades TP 4R with an "
                   "ATR trailing stop.")
    timeframes = ["M15"]
    sets_own_stops = True
    default_params = {
        "min_score": 70, "rr": 2.0, "trend_rr": 4.0, "adx_trend": 25, "adx_range": 20, "d1_sma": 200, "sides": "both",
        "engines": "both", "trend_ema": 200, "struct_bars": 5, "sl_atr_buffer": 0.3, "max_sl_atr": 3.0, "donchian_recent": 6,
    }
    editable_defaults = True
    param_choices = {"sides": ["both", "buy", "sell"], "engines": ["both", "trend", "range"]}
    bot_defaults = {"timeframe": "M15", "max_positions": 1, "close_on_opposite": False, "risk_percent": 1.0,
                    "breakeven_r": 1.0, "max_hold_bars": None, "stop_mode": "pips", "trail_pips": None,
                    "trail_atr": 2.0, "trail_atr_start": 1.0}
    rules = [
        "Runs on M15 candles. H1, H4 and D1 candles are built from them; a higher-timeframe value is used only after "
        "its candle has closed, so the strategy never looks ahead.",
        "1. Regime (H4): TREND when ADX(14) > `adx_trend` (25) and the Bollinger(20, 2) width is expanding (above its "
        "own 20-candle average and rising). RANGE when ADX < `adx_range` (20) and the width is below its 50-candle median. "
        "Anything in between is a no-trade zone.",
        "2. Direction: D1 close above / below its SMA `d1_sma` (200), D1 EMA 8 above / below EMA 16, H4 Supertrend(10, 3) "
        "bullish / bearish, D1 RSI(14) above / below 50.",
        "3a. TREND engine (BUY; SELL is the mirror): D1 close above SMA 200 is required. The H1 Donchian 20 (or 55) broke "
        "upward within the last `donchian_recent` H1 candles, or price is above the channel middle (continuation). "
        "Entry candle: a bullish M15 candle closing above the highest high of the previous `struct_bars` candles.",
        "3b. RANGE engine (BUY; SELL is the mirror): either a Bollinger lower-band rejection (the M15 low pierced the lower "
        "band and the candle closed back above it, bullish) or a previous-day-low sweep (the low went below yesterday's "
        "low and the candle closed back above it, bullish). Not taken against a fully bearish D1/H4 trend.",
        "4. Quality score (0-100): direction alignment 20, regime 15, Donchian / range location 15, VWAP 10, volume 10, "
        "price action / sweep 15, RSI 5, stop quality 10. A signal needs the regime gate, its entry candle and a score of "
        "at least `min_score` (70). Only the first qualifying candle of a run counts.",
        "Trend filter (`trend_ema`, 200): no BUY while the M15 close is below a falling 200 EMA (lower than 10 candles "
        "ago), and no SELL while it is above a rising one. This stops the range engine from buying dips in a falling "
        "market (and selling rallies in a rising one). 0 = off.",
        "Stop loss: beyond the lowest low (BUY) of the last `struct_bars` candles or the sweep low, plus `sl_atr_buffer` "
        "× ATR(14). Skipped when that is wider than `max_sl_atr` × ATR. Take profit: range trades `rr` × the risk (2R); "
        "trend trades `trend_rr` × the risk (4R, 0 = none) so the ATR trailing stop can carry winners further. "
        "The bot's SL / TP fields are not used.",
        "Trade management (bot settings, filled in when you pick the strategy): Risk % 1, Break-even at 1R, and ATR "
        "trailing: once a trade is 1 ATR in profit, the SL follows 2 × ATR(14) of M15 behind the price.",
        "VWAP is the UTC-day VWAP weighted by the broker's tick volume (the volume MT5 reports for CFDs).",
    ]
    notes = [
        "The design came from ChatGPT; its thresholds (ADX 20/25, score 70/80, 2R, 1% risk) are starting points to "
        "backtest, not proven values. Backtest XAUUSD and BTCUSD separately (2+ years) before running it live.",
        "It needs about 220 days of M15 history (SMA 200 on D1): roughly 21,000 candles. Backtests and the chart load "
        "that automatically; lower `d1_sma` (e.g. 50) to need less.",
        "Recommended bot settings (filled in when you pick it): M15, Max positions 1, Close on opposite No, Risk % 1, "
        "Break-even at 1R. For gold, add Trading hours 07:00-20:00 UTC (London + New York) and stay out around major US "
        "news (this bot has no news calendar). BTCUSD trades 24/7: consider avoiding weekends.",
        "The original design enters on an M5 candle and has a consecutive-loss pause and a news filter: these are not "
        "built (see the recommendations on the Strategies page).",
        "Strong candidates score 80+. Raise `min_score` to 80 for fewer, higher-quality trades.",
    ]
    param_info = {
        "min_score": "Minimum quality score (0-100) to trade. 70 = conditional candidates too; 80 = strong only.",
        "rr": "Range-engine take profit as a multiple of the risk (2 = 1:2).",
        "trend_rr": "Trend-engine take profit as a multiple of the risk (4 = far cap; 0 = no TP, exit by the trailing "
                    "stop, break-even or SL only).",
        "adx_trend": "H4 ADX above this = trending (trend / breakout engine).",
        "adx_range": "H4 ADX below this = ranging (range / sweep engine). Between the two = no trade.",
        "d1_sma": "Length of the daily trend SMA (200). Needs about this many days of M15 history.",
        "sides": "both, buy or sell.",
        "engines": "both, trend (breakout / continuation only) or range (band rejection / sweep only).",
        "trend_ema": "Trend filter on the M15 chart (200): no BUY while price is below a falling 200 EMA, no SELL while "
                     "it is above a rising one, in either engine. 0 = off.",
        "struct_bars": "M15 candles that define the recent structure (entry break and stop placement).",
        "sl_atr_buffer": "Extra stop distance beyond the structure, in ATR(14) of M15.",
        "max_sl_atr": "Skip when the stop would be wider than this many ATRs.",
        "donchian_recent": "An H1 Donchian breakout counts for this many H1 candles.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        if not 0 <= float(p["min_score"]) <= 100:
            raise ValueError("amtbl: min_score must be 0-100")
        if float(p["trend_rr"]) < 0:
            raise ValueError("amtbl: trend_rr must be >= 0 (0 = no take profit)")
        if float(p["rr"]) <= 0 or float(p["sl_atr_buffer"]) < 0 or float(p["max_sl_atr"]) <= 0:
            raise ValueError("amtbl: rr and max_sl_atr must be > 0, sl_atr_buffer >= 0")
        if float(p["adx_range"]) > float(p["adx_trend"]):
            raise ValueError("amtbl: adx_range must not be above adx_trend")
        if int(p["trend_ema"]) < 0:
            raise ValueError("amtbl: trend_ema must be >= 0 (0 = off)")
        if int(p["d1_sma"]) < 5 or int(p["struct_bars"]) < 2 or int(p["donchian_recent"]) < 1:
            raise ValueError("amtbl: d1_sma >= 5, struct_bars >= 2, donchian_recent >= 1")
        if str(p["sides"]).lower() not in ("both", "buy", "sell"):
            raise ValueError("amtbl: sides must be both, buy or sell")
        if str(p["engines"]).lower() not in ("both", "trend", "range"):
            raise ValueError("amtbl: engines must be both, trend or range")

    @property
    def min_bars(self) -> int:
        return (int(self.params["d1_sma"]) + 20) * PER_DAY

    # ------------------------------------------------------------------ indicators on every timeframe
    def _frame(self, df: pd.DataFrame) -> pd.DataFrame:
        p = self.params
        df = df.copy()
        if "volume" not in df:
            df["volume"] = 1.0
        idx = df.index
        f = pd.DataFrame(index=idx)
        o, h, l, c, v = (df[k] for k in ("open", "high", "low", "close", "volume"))
        f["o"], f["h"], f["l"], f["c"] = o, h, l, c
        f["atr"] = atr(df, 14)

        d1 = _resample(df, "1D")
        f["d1_close"] = _on_base(d1["close"], "1D", idx)
        f["d1_sma"] = _on_base(d1["close"].rolling(int(p["d1_sma"])).mean(), "1D", idx)
        f["d1_ema_fast"] = _on_base(ema(d1["close"], 8), "1D", idx)
        f["d1_ema_slow"] = _on_base(ema(d1["close"], 16), "1D", idx)
        f["d1_rsi"] = _on_base(rsi(d1["close"]), "1D", idx)
        f["pdh"] = _on_base(d1["high"], "1D", idx)          # previous (completed) day's high / low
        f["pdl"] = _on_base(d1["low"], "1D", idx)

        h4 = _resample(df, "4h")
        mid = h4["close"].rolling(20).mean()
        sd = h4["close"].rolling(20).std(ddof=0)
        bbw = 4 * sd / mid
        f["h4_adx"] = _on_base(adx(h4), "4h", idx)
        f["h4_bbw_expanding"] = _on_base(((bbw > bbw.rolling(20).mean()) & (bbw > bbw.shift(1))).astype(float), "4h", idx)
        f["h4_bbw_low"] = _on_base((bbw < bbw.rolling(50).median()).astype(float), "4h", idx)
        f["h4_st"] = _on_base(supertrend(h4), "4h", idx)

        h1 = _resample(df, "1h")
        k = int(p["donchian_recent"])
        for n in (20, 55):
            hh, ll = h1["high"].rolling(n).max().shift(1), h1["low"].rolling(n).min().shift(1)
            f[f"h1_bo_up{n}"] = _on_base(((h1["close"] > hh).astype(float).rolling(k, min_periods=1).max()), "1h", idx)
            f[f"h1_bo_dn{n}"] = _on_base(((h1["close"] < ll).astype(float).rolling(k, min_periods=1).max()), "1h", idx)
        hh20, ll20 = h1["high"].rolling(20).max(), h1["low"].rolling(20).min()
        f["h1_don_hi"], f["h1_don_lo"] = _on_base(hh20, "1h", idx), _on_base(ll20, "1h", idx)
        f["h1_don_mid"] = (f["h1_don_hi"] + f["h1_don_lo"]) / 2

        # M15: VWAP (UTC day, tick volume), volume vs average, Bollinger, RSI, structure
        tp = (h + l + c) / 3
        day = idx.normalize()
        f["vwap"] = (tp * v).groupby(day).cumsum() / v.groupby(day).cumsum().replace(0, np.nan)
        f["vol_hi"] = v > v.rolling(20).mean()
        bmid, bsd = c.rolling(20).mean(), c.rolling(20).std(ddof=0)
        f["bb_up"], f["bb_lo"] = bmid + 2 * bsd, bmid - 2 * bsd
        f["rsi"] = rsi(c)
        te = int(p["trend_ema"])
        if te:
            e = ema(c, te)
            f["ema_trend"] = e
            f["trend_dn"] = (c < e) & (e < e.shift(10))         # below a falling EMA: no BUYs
            f["trend_up"] = (c > e) & (e > e.shift(10))         # above a rising EMA: no SELLs
        else:
            f["trend_dn"] = f["trend_up"] = pd.Series(False, index=idx)
        sb = int(p["struct_bars"])
        f["struct_hi"], f["struct_lo"] = h.rolling(sb).max().shift(1), l.rolling(sb).min().shift(1)
        f["low_n"], f["high_n"] = l.rolling(sb).min(), h.rolling(sb).max()
        return f

    # ------------------------------------------------------------------ scoring
    def _compute(self, df: pd.DataFrame) -> dict:
        p = self.params
        f = self._frame(df)
        a = f["atr"]
        trend_reg = (f["h4_adx"] > float(p["adx_trend"])) & (f["h4_bbw_expanding"] > 0)
        range_reg = (f["h4_adx"] < float(p["adx_range"])) & (f["h4_bbw_low"] > 0)
        bull_c, bear_c = f["c"] > f["o"], f["c"] < f["o"]
        body_strong = (f["c"] - f["o"]).abs() >= 0.5 * (f["h"] - f["l"])
        out = {"trend_regime": trend_reg, "range_regime": range_reg, "frame": f}

        for side, s in (("buy", 1), ("sell", -1)):
            above = (lambda x, y: x > y) if s == 1 else (lambda x, y: x < y)
            sma_ok = above(f["d1_close"], f["d1_sma"])
            ema_ok = above(f["d1_ema_fast"], f["d1_ema_slow"])
            st_ok = f["h4_st"] == s
            rsi_d1_ok = above(f["d1_rsi"], 50)
            align = (sma_ok.astype(float) + ema_ok + st_ok) / 3 * 20          # trend evidence counted once (20)
            vwap_ok = above(f["c"], f["vwap"])
            candle = bull_c if s == 1 else bear_c

            # ---- trend / breakout engine
            bo55, bo20 = f[f"h1_bo_{'up' if s == 1 else 'dn'}55"] > 0, f[f"h1_bo_{'up' if s == 1 else 'dn'}20"] > 0
            cont = above(f["c"], f["h1_don_mid"])
            don = np.where(bo55, 15, np.where(bo20, 12, np.where(cont, 6, 0)))
            brk = (f["c"] > f["struct_hi"]) if s == 1 else (f["c"] < f["struct_lo"])
            t_entry = trend_reg & sma_ok & candle & brk & (don > 0)
            t_score = (align + 15 * trend_reg + don + 10 * vwap_ok + 10 * f["vol_hi"]
                       + np.where(body_strong, 15, 10) * t_entry + 5 * rsi_d1_ok)
            t_sl = (f["low_n"] - float(p["sl_atr_buffer"]) * a) if s == 1 else (f["high_n"] + float(p["sl_atr_buffer"]) * a)

            # ---- range / sweep engine
            if s == 1:
                band_rej = (f["l"] < f["bb_lo"]) & (f["c"] > f["bb_lo"])
                sweep = (f["l"] < f["pdl"]) & (f["c"] > f["pdl"])
                near_edge = f["c"] <= f["h1_don_lo"] + 0.25 * (f["h1_don_hi"] - f["h1_don_lo"])
                rsi_turn = (f["rsi"] > f["rsi"].shift(1)) & (f["rsi"].shift(1) < 40)
                room = f["c"] < f["vwap"]
            else:
                band_rej = (f["h"] > f["bb_up"]) & (f["c"] < f["bb_up"])
                sweep = (f["h"] > f["pdh"]) & (f["c"] < f["pdh"])
                near_edge = f["c"] >= f["h1_don_hi"] - 0.25 * (f["h1_don_hi"] - f["h1_don_lo"])
                rsi_turn = (f["rsi"] < f["rsi"].shift(1)) & (f["rsi"].shift(1) > 60)
                room = f["c"] > f["vwap"]
            against = (~sma_ok) & (~ema_ok) & (~st_ok)                         # fully opposite HTF trend
            r_entry = range_reg & candle & (band_rej | sweep) & ~against
            r_score = (np.where(against, 0, 20 - (3 - (sma_ok.astype(int) + ema_ok + st_ok)) * 3)
                       + 15 * range_reg + 15 * near_edge + 10 * room + 10 * f["vol_hi"]
                       + np.where(sweep, 15, np.where(band_rej, 10, 0)) * r_entry + 5 * rsi_turn)
            sweep_px = f["l"] if s == 1 else f["h"]
            r_sl = (np.minimum(f["low_n"], sweep_px) - float(p["sl_atr_buffer"]) * a) if s == 1 else \
                   (np.maximum(f["high_n"], sweep_px) + float(p["sl_atr_buffer"]) * a)

            counter = f["trend_dn"] if s == 1 else f["trend_up"]               # trend filter (trend_ema)
            t_entry, r_entry = t_entry & ~counter, r_entry & ~counter
            for eng, entry, score, sl in (("trend", t_entry, t_score, t_sl), ("range", r_entry, r_score, r_sl)):
                risk = (f["c"] - sl) * s
                ok_stop = (risk > 0) & (risk <= float(p["max_sl_atr"]) * a)
                quality = np.where(ok_stop & (risk >= 0.5 * a) & (risk <= 2.5 * a), 10, np.where(ok_stop, 5, 0))
                total = (pd.Series(score, index=f.index).astype(float) + quality).clip(0, 100)
                out[f"{eng}_{side}"] = {"entry": entry & ok_stop & a.notna() & f["d1_sma"].notna(),
                                        "score": total, "sl": sl, "risk": risk}

        n = len(f)
        sig = np.zeros(n, dtype=int)
        score = np.zeros(n)
        engine = np.array([""] * n, dtype=object)
        sl = np.full(n, np.nan)
        engines = str(p["engines"]).lower()
        sides = str(p["sides"]).lower()
        min_s = float(p["min_score"])
        for eng in ("trend", "range"):
            if engines not in ("both", eng):
                continue
            for side, s in (("buy", 1), ("sell", -1)):
                if sides not in ("both", side):
                    continue
                d = out[f"{eng}_{side}"]
                ok = (d["entry"] & (d["score"] >= min_s)).to_numpy() & (d["score"].to_numpy() > score)
                sig[ok], score[ok], engine[ok], sl[ok] = s, d["score"].to_numpy()[ok], eng, d["sl"].to_numpy()[ok]
        sig_s = pd.Series(sig, index=f.index)
        sig_s[(sig_s != 0) & (sig_s.shift(1) == sig_s)] = 0                  # first candle of a run only
        keep = sig_s.to_numpy() != 0
        c = f["c"].to_numpy()
        risk = np.abs(c - sl)
        rr = np.where(engine == "trend", float(p["trend_rr"]), float(p["rr"]))
        tp = np.where(keep & (rr > 0), c + sig * rr * risk, np.nan)
        orders = pd.DataFrame({
            "signal": sig_s.astype(int),
            "sl": np.where(keep, sl, np.nan),
            "tp": tp,
            "max_entry": np.where(keep, c + sig * 0.25 * risk, np.nan),
            "score": np.where(keep, score, np.nan),
            "engine": np.where(keep, engine, ""),
        }, index=f.index)
        out["orders"] = orders
        best = np.maximum.reduce([out[k]["score"].to_numpy() * out[k]["entry"].to_numpy()
                                  for k in ("trend_buy", "trend_sell", "range_buy", "range_sell")])
        out["best_score"] = pd.Series(best, index=f.index)
        return out

    def generate_orders(self, df: pd.DataFrame) -> pd.DataFrame:
        return self._compute(df)["orders"]

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self.generate_orders(df)["signal"]

    def indicators(self, df):
        c = self._compute(df)
        f = c["frame"]
        return {"overlays": {"VWAP (UTC day)": f["vwap"], "D1 SMA": f["d1_sma"], "H1 Donchian high": f["h1_don_hi"],
                             "H1 Donchian low": f["h1_don_lo"], "Prev day high": f["pdh"], "Prev day low": f["pdl"]},
                "panels": {"Setup score": {"values": c["best_score"], "levels": [float(self.params["min_score"]), 80],
                                           "range": [0, 100]},
                           "H4 ADX": {"values": f["h4_adx"], "levels": [float(self.params["adx_range"]),
                                                                       float(self.params["adx_trend"])], "range": [0, 60]}}}

    def explain_state(self, df, pip):
        c = self._compute(df)
        f = c["frame"].iloc[-1]
        p = self.params
        if pd.isna(f["d1_sma"]):
            return [f"Not enough history yet: the D1 SMA {p['d1_sma']} needs about {self.min_bars:,} M15 candles "
                    f"(have {len(df):,}). Lower d1_sma to need less."]
        reg = ("TREND" if bool(c["trend_regime"].iloc[-1]) else "RANGE" if bool(c["range_regime"].iloc[-1])
               else "NO-TRADE ZONE")
        trend = "up" if f["d1_close"] > f["d1_sma"] else "down"
        lines = [f"H4 regime: {reg} (ADX {f['h4_adx']:.1f}; trend ≥ {p['adx_trend']}, range ≤ {p['adx_range']}).",
                 f"Direction: D1 close {'above' if trend == 'up' else 'below'} SMA {p['d1_sma']}; D1 EMA 8 "
                 f"{'above' if f['d1_ema_fast'] > f['d1_ema_slow'] else 'below'} EMA 16; H4 Supertrend "
                 f"{'bullish' if f['h4_st'] == 1 else 'bearish'}; D1 RSI {f['d1_rsi']:.0f}.",
                 f"M15: close {f['c']:.5g} vs VWAP {f['vwap']:.5g}; previous day high {f['pdh']:.5g} / low {f['pdl']:.5g}; "
                 f"H1 Donchian {f['h1_don_lo']:.5g} – {f['h1_don_hi']:.5g}."]
        parts = []
        for k in ("trend_buy", "trend_sell", "range_buy", "range_sell"):
            d = c[k]
            parts.append(f"{k.replace('_', ' ')} {d['score'].iloc[-1]:.0f}{' (entry candle)' if d['entry'].iloc[-1] else ''}")
        lines.append("Scores on the last candle: " + ", ".join(parts) + f". A trade needs its engine's regime, the entry "
                     f"candle and ≥ {p['min_score']}.")
        last = c["orders"][c["orders"]["signal"] != 0].tail(1)
        if len(last):
            t, r = last.index[0], last.iloc[0]
            lines.append(f"Last signal: {'BUY' if r.signal > 0 else 'SELL'} ({r.engine} engine, score {r.score:.0f}) at "
                         f"{(t.tz_localize('UTC') if t.tzinfo is None else t).tz_convert('Asia/Kolkata'):%d-%m-%Y %H:%M} IST, SL {r.sl:.5g}, TP {r.tp:.5g}.")
        return lines
