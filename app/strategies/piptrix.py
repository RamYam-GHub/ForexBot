"""PIPTrix-style Smart Money Concepts strategy: higher-timeframe bias, liquidity sweep, displacement + break of
structure, then an entry on the retrace into the fair value gap the move left behind. Also builds the
"institutional price map" for the chart: reaction / supply zones, the bullish / bearish FVG, internal and external
liquidity and two conditional price paths (bullish continuation, bearish rejection)."""
import numpy as np
import pandas as pd

from app.indicators import atr
from app.strategies.base import Strategy, register

HTF_AUTO = {60: "15min", 300: "1h", 900: "4h", 1800: "4h", 3600: "1D", 14400: "1D", 86400: "W-SUN"}
HTF_RULE = {"M15": "15min", "M30": "30min", "H1": "1h", "H4": "4h", "D1": "1D", "W1": "W-SUN"}
HTF_NAME = {v: k for k, v in HTF_RULE.items()}


def bar_seconds(df: pd.DataFrame) -> int:
    d = pd.Series(df.index[-200:]).diff().dropna()
    return int(d.median().total_seconds()) if len(d) else 900


def pivots(h: np.ndarray, l: np.ndarray, n: int):
    """Swing highs / lows with n candles each side (ties allowed). Known n candles later."""
    hi = pd.Series(h).rolling(2 * n + 1, center=True).max().to_numpy()
    lo = pd.Series(l).rolling(2 * n + 1, center=True).min().to_numpy()
    return (h == hi), (l == lo)


def htf_trend(df: pd.DataFrame, rule: str, n: int) -> np.ndarray:
    """Higher-timeframe structure for every candle of df: +1 after the last HTF close above a swing high (bullish
    break of structure), -1 after a close below a swing low, 0 before the first break. Uses closed HTF candles only."""
    agg = df.resample(rule, label="left", closed="left").agg({"open": "first", "high": "max", "low": "min",
                                                               "close": "last"}).dropna()
    if len(agg) < 2 * n + 3:
        return np.zeros(len(df), dtype=int)
    h, l, c = agg["high"].to_numpy(), agg["low"].to_numpy(), agg["close"].to_numpy()
    ph, pl = pivots(h, l, n)
    st = np.zeros(len(agg), dtype=int)
    sh = sl = np.nan
    s = 0
    for i in range(len(agg)):
        j = i - n                                   # the swing at j is confirmed at i
        if j >= 0:
            if ph[j]:
                sh = h[j]
            if pl[j]:
                sl = l[j]
        if sh == sh and c[i] > sh:
            s, sh = 1, np.nan
        elif sl == sl and c[i] < sl:
            s, sl = -1, np.nan
        st[i] = s
    # an HTF candle is known once it has closed: at its open time + one HTF period
    closes = agg.index[1:].append(pd.DatetimeIndex([agg.index[-1] + (agg.index[-1] - agg.index[-2])]))
    known = pd.Series(st, index=closes)
    step = pd.Timedelta(seconds=bar_seconds(df))
    at = pd.DataFrame({"t": df.index + step})
    m = pd.merge_asof(at, known.rename("s").rename_axis("t").reset_index(), on="t", direction="backward")
    return m["s"].fillna(0).astype(int).to_numpy()


@register
class PipTrix(Strategy):
    name = "piptrix"
    sets_own_stops = True
    description = ("PIPTrix SMC: trade in the direction of the higher-timeframe structure after a liquidity sweep, "
                   "a displacement break of structure and a retrace into the fair value gap. Own SL beyond the sweep, "
                   "TP at the opposite liquidity. The chart shows its price map and two conditional price paths.")
    default_params = {"htf": "auto", "htf_swing": 2, "bias": "not_against", "swing": 3, "sweep_bars": 20,
                      "disp_atr": 1.2, "fvg_min_atr": 0.15, "entry_bars": 12, "confirm": "close", "sl_buffer_atr": 0.2,
                      "max_sl_atr": 4.0, "tp_mode": "liquidity", "rr": 2.0, "min_rr": 1.5, "min_score": 60,
                      "sides": "both"}
    param_choices = {"htf": ["auto", "M15", "M30", "H1", "H4", "D1", "W1"], "bias": ["strict", "not_against", "off"],
                     "confirm": ["close", "touch"], "tp_mode": ["liquidity", "rr"], "sides": ["both", "buy", "sell"]}
    editable_defaults = True
    timeframes = ["M5", "M15", "M30", "H1", "H4"]
    bot_defaults = {"timeframe": "M30", "max_positions": 1, "close_on_opposite": False, "breakeven_r": 1.0,
                    "trail_atr": None, "trail_pips": None, "max_hold_bars": None, "stop_mode": "pips"}
    rules = [
        "Higher-timeframe bias (`htf`, auto = M15→H4, M5→H1, H1→D1 …): the direction of the last break of "
        "structure, i.e. the last higher-timeframe close above a swing high (bullish) or below a swing low "
        "(bearish), with `htf_swing` candles each side of a swing. Only closed higher-timeframe candles are used.",
        "Liquidity sweep: a candle wicks below an untouched swing low (sell-side liquidity, `swing` candles each "
        "side) and closes back above it, the stop hunt. For a SELL: a wick above a swing high (buy-side liquidity) "
        "that closes back below it.",
        "Displacement + break of structure: within `sweep_bars` candles of the sweep, a candle closes above the last "
        "swing high (below the last swing low for a SELL) and the move contains a candle whose body is at least "
        "`disp_atr` × ATR(14).",
        "Fair value gap: that move must leave a bullish FVG (a candle's low above the high two candles before) at "
        "least `fvg_min_atr` × ATR tall; the newest one is used.",
        "Entry: within `entry_bars` candles of the break, price comes back into the FVG and the candle closes "
        "bullish and not below the gap (`confirm` = close; `touch` = any close not below the gap). A close below "
        "the gap cancels the setup.",
        "Stops: SL beyond the sweep's extreme plus `sl_buffer_atr` × ATR (skipped if wider than `max_sl_atr` × ATR). "
        "TP (`tp_mode` = liquidity) at the nearest untouched swing high (swing low for a SELL) at least `min_rr` × "
        "the risk away, otherwise `rr` × risk; `tp_mode` = rr always uses `rr`.",
        "Quality score 0–100: higher-timeframe alignment 25 (neutral 10, against 0), sweep 20, break of structure "
        "15, FVG size 15, displacement strength 15, reward : risk 10. The trade is taken only at `min_score` or "
        "more; `bias` = strict also needs the higher timeframe to agree, not_against only blocks trades against it.",
    ]
    notes = [
        "An interpretation of the PIPTrix 'institutional price mapping' method using standard Smart Money Concepts "
        "(sweep → displacement → BOS → FVG retrace). It is not PIPTrix's own proprietary rule set.",
        "Order blocks, FVGs and liquidity pools are chart patterns, not real institutional orders: test before "
        "trading real money.",
        "The chart's price map and its two dashed paths are hypothetical scenarios, not predictions.",
        "It trades rarely (about 5–15 times a year per symbol). In backtests gold did best on M30 with break-even at "
        "+1R; see the Timeframe tips.",
    ]
    param_info = {
        "htf": "Higher timeframe for the bias (auto, M15 … W1). Must be higher than the bot's timeframe.",
        "htf_swing": "Candles each side of a higher-timeframe swing.",
        "bias": "strict = trade only with the higher-timeframe structure · not_against = skip trades against it · off.",
        "swing": "Candles each side of a swing high / low on the bot's timeframe (the liquidity being swept).",
        "sweep_bars": "Candles after the sweep in which the break of structure must happen.",
        "disp_atr": "Displacement: the move needs a candle body of at least this × ATR(14).",
        "fvg_min_atr": "Smallest fair value gap, × ATR(14).",
        "entry_bars": "Candles after the break in which price must retrace into the FVG.",
        "confirm": "close = the entry candle must close in the trade's direction · touch = any close inside / beyond the gap.",
        "sl_buffer_atr": "SL distance beyond the sweep's extreme, × ATR(14).",
        "max_sl_atr": "Skip setups whose stop would be wider than this × ATR(14).",
        "tp_mode": "liquidity = TP at the opposite swing (the next liquidity) · rr = TP at rr × risk.",
        "rr": "Reward : risk for the TP when there is no suitable liquidity (or tp_mode = rr).",
        "min_rr": "Smallest reward : risk accepted for a liquidity TP.",
        "min_score": "Smallest quality score (0–100) to take the trade.",
        "sides": "both, buy or sell.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        for k, ch in self.param_choices.items():
            if p[k] not in ch:
                raise ValueError(f"piptrix: '{k}' must be one of {ch}")
        for k in ("htf_swing", "swing", "sweep_bars", "entry_bars"):
            if int(p[k]) < 1:
                raise ValueError(f"piptrix: '{k}' must be at least 1")
        if not 0 <= float(p["min_score"]) <= 100:
            raise ValueError("piptrix: 'min_score' must be between 0 and 100")
        if float(p["rr"]) <= 0 or float(p["min_rr"]) <= 0 or float(p["max_sl_atr"]) <= 0:
            raise ValueError("piptrix: 'rr', 'min_rr' and 'max_sl_atr' must be above 0")

    @property
    def min_bars(self) -> int:
        return 600

    def _htf_rule(self, df) -> str:
        sec = bar_seconds(df)
        if self.params["htf"] == "auto":
            return HTF_AUTO.get(sec, "1D")
        rule = HTF_RULE[self.params["htf"]]
        if pd.Timedelta(rule if rule[0].isdigit() else "7D").total_seconds() <= sec:
            raise ValueError("piptrix: 'htf' must be a higher timeframe than the chart / bot timeframe")
        return rule

    # ------------------------------------------------------------------ core
    def _compute(self, df: pd.DataFrame) -> dict:
        p = self.params
        n, N = len(df), int(p["swing"])
        o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        a = atr(df, 14).to_numpy()
        trend = htf_trend(df, self._htf_rule(df), int(p["htf_swing"]))
        ph, pl = pivots(h, l, N)
        sig = np.zeros(n, dtype=int)
        sl_o, tp_o, score_o = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
        highs: list[tuple[int, float]] = []     # untouched swing highs (buy-side liquidity)
        lows: list[tuple[int, float]] = []      # untouched swing lows (sell-side liquidity)
        setups = {1: None, -1: None}
        allow = {1: p["sides"] in ("both", "buy"), -1: p["sides"] in ("both", "sell")}
        sweep_bars, entry_bars = int(p["sweep_bars"]), int(p["entry_bars"])
        for i in range(n):
            j = i - N
            if j >= 0:
                if ph[j]:
                    highs.append((j, h[j])); highs[:] = highs[-30:]
                if pl[j]:
                    lows.append((j, l[j])); lows[:] = lows[-30:]
            ai = a[i]
            if ai != ai or ai <= 0:
                continue
            # --- liquidity: sweeps (wick through, close back) and breaks (close through) remove a level
            swept_lo = [v for _, v in lows if l[i] < v and c[i] > v]
            swept_hi = [v for _, v in highs if h[i] > v and c[i] < v]
            lows[:] = [(k, v) for k, v in lows if l[i] >= v]
            highs[:] = [(k, v) for k, v in highs if h[i] <= v]
            for d, swept in ((1, swept_lo), (-1, swept_hi)):
                if swept and allow[d] and (setups[d] is None or setups[d]["stage"] == "sweep"):
                    ref = [v for _, v in (highs if d == 1 else lows)]
                    if ref:     # the structure level to break: the latest swing on the other side
                        setups[d] = {"stage": "sweep", "i": i, "ext": l[i] if d == 1 else h[i],
                                     "bos": ref[-1], "depth": abs((min(swept) if d == 1 else max(swept)) - (l[i] if d == 1 else h[i]))}
            for d in (1, -1):
                s = setups[d]
                if s is None:
                    continue
                if s["stage"] == "sweep":
                    if i - s["i"] > sweep_bars:
                        setups[d] = None; continue
                    if d == 1:
                        if c[i] < s["ext"]:
                            setups[d] = None; continue
                        s["ext"] = min(s["ext"], l[i])
                    else:
                        if c[i] > s["ext"]:
                            setups[d] = None; continue
                        s["ext"] = max(s["ext"], h[i])
                    if (c[i] > s["bos"]) if d == 1 else (c[i] < s["bos"]):
                        lo_k = s["i"]
                        body = max(abs(c[k] - o[k]) for k in range(lo_k, i + 1)) / ai
                        gap = None
                        for k in range(i, max(lo_k + 1, 1), -1):     # newest FVG of the move
                            if k < 2:
                                break
                            g0, g1 = (h[k - 2], l[k]) if d == 1 else (h[k], l[k - 2])
                            if g1 - g0 >= float(p["fvg_min_atr"]) * ai:
                                gap = (g0, g1); break
                        if body < float(p["disp_atr"]) or gap is None:
                            setups[d] = None; continue
                        s.update(stage="fvg", bi=i, gap=gap, body=body)
                    continue
                # stage fvg: wait for the retrace into the gap
                if i - s["bi"] > entry_bars:
                    setups[d] = None; continue
                g0, g1 = s["gap"]
                if i == s["bi"]:
                    continue
                if (c[i] < g0) if d == 1 else (c[i] > g1):
                    setups[d] = None; continue                   # closed through the gap: setup failed
                touched = l[i] <= g1 if d == 1 else h[i] >= g0
                good = (c[i] > o[i]) if d == 1 else (c[i] < o[i])
                if not touched or (p["confirm"] == "close" and not good):
                    continue
                setups[d] = None
                if p["bias"] == "strict" and trend[i] != d or p["bias"] == "not_against" and trend[i] == -d:
                    continue
                stop = s["ext"] - d * float(p["sl_buffer_atr"]) * ai
                risk = (c[i] - stop) * d
                if risk <= 0 or risk > float(p["max_sl_atr"]) * ai:
                    continue
                tp = None
                if p["tp_mode"] == "liquidity":
                    cands = sorted(v for _, v in highs if v > c[i]) if d == 1 else \
                        sorted((v for _, v in lows if v < c[i]), reverse=True)
                    tp = next((v for v in cands if abs(v - c[i]) >= float(p["min_rr"]) * risk), None)
                if tp is None:
                    tp = c[i] + d * float(p["rr"]) * risk
                rr = abs(tp - c[i]) / risk
                score = (25 if trend[i] == d else 10 if trend[i] == 0 else 0) + 20 + 15 \
                    + 15 * min(1.0, (g1 - g0) / (0.5 * ai)) + 15 * min(1.0, s["body"] / 2.0) + 10 * min(1.0, rr / 3)
                if score < float(p["min_score"]):
                    continue
                sig[i], sl_o[i], tp_o[i], score_o[i] = d, stop, tp, round(score, 1)
        orders = pd.DataFrame({"signal": sig, "sl": sl_o, "tp": tp_o,
                               "max_entry": np.where(sig != 0, c + sig * 0.25 * np.nan_to_num(a), np.nan),
                               "score": score_o}, index=df.index)
        return {"orders": orders, "trend": trend, "atr": a, "highs": highs, "lows": lows, "setups": setups}

    def generate_orders(self, df: pd.DataFrame) -> pd.DataFrame:
        return self._compute(df)["orders"]

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self.generate_orders(df)["signal"]

    def indicators(self, df):
        r = self._compute(df)
        return {"overlays": {}, "panels": {
            "HTF structure (+1 bull / −1 bear)": {"values": pd.Series(r["trend"], index=df.index, dtype=float),
                                                 "levels": [0], "range": [-1.2, 1.2]}}}

    # ------------------------------------------------------------------ chart: institutional price map
    def chart_map(self, df: pd.DataFrame, pip: float) -> dict:
        r = self._compute(df)
        h, l, c = (df[k].to_numpy(dtype=float) for k in ("high", "low", "close"))
        a = float(np.nan_to_num(r["atr"][-1])) or float(np.mean(h[-50:] - l[-50:]))
        px, n = c[-1], len(df)
        look = max(0, n - 300)
        # unfilled fair value gaps of the recent candles
        bull, bear = [], []
        for k in range(max(2, look), n):
            if l[k] > h[k - 2] and l[k] - h[k - 2] >= 0.1 * a and l[k + 1:].min(initial=np.inf) > h[k - 2]:
                bull.append((h[k - 2], l[k], k))
            if h[k] < l[k - 2] and l[k - 2] - h[k] >= 0.1 * a and h[k + 1:].max(initial=-np.inf) < l[k - 2]:
                bear.append((h[k], l[k - 2], k))
        res = sorted([(lo, hi) for lo, hi, _ in bear if lo > px] +
                     [(v - 0.35 * a, v) for _, v in r["highs"] if v > px], key=lambda z: z[0])
        sup = sorted([(lo, hi) for lo, hi, _ in bull if hi < px] +
                     [(v, v + 0.35 * a) for _, v in r["lows"] if v < px], key=lambda z: -z[1])
        merged = []                                    # resistance zones, overlapping ones merged
        for lo, hi in res:
            if merged and lo <= merged[-1][1] + 0.2 * a:
                merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
            else:
                merged.append((lo, hi))
        zones, levels = [], []
        react = merged[0] if merged else (px + 0.5 * a, px + 1.0 * a)
        second = merged[1] if len(merged) > 1 else (react[1] + 1.5 * a, react[1] + 2.2 * a)
        bfvg = next(((lo, hi) for lo, hi, _ in sorted(bull, key=lambda z: -z[1]) if hi < px), None)
        demand = bfvg or (sup[0] if sup else (px - 1.2 * a, px - 0.6 * a))
        zones.append({"lo": second[0], "hi": second[1], "label": "Secondary reaction zone", "color": "#cf222e"})
        zones.append({"lo": react[0], "hi": react[1], "label": "Reaction zone", "color": "#bf8700"})
        zones.append({"lo": demand[0], "hi": demand[1], "color": "#1a7f37",
                      "label": "Bullish FVG candidate" if bfvg else "Demand (swing low)"})
        lows_below = sorted((v for _, v in r["lows"] if v < demand[0]), reverse=True)
        internal = lows_below[0] if lows_below else demand[0] - 1.0 * a
        ssl = lows_below[1] if len(lows_below) > 1 else internal - 1.0 * a   # the next sell-side pool beyond it
        if ssl >= internal:
            ssl = internal - 0.8 * a
        highs_above = sorted(v for _, v in r["highs"] if v > second[1])
        levels.append({"price": px, "label": "Reference (last close)", "color": "#bf8700"})
        levels.append({"price": internal, "label": "Internal liquidity", "color": "#8c959f"})
        levels.append({"price": ssl, "label": "SSL (sell-side liquidity)", "color": "#cf222e"})
        if highs_above:
            levels.append({"price": highs_above[0], "label": "BSL (buy-side liquidity)", "color": "#1a7f37"})
        rm, dm = (react[0] + react[1]) / 2, (demand[0] + demand[1]) / 2
        bull_path = [[0, px], [4, rm], [9, demand[1]], [12, (demand[1] + react[0]) / 2], [16, react[1]],
                     [24, (second[0] + second[1]) / 2]]
        bear_path = [[0, px], [3, rm], [7, dm], [9, demand[1]], [15, internal], [24, ssl]]
        t = int(r["trend"][-1])
        fav = {1: "bullish", -1: "bearish", 0: None}[t]
        dg = lambda x: round(float(x), 8)
        return {
            "bars": 24, "bias": t,
            "zones": [{**z, "lo": dg(z["lo"]), "hi": dg(z["hi"])} for z in zones],
            "levels": [{**v, "price": dg(v["price"])} for v in levels],
            "paths": [{"label": "Bullish continuation" + (" (with HTF bias)" if fav == "bullish" else ""),
                       "color": "#1a7f37", "pts": [[k, dg(v)] for k, v in bull_path]},
                      {"label": "Bearish rejection" + (" (with HTF bias)" if fav == "bearish" else ""),
                       "color": "#cf222e", "pts": [[k, dg(v)] for k, v in bear_path]}],
            "note": "Schematic from the latest swings and fair value gaps. Dashed paths are hypothetical scenarios, "
                    "not predictions.",
        }

    def explain_state(self, df, pip):
        r = self._compute(df)
        t = int(r["trend"][-1])
        rule = self._htf_rule(df)
        lines = [f"Higher timeframe ({HTF_NAME.get(rule, rule)}): "
                 + {1: "bullish structure (last break was up).", -1: "bearish structure (last break was down).",
                    0: "no break of structure yet."}[t]]
        for d, name in ((1, "BUY"), (-1, "SELL")):
            s = r["setups"][d]
            if s is None:
                lines.append(f"{name}: waiting for a {'sell' if d == 1 else 'buy'}-side liquidity sweep.")
            elif s["stage"] == "sweep":
                lines.append(f"{name}: liquidity swept (extreme {s['ext']:.5g}); waiting for a close "
                             f"{'above' if d == 1 else 'below'} {s['bos']:.5g} with displacement.")
            else:
                lines.append(f"{name}: structure broken; waiting for a retrace into the FVG "
                             f"{s['gap'][0]:.5g}–{s['gap'][1]:.5g}.")
        last = r["orders"][r["orders"]["signal"] != 0].tail(1)
        if len(last):
            tt, o = last.index[0], last.iloc[0]
            tt = tt.tz_localize("UTC") if tt.tzinfo is None else tt
            lines.append(f"Last signal: {'BUY' if o.signal > 0 else 'SELL'} (score {o.score:.0f}) at "
                         f"{tt.tz_convert('Asia/Kolkata'):%d-%m-%Y %H:%M} IST, SL {o.sl:.5g}, TP {o.tp:.5g}.")
        return lines
