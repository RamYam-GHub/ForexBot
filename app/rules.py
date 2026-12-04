"""Generic trade-management rules shared by the live engine and the backtester."""
import re
from datetime import datetime

_HOURS = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def parse_hours(spec: str | None) -> tuple[int, int] | None:
    """'07:00-20:00' (UTC) -> (420, 1200) minutes. Wrapping windows like '22:00-06:00' are allowed."""
    if not spec:
        return None
    m = _HOURS.match(spec)
    if not m:
        raise ValueError(f"trade_hours {spec!r}: use HH:MM-HH:MM in UTC, e.g. 07:00-20:00")
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    if not (0 <= h1 < 24 and 0 <= h2 <= 24 and m1 < 60 and m2 < 60):
        raise ValueError(f"trade_hours {spec!r}: invalid time")
    a, b = h1 * 60 + m1, min(h2 * 60 + m2, 1440)
    if a == b:
        raise ValueError(f"trade_hours {spec!r}: start and end are equal")
    return a, b


def in_hours(window: tuple[int, int] | None, t: datetime) -> bool:
    if window is None:
        return True
    a, b = window
    m = t.hour * 60 + t.minute
    return a <= m < b if a < b else (m >= a or m < b)


def breakeven_sl(buy: bool, entry: float, price: float, current_sl: float | None, risk: float,
                 r_multiple: float, buffer: float = 0.0) -> float | None:
    """New SL at entry (+buffer in the trade's favour) once profit >= r_multiple x initial risk, else None."""
    if risk <= 0 or r_multiple <= 0:
        return None
    sign = 1 if buy else -1
    if sign * (price - entry) < r_multiple * risk:
        return None
    target = entry + sign * buffer
    if current_sl is not None and sign * (current_sl - target) >= 0:
        return None  # SL already at/beyond break-even
    return target
