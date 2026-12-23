"""Trade history: closed positions from the broker, enriched with bot names and pips, plus stats."""
from datetime import datetime

from app.brokers.base import Broker
from app.models import MANUAL_MAGIC, BotConfig, ClosedTrade, Side


def trade_pips(t: ClosedTrade, pip: float) -> float:
    sign = 1 if t.side == Side.BUY else -1
    return round(sign * (t.close_price - t.open_price) / pip, 1) if pip else 0.0


def build_history(broker: Broker, bots: list[BotConfig], since: datetime, until: datetime | None = None,
                  bot_id: str | None = None, symbol: str | None = None) -> dict:
    by_magic = {b.magic: b for b in bots}
    pips_cache: dict[str, float] = {}

    def pip_of(sym: str) -> float:
        if sym not in pips_cache:
            try:
                pips_cache[sym] = broker.symbol_info(sym).pip
            except Exception:
                pips_cache[sym] = 0.0
        return pips_cache[sym]

    rows = []
    for t in broker.history(since):
        if until and t.close_time > until:
            continue
        bot = by_magic.get(t.magic)
        if bot_id == "manual" and bot:
            continue
        if bot_id and bot_id != "manual" and (not bot or bot.id != bot_id):
            continue
        if symbol and t.symbol.upper() != symbol.upper():
            continue
        d = t.to_dict()
        d["bot_id"] = bot.id if bot else None
        d["bot_name"] = bot.name if bot else ("Manual (chart)" if t.magic == MANUAL_MAGIC else
                                              "Manual / other" if t.magic == 0 else f"magic {t.magic}")
        d["pips"] = trade_pips(t, pip_of(t.symbol))
        d["duration_min"] = round((t.close_time - t.open_time).total_seconds() / 60, 1)
        rows.append(d)

    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["bot_name"], []).append(r)
    return {"trades": rows, "summary": summarize(rows),
            "by_bot": [{"bot_name": k, **summarize(v)} for k, v in sorted(groups.items())]}


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {"trades": 0}
    profits = [r["profit"] for r in rows]
    wins = [p for p in profits if p > 0]
    losses = [p for p in profits if p <= 0]
    equity, peak, max_dd = 0.0, 0.0, 0.0
    for p in profits:
        equity += p
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    gross_loss = -sum(losses)
    return {
        "trades": len(rows),
        "win_rate_pct": round(100 * len(wins) / len(rows), 1),
        "net_profit": round(sum(profits), 2),
        "net_pips": round(sum(r["pips"] for r in rows), 1),
        "profit_factor": round(sum(wins) / gross_loss, 2) if gross_loss > 0 else None,
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0,
        "best": round(max(profits), 2),
        "worst": round(min(profits), 2),
        "max_drawdown": round(max_dd, 2),
        "commission": round(sum(r["commission"] for r in rows), 2),
        "swap": round(sum(r["swap"] for r in rows), 2),
    }
