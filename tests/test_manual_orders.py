from datetime import datetime, timezone

import pytest

from app.brokers.paper_broker import PaperBroker
from app.config import Settings
from app.engine import TradingEngine
from app.manual_orders import plan_order
from app.models import MANUAL_MAGIC, Side, SymbolInfo, Tick
from app.storage import BotStore

INFO = SymbolInfo("XAUUSD", 2, 0.01, 0.1, 0.01, 100, 0.01, 0, 1.0)
TICK = Tick(2650.00, 2650.30, datetime.now(timezone.utc))


class Note:
    enabled = True

    def __init__(self):
        self.sent = []

    def send(self, text, dedupe_key=None, dedupe_seconds=900):
        self.sent.append(text)


def test_plan_market_buy_risk():
    p = plan_order(INFO, TICK, Side.BUY, "market", None, 2640.30, 2670.30, 0.01)
    assert p["entry"] == 2650.30 and p["kind"] is None
    assert p["sl_pips"] == 100 and p["tp_pips"] == 200 and p["rr"] == 2
    assert p["risk"] == 1.0 and p["reward"] == 2.0


@pytest.mark.parametrize("side,entry,kind", [(Side.BUY, 2640, "limit"), (Side.BUY, 2660, "stop"),
                                             (Side.SELL, 2660, "limit"), (Side.SELL, 2640, "stop")])
def test_plan_pending_kind(side, entry, kind):
    sl, tp = (entry - 5, entry + 10) if side == Side.BUY else (entry + 5, entry - 10)
    assert plan_order(INFO, TICK, side, "pending", entry, sl, tp, 0.02)["kind"] == kind


@pytest.mark.parametrize("args,msg", [
    ((Side.BUY, "market", None, 2655, None, 0.01), "below the entry"),
    ((Side.SELL, "market", None, None, 2660, 0.01), "below the entry"),
    ((Side.BUY, "market", None, None, None, 0.015), "multiple of"),
    ((Side.BUY, "market", None, None, None, 0.001), "below the broker minimum"),
    ((Side.BUY, "pending", None, None, None, 0.01), "entry price"),
])
def test_plan_rejects(args, msg):
    with pytest.raises(ValueError, match=msg):
        plan_order(INFO, TICK, *args)


def test_stops_level_enforced():
    info = SymbolInfo("XAUUSD", 2, 0.01, 0.1, 0.01, 100, 0.01, 500, 1.0)     # 5.00 minimum distance
    with pytest.raises(ValueError, match="at least 50.0 pips"):
        plan_order(info, TICK, Side.BUY, "market", None, 2648, None, 0.01)


def _engine(tmp_path):
    return TradingEngine(PaperBroker(), BotStore(tmp_path / "bots.json"),
                         Settings("paper", None, "", "", None, "", 1, tmp_path, 50, 5), Note())


def test_engine_market_and_pending(tmp_path):
    e = _engine(tmp_path)
    t = e.broker.get_tick("EURUSD")
    r = e.manual_order("EURUSD", Side.BUY, "market", None, round(t.bid - 0.0050, 5), round(t.ask + 0.0100, 5), 0.01)
    pos = e.broker.positions(magic=MANUAL_MAGIC)
    assert [p.ticket for p in pos] == [r["ticket"]] and pos[0].sl == r["sl"]
    # a buy limit far below the market waits as a pending order and can be cancelled
    lim = round(t.ask - 0.0200, 5)
    r2 = e.manual_order("EURUSD", Side.BUY, "pending", lim, lim - 0.0050, lim + 0.0100, 0.01)
    assert r2["kind"] == "limit" and [o.ticket for o in e.broker.orders(magic=MANUAL_MAGIC)] == [r2["ticket"]]
    e.cancel_manual_order(r2["ticket"])
    assert e.broker.orders() == []
    # check_only places nothing
    e.manual_order("EURUSD", Side.SELL, "market", None, None, None, 0.01, check_only=True)
    assert len(e.broker.positions()) == 1


def test_engine_refuses_when_halted(tmp_path):
    e = _engine(tmp_path)
    e.halted = True
    with pytest.raises(ValueError, match="halted"):
        e.manual_order("EURUSD", Side.BUY, "market", None, None, None, 0.01)


def test_paper_pending_fills_when_reached():
    b = PaperBroker()
    t = b.get_tick("EURUSD")
    r = b.pending_order("EURUSD", Side.BUY, "stop", t.ask + 0.00001, 0.01, None, None, MANUAL_MAGIC)
    b._last_price["EURUSD"] = t.bid + 0.0010       # price jumps above the stop
    b.get_tick("EURUSD")
    assert b.orders() == [] and [p.ticket for p in b.positions()] == [r.ticket]
