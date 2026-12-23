from abc import ABC, abstractmethod
from typing import ClassVar

import pandas as pd

_REGISTRY: dict[str, type["Strategy"]] = {}


class Strategy(ABC):
    """Base class for all strategies.

    A strategy only decides *direction*: it returns one value per bar
      +1 = open BUY, -1 = open SELL, 0 = do nothing
    evaluated on the CLOSE of that bar. SL / TP / trailing / sizing are bot settings,
    so the exact same class is used for backtesting and live trading.
    """

    name: ClassVar[str]
    description: ClassVar[str] = ""
    default_params: ClassVar[dict] = {}
    # Shown in the dashboard's "Strategy details" panel (all optional)
    rules: ClassVar[list[str]] = []          # exactly how BUY / SELL signals are produced
    notes: ClassVar[list[str]] = []          # when it works well / badly, tuning tips
    param_info: ClassVar[dict[str, str]] = {}  # parameter -> meaning
    timeframes: ClassVar[list[str] | None] = None  # allowed timeframes (None = any)
    sets_own_stops: ClassVar[bool] = False         # True if generate_orders() supplies SL/TP prices
    multi_position: ClassVar[bool] = False         # True: several trades open at once (grid); backtests use the
                                                   # multi-position simulator with the bot's Max positions
    exit_at_bar_close: ClassVar[bool] = False      # True: the bot closes its trades at every candle close
                                                   # (a strategy may set it per instance from a param)
    guide_hide: ClassVar[list[str]] = []           # details-panel sections to leave out ("sltp_calc", "size", "trail")
    bot_defaults: ClassVar[dict] = {}              # bot settings the form fills in when this strategy is picked
    editable_defaults: ClassVar[bool] = False      # True: users may save their own default params (versioned)
    param_choices: ClassVar[dict[str, list]] = {}  # allowed values for text params (editor drop-downs)

    def __init__(self, **params):
        unknown = set(params) - set(self.default_params)
        if unknown:
            raise ValueError(f"Unknown params for {self.name}: {sorted(unknown)}")
        self.params = {**self.default_params, **params}

    @property
    def min_bars(self) -> int:
        """Bars of history needed before signals are valid."""
        return 200

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.Series: ...

    def generate_orders(self, df: pd.DataFrame) -> pd.DataFrame | None:
        """Optional. For strategies whose SL/TP are price levels (not fixed pips): return a DataFrame indexed
        like df with columns signal (+1/-1/0), sl, tp (prices) and optionally max_entry (worst acceptable
        entry price; NaN = no limit). Return None to use the bot's SL/TP pips."""
        return None

    def generate_exits(self, df: pd.DataFrame) -> pd.Series | None:
        """Optional exit rule, checked at each candle close: +1 = close BUY trades, -1 = close SELL trades,
        2 = close both, 0 = nothing. None = the strategy has no exit rule (only SL / TP / trailing / opposite)."""
        return None

    @property
    def has_exits(self) -> bool:
        return type(self).generate_exits is not Strategy.generate_exits

    def plan_stops(self, df: pd.DataFrame) -> dict | None:
        """Optional, for strategies with their own stops: SL / TP distances (price units) a trade entered now
        would get, plus a short "how" text, for the New bot form's trade plan. None = can't say in advance."""
        return None

    def indicators(self, df: pd.DataFrame) -> dict:
        """Series to draw in the details chart:
        {"overlays": {label: series on price scale},
         "panels": {label: {"values": series, "levels": [..], "range": [lo, hi]}}}"""
        return {"overlays": {}, "panels": {}}

    def chart_map(self, df: pd.DataFrame, pip: float) -> dict | None:
        """Optional price map for the Chart page: {"zones": [{lo, hi, label, color}], "levels": [{price, label,
        color}], "paths": [{label, color, pts: [[candles ahead, price], ...]}], "bars": candles ahead, "note"}."""
        return None

    def explain_state(self, df: pd.DataFrame, pip: float) -> list[str]:
        """Plain-English description of where the indicators are now and what the next signal needs."""
        return []


def register(cls: type[Strategy]) -> type[Strategy]:
    _REGISTRY[cls.name] = cls
    return cls


def strategy_class(name: str) -> type[Strategy]:
    if name not in _REGISTRY:
        raise ValueError(f"Unknown strategy {name!r}. Available: {sorted(_REGISTRY)}")
    return _REGISTRY[name]


def check_timeframe(name: str, timeframe: str) -> None:
    allowed = strategy_class(name).timeframes
    if allowed and timeframe not in allowed:
        raise ValueError(f"{name} only works on {'/'.join(allowed)} candles (you chose {timeframe}).")


def create_strategy(name: str, params: dict | None = None) -> Strategy:
    if name not in _REGISTRY:
        raise ValueError(f"Unknown strategy {name!r}. Available: {sorted(_REGISTRY)}")
    return _REGISTRY[name](**(params or {}))


def list_strategies() -> list[dict]:
    from app.strategies.advice import ADVICE  # per-timeframe recommendations (Timeframe tips tab)
    return [{"name": c.name, "description": c.description, "default_params": c.default_params,
             "rules": c.rules, "notes": c.notes, "param_info": c.param_info,
             "timeframes": c.timeframes, "sets_own_stops": c.sets_own_stops, "multi_position": c.multi_position,
             "exit_at_bar_close": c.exit_at_bar_close, "bot_defaults": c.bot_defaults, "guide_hide": c.guide_hide,
             "has_exits": c.generate_exits is not Strategy.generate_exits,
             "editable_defaults": c.editable_defaults, "param_choices": c.param_choices,
             "factory_params": c.default_params,
             "tf_advice": ADVICE.get(c.name, {}).get("tf", {}),
             "tf_advice_source": ADVICE.get(c.name, {}).get("source", ""),
             "improvements": ADVICE.get(c.name, {}).get("improvements", []),
             "tf_advice_by_symbol": ADVICE.get(c.name, {}).get("by_symbol", {})}
            for c in _REGISTRY.values()]


def symbol_advice(s: dict, symbol: str | None) -> tuple[dict, str]:
    """(timeframe tips, source note) for a symbol: its own tips when the strategy has them (a broker suffix such
    as BTCUSDm or BTCUSD.r still matches), otherwise the strategy's general tips."""
    sym = (symbol or "").strip().upper()
    for k, v in (s.get("tf_advice_by_symbol") or {}).items():
        if sym.startswith(k.upper()):
            return v.get("tf", {}), v.get("source", "")
    return s.get("tf_advice") or {}, s.get("tf_advice_source", "")
