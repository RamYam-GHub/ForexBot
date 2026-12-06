from app.models import Side


def compute_trailing_sl(side: Side, entry: float, price: float, current_sl: float | None,
                        trail_dist: float, activation_dist: float, step: float) -> float | None:
    """Return a new stop-loss price, or None if the SL should not move.

    price must be the price the position would CLOSE at (bid for buys, ask for sells).
    All distances are in price units (pips * pip size).
    The SL only ever moves in the profitable direction.
    """
    if side == Side.BUY:
        if price - entry < activation_dist:
            return None
        new_sl = price - trail_dist
        if current_sl is None or new_sl >= current_sl + step:
            return new_sl
    else:
        if entry - price < activation_dist:
            return None
        new_sl = price + trail_dist
        if current_sl is None or new_sl <= current_sl - step:
            return new_sl
    return None


def money_to_price(amount: float, pip: float, pip_value_per_lot: float, lots: float) -> float:
    """Price distance that is worth `amount` in account currency for `lots` lots."""
    per_pip = pip_value_per_lot * lots
    return amount / per_pip * pip if per_pip > 0 else 0.0


def money_trailing_sl(side: Side, entry: float, price: float, current_sl: float | None, stops: dict,
                      pip: float, pip_value_per_lot: float, lots: float) -> float | None:
    """Dollar trailing: once profit reaches trail_start the SL locks trail_lock; each further trail_step of profit
    moves it by trail_step. Same rules as compute_trailing_sl, with the distances given in money."""
    start = stops.get("trail_start") or 0
    if start <= 0:
        return None
    conv = lambda m: money_to_price(m, pip, pip_value_per_lot, lots)  # noqa: E731
    return compute_trailing_sl(side, entry, price, current_sl, conv(start - stops.get("trail_lock", 0)),
                               conv(start), conv(stops.get("trail_step", 0)))
