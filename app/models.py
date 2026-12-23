from dataclasses import dataclass, asdict
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator, model_validator

TIMEFRAME_SECONDS = {
    "M1": 60, "M5": 300, "M15": 900, "M30": 1800,
    "H1": 3600, "H4": 14400, "D1": 86400,
}


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass
class SymbolInfo:
    name: str
    digits: int
    point: float
    pip: float                  # price size of 1 pip
    volume_min: float
    volume_max: float
    volume_step: float
    stops_level_points: int     # broker minimum SL/TP distance, in points
    pip_value_per_lot: float    # account-currency value of 1 pip for 1.0 lot


@dataclass
class Tick:
    bid: float
    ask: float
    time: datetime


@dataclass
class Position:
    ticket: int
    symbol: str
    side: Side
    volume: float
    open_price: float
    sl: float | None
    tp: float | None
    profit: float
    magic: int
    comment: str
    open_time: datetime

    def to_dict(self) -> dict:
        d = asdict(self)
        d["side"] = self.side.value
        d["open_time"] = self.open_time.isoformat()
        return d


# magic number of orders placed by hand from the Chart page (bots use 260001+, MT5 manual trades 0)
MANUAL_MAGIC = 990000


@dataclass
class PendingOrder:
    """A pending (limit / stop) order waiting at the broker for its entry price."""
    ticket: int
    symbol: str
    side: Side
    kind: str               # "limit" | "stop"
    volume: float
    price: float            # entry price
    sl: float | None
    tp: float | None
    magic: int
    comment: str
    time: datetime

    def to_dict(self) -> dict:
        d = asdict(self)
        d["side"] = self.side.value
        d["time"] = self.time.isoformat()
        return d


@dataclass
class ClosedTrade:
    position_id: int
    symbol: str
    side: Side
    volume: float
    open_time: datetime
    close_time: datetime
    open_price: float
    close_price: float
    profit: float           # net: profit + commission + swap + fees
    commission: float
    swap: float
    magic: int
    comment: str
    reason: str             # sl | tp | manual | expert | stop_out | ...

    def to_dict(self) -> dict:
        d = asdict(self)
        d["side"] = self.side.value
        d["open_time"] = self.open_time.isoformat()
        d["close_time"] = self.close_time.isoformat()
        return d


@dataclass
class OrderResult:
    ok: bool
    ticket: int | None
    price: float | None
    message: str


def drop_empty_required(cls, data):
    """An empty form field arrives as null: for a field that can't be empty, use its default instead of
    rejecting the request (e.g. a field hidden in the current "Stops in" mode that was left blank)."""
    if isinstance(data, dict):
        for k, f in cls.model_fields.items():
            if data.get(k, 0) is None and f.default is not None and not f.is_required():
                ann = str(f.annotation)
                if "None" not in ann and "Optional" not in ann:
                    data = {**data}
                    data.pop(k)
    return data


class BotSettings(BaseModel):
    """Everything a user edits for one bot (strategy + symbol + risk)."""

    _no_null = model_validator(mode="before")(classmethod(drop_empty_required))
    name: str = Field("My bot", min_length=1, max_length=80)
    symbol: str = Field("EURUSD", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._#+\-]+$")
    timeframe: str = Field("M15", pattern="^(M1|M5|M15|M30|H1|H4|D1)$")
    # How often the strategy runs. None = once per closed candle of `timeframe` (the backtest's behaviour).
    # Shorter than the timeframe = it also runs on the still-forming candle at every interval (faster entries,
    # but a signal can come and go before the candle closes).
    run_every: str | None = Field(None, pattern="^(M1|M5|M15|M30|H1|H4|D1)$")
    strategy: str = "sma_cross"
    params: dict = Field(default_factory=dict)
    lots: float = Field(0.01, gt=0)
    risk_percent: float | None = Field(None, gt=0, le=10,
                                       description="If set, lot size = risk % of equity at SL (overrides lots)")
    sl_pips: float = Field(20, gt=0)
    tp_pips: float | None = Field(40, gt=0)
    trail_pips: float | None = Field(15, gt=0, description="Trailing distance; empty = no trailing")
    trail_activation_pips: float = Field(10, ge=0, description="Profit needed before trailing starts")
    trail_step_pips: float = Field(1, ge=0, description="Min SL improvement per modification")
    # ATR trailing (any strategy, pip or $ mode): when set it replaces the trailing above. The SL follows
    # trail_atr x ATR(14) of the bot's timeframe behind the price, once profit reaches trail_atr_start x ATR.
    trail_atr: float | None = Field(None, gt=0, le=20, description="ATR trailing: distance in ATR(14); empty = off")
    trail_atr_start: float = Field(1.0, ge=0, le=20, description="ATR trailing starts after this many ATRs of profit")
    # --- stops in account currency instead of pips (stop_mode = "money") ---
    stop_mode: str = Field("pips", pattern="^(pips|money|atr)$",
                           description="pips: SL/TP/trailing use the pip fields; money: the $ fields below; "
                                       "atr: SL from ATR, TP from the risk-to-reward ratio, trailing in ATR from +R")
    # --- stops from volatility (stop_mode = "atr") ---
    # SL = sl_atr x ATR(atr_period) at entry; TP = rr x that distance; break-even at breakeven_r; once profit
    # reaches trail_start_r x the initial risk the SL trails trail_atr x ATR behind the best price, never backwards.
    atr_period: int = Field(14, ge=2, le=100, description="ATR length (candles) for ATR stops")
    sl_atr: float = Field(1.5, gt=0, le=20, description="ATR stops: SL distance in ATR")
    rr: float | None = Field(2.0, gt=0, le=20, description="ATR stops: TP = rr x the SL distance; empty = no TP")
    trail_start_r: float | None = Field(1.5, ge=0, le=20,
                                        description="ATR stops: trailing starts at this many R of profit; empty = off")
    sl_money: float = Field(5, gt=0, description="Loss at the stop loss, in account currency, at the bot's lot size")
    tp_money: float | None = Field(None, gt=0, description="Profit at the take profit; empty = no TP")
    trail_start_money: float | None = Field(None, gt=0, description="Profit that starts the trailing stop; empty = off")
    trail_lock_money: float = Field(0, ge=0, description="Profit the SL locks when trailing starts")
    trail_step_money: float = Field(0, ge=0, description="Each further profit step moves the SL by this much")
    max_positions: int = Field(1, ge=1, description="Max open positions of this bot at once (both directions)")
    close_on_opposite: bool = True
    # --- optional trade-management rules (any strategy) ---
    trade_hours: str | None = Field(None, description="Only open trades inside this UTC window, e.g. 07:00-20:00")
    max_hold_bars: int | None = Field(None, ge=1, description="Time stop: close a trade after this many candles")
    breakeven_r: float | None = Field(None, gt=0, description="Move SL to entry once profit >= this x initial risk")

    @field_validator("trade_hours")
    @classmethod
    def _check_hours(cls, v):
        if v in (None, ""):
            return None
        from app.rules import parse_hours
        parse_hours(v)
        return v.strip()


    @model_validator(mode="after")
    def _risk_only_without_money_stops(self):
        if self.stop_mode == "money" and self.risk_percent is not None:
            self.risk_percent = None        # $ stops fix the risk (SL $ at the lots): Risk % is not used
        return self

    @field_validator("trail_lock_money")
    @classmethod
    def _check_lock(cls, v, info):
        start = info.data.get("trail_start_money")
        if start and v >= start:
            raise ValueError("Trail lock $ must be less than Trail start $")
        return v


def resolve_stops(s: BotSettings, pip_value_per_lot: float, lots: float | None = None) -> BotSettings:
    """Copy of the settings with the pip fields worked out from the $ fields when stop_mode is "money"
    (at `lots`, default the bot's lots). Everything downstream (orders, trailing, backtests, charts) then uses pips.
    Trailing maps exactly: start $ -> activation, start - lock $ -> trailing distance, step $ -> step."""
    if s.stop_mode != "money":
        return s
    per_pip = pip_value_per_lot * (lots if lots is not None else s.lots)
    if per_pip <= 0:
        raise ValueError(f"No pip value for {s.symbol}: can't convert $ stops to pips")
    p = lambda m: round(m / per_pip, 2)  # noqa: E731
    start = s.trail_start_money
    return s.model_copy(update={
        "sl_pips": p(s.sl_money), "tp_pips": p(s.tp_money) if s.tp_money else None,
        "trail_pips": p(start - s.trail_lock_money) if start else None,
        "trail_activation_pips": p(start) if start else 0, "trail_step_pips": p(s.trail_step_money) if start else 0,
        "risk_percent": None})        # the $ stop already fixes the risk per trade


ATR_TRAIL_STEP = 0.1     # the ATR trailing SL moves in steps of at least 0.1 ATR (fewer broker modifications)


def atr_stops(s: BotSettings, atr_price: float | None, pip: float) -> BotSettings:
    """Copy of the settings with the pip fields worked out for stop_mode "atr" at the current ATR (price units):
    SL = sl_atr x ATR, TP = rr x SL, trailing trail_atr x ATR starting at trail_start_r x SL. stop_mode stays
    "atr" (the engine then measures the trailing start from each trade's real initial risk)."""
    if s.stop_mode != "atr":
        return s
    if not atr_price or atr_price != atr_price or pip <= 0:
        raise ValueError(f"ATR({s.atr_period}) of {s.symbol} {s.timeframe} is not available yet, so the ATR stops "
                         f"can't be set")
    a = atr_price / pip
    sl = round(s.sl_atr * a, 2)
    trail = bool(s.trail_atr) and s.trail_start_r is not None
    return s.model_copy(update={
        "sl_pips": sl, "tp_pips": round(s.rr * sl, 2) if s.rr else None,
        "trail_pips": round(s.trail_atr * a, 2) if trail else None,
        "trail_activation_pips": round(s.trail_start_r * sl, 2) if trail else 0,
        "trail_step_pips": round(ATR_TRAIL_STEP * a, 2) if trail else 0,
        "trail_atr": None})          # already turned into pips: atr_trail() must not redo it


def atr_trail(s: BotSettings, atr_price: float | None, pip: float) -> BotSettings:
    """Copy of the settings with the pip trailing worked out from the ATR trailing (trail_atr), for the current ATR
    in price units. Without trail_atr it returns s unchanged; without an ATR yet, trailing is off."""
    if not s.trail_atr:
        return s
    if not atr_price or atr_price != atr_price or pip <= 0:
        return s.model_copy(update={"trail_pips": None})
    a = atr_price / pip
    return s.model_copy(update={"trail_pips": round(s.trail_atr * a, 2),
                                "trail_activation_pips": round(s.trail_atr_start * a, 2),
                                "trail_step_pips": round(ATR_TRAIL_STEP * a, 2)})


class BotConfig(BotSettings):
    id: str
    magic: int
    enabled: bool = False
