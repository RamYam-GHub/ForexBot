"""Orders placed by hand from the Chart page: checks and the order plan (market or pending, SL/TP, $ risk)."""
from app.models import Side, SymbolInfo, Tick


def _r(x: float | None, digits: int) -> float | None:
    return None if x is None else round(float(x), digits)


def plan_order(info: SymbolInfo, tick: Tick, side: Side, order_type: str, entry: float | None,
               sl: float | None, tp: float | None, volume: float) -> dict:
    """Validate a manual order and work out what will be sent. Raises ValueError with a readable message."""
    d = info.digits
    if order_type not in ("market", "pending"):
        raise ValueError("Order type must be market or pending")
    buy = side == Side.BUY

    # lot size: a multiple of the broker's step, inside its limits
    step = info.volume_step or 0.01
    lots = round(round(float(volume) / step) * step, 8)
    if lots < info.volume_min - 1e-9:
        raise ValueError(f"Lots {volume} is below the broker minimum {info.volume_min}")
    if lots > info.volume_max + 1e-9:
        raise ValueError(f"Lots {volume} is above the broker maximum {info.volume_max}")
    if abs(lots - float(volume)) > 1e-9:
        raise ValueError(f"Lots must be a multiple of {step} (e.g. {lots})")

    market_px = tick.ask if buy else tick.bid        # the price a market order fills at
    min_dist = (info.stops_level_points or 0) * info.point
    kind = None
    if order_type == "market":
        px = market_px
    else:
        if not entry or entry <= 0:
            raise ValueError("Set the entry price for a pending order")
        px = _r(entry, d)
        if abs(px - market_px) < info.point / 2:
            raise ValueError("The entry is at the current price: use a market order instead")
        # BUY below the ask = buy limit, above = buy stop; SELL above the bid = sell limit, below = sell stop
        kind = ("limit" if px < market_px else "stop") if buy else ("limit" if px > market_px else "stop")
        if min_dist and abs(px - market_px) < min_dist:
            raise ValueError(f"The entry must be at least {min_dist / info.pip:.1f} pips from the current price "
                             f"(broker minimum)")

    sl, tp = _r(sl, d), _r(tp, d)
    if sl is not None and sl <= 0:
        sl = None
    if tp is not None and tp <= 0:
        tp = None
    if sl is not None and (sl >= px if buy else sl <= px):
        raise ValueError(f"The stop loss must be {'below' if buy else 'above'} the entry price for a "
                         f"{'BUY' if buy else 'SELL'}")
    if tp is not None and (tp <= px if buy else tp >= px):
        raise ValueError(f"The take profit must be {'above' if buy else 'below'} the entry price for a "
                         f"{'BUY' if buy else 'SELL'}")
    if order_type == "market":
        # a market order is checked against the price its SL / TP will be triggered by (bid for BUY, ask for SELL)
        exit_px = tick.bid if buy else tick.ask
        if sl is not None and (sl >= exit_px if buy else sl <= exit_px):
            raise ValueError("The stop loss is already past the current price")
        if tp is not None and (tp <= exit_px if buy else tp >= exit_px):
            raise ValueError("The take profit is already past the current price")
    for name, lvl in (("stop loss", sl), ("take profit", tp)):
        if lvl is not None and min_dist and abs(lvl - px) < min_dist:
            raise ValueError(f"The {name} must be at least {min_dist / info.pip:.1f} pips from the entry "
                             f"(broker minimum)")

    per_pip = info.pip_value_per_lot * lots
    sl_pips = abs(px - sl) / info.pip if sl is not None else None
    tp_pips = abs(tp - px) / info.pip if tp is not None else None
    return {
        "side": side.value, "type": order_type, "kind": kind, "entry": round(px, d), "sl": sl, "tp": tp,
        "volume": lots, "sl_pips": None if sl_pips is None else round(sl_pips, 1),
        "tp_pips": None if tp_pips is None else round(tp_pips, 1),
        "risk": None if sl_pips is None else round(sl_pips * per_pip, 2),
        "reward": None if tp_pips is None else round(tp_pips * per_pip, 2),
        "rr": round(tp_pips / sl_pips, 2) if sl_pips and tp_pips else None,
    }
