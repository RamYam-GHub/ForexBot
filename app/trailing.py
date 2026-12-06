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

