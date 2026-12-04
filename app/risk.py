import math
from datetime import datetime, timezone

from app.models import SymbolInfo


def normalize_volume(volume: float, info: SymbolInfo) -> float:
    step = info.volume_step or 0.01
    v = math.floor(volume / step + 1e-9) * step
    v = max(info.volume_min, min(info.volume_max, v))
    return round(v, 8)


def lots_for_risk(equity: float, risk_percent: float, sl_pips: float, info: SymbolInfo) -> float:
    """Lot size such that hitting the SL loses `risk_percent` % of equity."""
    if sl_pips <= 0 or info.pip_value_per_lot <= 0:
        return info.volume_min
    risk_money = equity * risk_percent / 100.0
    return normalize_volume(risk_money / (sl_pips * info.pip_value_per_lot), info)


class DailyLossGuard:
    """Halts trading when equity falls more than `max_loss_pct` below the day's starting equity (UTC day)."""

    def __init__(self, max_loss_pct: float):
        self.max_loss_pct = max_loss_pct
        self._day = None
        self.start_equity: float | None = None

    def breached(self, equity: float) -> bool:
        today = datetime.now(timezone.utc).date()
        if today != self._day:
            self._day, self.start_equity = today, equity
        if not self.max_loss_pct or not self.start_equity:
            return False
        return equity <= self.start_equity * (1 - self.max_loss_pct / 100.0)
