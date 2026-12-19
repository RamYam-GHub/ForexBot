import numpy as np
import pandas as pd

from app.indicators import atr, true_range
from app.strategies.base import Strategy, register


def supertrend_line(df: pd.DataFrame, n: int, mult: float):
    """Supertrend direction (+1 / −1, NaN while ATR warms up) and its line (the trailing band price is above / below)."""
    a = atr(df, n).to_numpy()
    hl2 = ((df["high"] + df["low"]) / 2).to_numpy()
    c = df["close"].to_numpy()
    up, dn = hl2 - mult * a, hl2 + mult * a
    d_out, line = np.full(len(c), np.nan), np.full(len(c), np.nan)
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
        d_out[i], line[i] = d, fu if d == 1 else fd
    return pd.Series(d_out, index=df.index), pd.Series(line, index=df.index)


def dmi(df: pd.DataFrame, n: int = 14):
    """+DI, −DI and ADX (Wilder)."""
    upm, dnm = df["high"].diff(), -df["low"].diff()
    pdm = pd.Series(np.where((upm > dnm) & (upm > 0), upm, 0.0), index=df.index)
    mdm = pd.Series(np.where((dnm > upm) & (dnm > 0), dnm, 0.0), index=df.index)
    w = lambda s: s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    tr = w(true_range(df)).replace(0, np.nan)
    pdi, mdi = 100 * w(pdm) / tr, 100 * w(mdm) / tr
    adx = w(100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan))
    return pdi, mdi, adx


@register
class SupertrendAdx(Strategy):
    """Supertrend + ADX Bot (trend confirmation): Supertrend gives the direction and a volatility trailing line;
    ADX confirms the trend is strong and +DI / −DI that it points the same way. Enters when the two agree, exits
    when the Supertrend flips."""
    name = "supertrend_adx"
    description = ("Supertrend + ADX Bot: BUY when Supertrend(10, 3) turns up and ADX ≥ 20 with +DI above −DI; SELL "
                   "the mirror. Exit when the Supertrend flips. Market order.")
    default_params = {"st_period": 10, "st_mult": 3.0, "adx_len": 14, "adx_min": 20, "di_confirm": True,
                      "adx_rising": False, "late_bars": 5}
    bot_defaults = {"max_positions": 1, "close_on_opposite": True, "stop_mode": "atr", "atr_period": 14,
                    "sl_atr": 3, "rr": None, "trail_atr": None, "trail_start_r": None, "breakeven_r": None}
    rules = [
        "Calculates Supertrend (ATR `st_period` 10 × `st_mult` 3.0 around the candle midpoint, trailing in the trend's "
        "direction) and the DMI: +DI, −DI and ADX (`adx_len`, 14).",
        "Confirmed up-trend: Supertrend is up, ADX ≥ `adx_min` (20) and, with `di_confirm` = true, +DI is above −DI. "
        "With `adx_rising` = true ADX must also be higher than on the previous candle.",
        "BUY at the close of the candle where the up-trend becomes confirmed, at most `late_bars` (5) candles after "
        "Supertrend turned up: on the flip itself, or a few candles later when ADX catches up. SELL on the mirror.",
        "Exit: a BUY closes at the close of the candle where Supertrend turns down, a SELL where it turns up. This is "
        "the strategy's own exit rule (the Supertrend line works as a trailing stop on candle closes).",
        "Entry is a market order. Stops are the bot's own: by default a 3 × ATR safety stop and no take profit, "
        "so trends run until the Supertrend flips.",
    ]
    notes = [
        "Supertrend alone whipsaws in sideways markets; ADX keeps it out of many of them, and the DI check stops it "
        "from buying while sellers dominate. In our backtests the common ADX ≥ 25 waited too long and missed the start "
        "of trends (gold H4 PF 1.13 vs 1.37 with ADX ≥ 20), so the default is 20.",
        "Trend following: expect 35–45 % winners with larger average wins. Avoid a fixed take profit.",
        "Lower st_mult (2) gives earlier entries and exits but more whipsaws; higher (4) fewer, longer trades.",
        "See the Timeframe tips for the settings and timeframes that tested best.",
    ]
    param_info = {
        "st_period": "ATR length of the Supertrend.",
        "st_mult": "Supertrend band width in ATR.",
        "adx_len": "Length of ADX and ±DI.",
        "adx_min": "Minimum ADX for a trade. 0 = off.",
        "di_confirm": "Also require +DI > −DI for a BUY (−DI > +DI for a SELL) (true / false).",
        "adx_rising": "Also require ADX to be rising (true / false).",
        "late_bars": "Enter up to this many candles after the Supertrend flip if the ADX confirmation comes later. 0 = only on the flip candle.",
    }

    def __init__(self, **params):
        super().__init__(**params)
        p = self.params
        for k in ("di_confirm", "adx_rising"):
            p[k] = str(p[k]).lower() in ("1", "true", "yes", "on")
        if int(p["st_period"]) < 2 or float(p["st_mult"]) <= 0 or int(p["late_bars"]) < 0:
            raise ValueError("supertrend_adx: 'st_period' ≥ 2, 'st_mult' > 0 and 'late_bars' ≥ 0 are required")

    @property
    def min_bars(self) -> int:
        p = self.params
        return max(int(p["st_period"]), int(p["adx_len"]) * 3) + 20

    def _calc(self, df):
        p = self.params
        d, line = supertrend_line(df, int(p["st_period"]), float(p["st_mult"]))
        pdi, mdi, adx = dmi(df, int(p["adx_len"]))
        return d, line, pdi, mdi, adx

    def _confirmed(self, d, pdi, mdi, adx):
        p = self.params
        strong = adx >= float(p["adx_min"]) if float(p["adx_min"]) else pd.Series(True, index=d.index)
        if p["adx_rising"]:
            strong &= adx > adx.shift(1)
        up, dn = (d == 1) & strong, (d == -1) & strong
        if p["di_confirm"]:
            up &= pdi > mdi
            dn &= mdi > pdi
        return up.fillna(False), dn.fillna(False)

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        p = self.params
        d, _, pdi, mdi, adx = self._calc(df)
        up, dn = self._confirmed(d, pdi, mdi, adx)
        flip = d.ne(d.shift(1)) & d.notna() & d.shift(1).notna()
        # candles since the last Supertrend flip
        grp = flip.cumsum()
        since = pd.Series(np.arange(len(df)), index=df.index).groupby(grp).cumcount()
        window = (since <= int(p["late_bars"])) & (grp > 0)
        # the first confirmed candle of each Supertrend leg, if it comes within the window
        cand = (up | dn) & window
        first = cand & (cand.astype(int).groupby(grp).cumsum() == 1)
        first_up, first_dn = first & up, first & dn
        return pd.Series(np.where(first_up, 1, np.where(first_dn, -1, 0)), index=df.index, dtype=int)

    def generate_exits(self, df: pd.DataFrame) -> pd.Series:
        d, *_ = self._calc(df)
        prev = d.shift(1)
        long_x = (d == -1) & (prev == 1)
        short_x = (d == 1) & (prev == -1)
        return pd.Series(np.where(long_x, 1, np.where(short_x, -1, 0)), index=df.index, dtype=int)

    def indicators(self, df):
        p = self.params
        d, line, pdi, mdi, adx = self._calc(df)
        return {"overlays": {"Supertrend (up)": line.where(d == 1), "Supertrend (down)": line.where(d == -1)},
                "panels": {f"ADX {p['adx_len']}": {"values": adx, "levels": [float(p["adx_min"])] if float(p["adx_min"]) else [],
                                                   "range": [0, 60]},
                           "+DI / −DI": {"values": pdi - mdi, "levels": [0]}}}

    def explain_state(self, df, pip):
        p = self.params
        d, line, pdi, mdi, adx = self._calc(df)
        c = df["close"].iloc[-1]
        dirn = "UP" if d.iloc[-1] == 1 else "DOWN"
        lines = [f"Supertrend({p['st_period']}, {p['st_mult']}) is {dirn}; its line is at {line.iloc[-1]:.5f} "
                 f"({abs(c - line.iloc[-1]) / pip:.1f} pips from the close). A close beyond it flips the trend and exits.",
                 f"ADX({p['adx_len']}) = {adx.iloc[-1]:.1f} ({'strong enough' if adx.iloc[-1] >= float(p['adx_min']) else 'too weak'}, "
                 f"needs ≥ {p['adx_min']}); +DI {pdi.iloc[-1]:.1f}, −DI {mdi.iloc[-1]:.1f}."]
        lines.append(f"Next signal: {'SELL' if dirn == 'UP' else 'BUY'} when Supertrend turns "
                     f"{'down' if dirn == 'UP' else 'up'} with ADX ≥ {p['adx_min']}"
                     f"{' and ' + ('−DI above +DI' if dirn == 'UP' else '+DI above −DI') if p['di_confirm'] else ''}.")
        return lines
