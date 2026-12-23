"""In-memory simulated broker with synthetic prices. Lets you run the whole app
(API, engine, trailing stops, dashboard) without an MT5 terminal."""
import threading
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from app.brokers.base import Broker
from app.models import TIMEFRAME_SECONDS, ClosedTrade, OrderResult, PendingOrder, Position, Side, SymbolInfo, Tick

_BASE_PRICE = {"EURUSD": 1.08, "GBPUSD": 1.27, "USDJPY": 150.0, "AUDUSD": 0.66,
               "USDCHF": 0.88, "USDCAD": 1.36, "XAUUSD": 2000.0}


class PaperBroker(Broker):
    name = "paper"

    def __init__(self, balance: float = 10_000.0, spread_pips: float = 1.0, seed: int = 42):
        self._rng = np.random.default_rng(seed)
        self._lock = threading.RLock()
        self._balance = balance
        self._spread_pips = spread_pips
        self._bars: dict[tuple[str, str], pd.DataFrame] = {}
        self._last_price: dict[str, float] = {}
        self._positions: dict[int, Position] = {}
        self._closed: list[ClosedTrade] = []
        self._orders: dict[int, PendingOrder] = {}
        self._next_ticket = 1

    def connect(self) -> None:
        pass

    # ---------- helpers ----------
    def symbol_info(self, symbol: str) -> SymbolInfo:
        symbol = symbol.strip().upper()
        digits = 2 if symbol.startswith("XAU") else 3 if "JPY" in symbol else 5
        point = 10 ** -digits
        pip = point * 10 if digits in (3, 5) else point
        return SymbolInfo(symbol, digits, point, pip, 0.01, 100.0, 0.01, 0, 10.0)

    def _make_bars(self, start_price: float, start_idx: int, n: int, secs: int) -> pd.DataFrame:
        sigma = start_price * 0.0008 * np.sqrt(secs / 900)
        rows, price = [], start_price
        for k in range(n):
            path = price + np.cumsum(self._rng.normal(0, sigma / 2, 4))
            o, c = price, path[-1]
            rows.append((pd.Timestamp((start_idx + k) * secs, unit="s", tz="UTC"),
                         o, max(o, path.max()), min(o, path.min()), c, int(self._rng.integers(50, 500))))
            price = c
        return pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"]).set_index("time")

    def _series(self, symbol: str, timeframe: str) -> pd.DataFrame:
        symbol = symbol.strip().upper()
        secs = TIMEFRAME_SECONDS[timeframe]
        now_idx = int(time.time() // secs)         # index of the forming bar
        key = (symbol, timeframe)
        if key not in self._bars:
            base = self._last_price.get(symbol, _BASE_PRICE.get(symbol, 1.0))
            self._bars[key] = self._make_bars(base, now_idx - 2000, 2000, secs)
        df = self._bars[key]
        last_idx = int(df.index[-1].timestamp() // secs)
        if last_idx < now_idx - 1:
            new = self._make_bars(df["close"].iloc[-1], last_idx + 1, now_idx - 1 - last_idx, secs)
            df = self._bars[key] = pd.concat([df, new]).iloc[-5000:]
        return df

    # ---------- Broker API ----------
    def account_info(self) -> dict:
        with self._lock:
            floating = sum(p.profit for p in self._positions.values())
            return {"login": 0, "server": "paper", "currency": "USD", "balance": round(self._balance, 2),
                    "equity": round(self._balance + floating, 2), "margin": 0.0,
                    "margin_free": round(self._balance + floating, 2), "leverage": 100, "broker": self.name}

    def get_bars(self, symbol, timeframe, count) -> pd.DataFrame:
        with self._lock:
            return self._series(symbol, timeframe).iloc[-count:].copy()

    def get_tick(self, symbol) -> Tick:
        symbol = symbol.strip().upper()
        with self._lock:
            info = self.symbol_info(symbol)
            ref = self._last_price.get(symbol) or self._series(symbol, "M1")["close"].iloc[-1]
            bid = round(ref + self._rng.normal(0, info.pip * 0.5), info.digits)
            self._last_price[symbol] = bid
            ask = round(bid + self._spread_pips * info.pip, info.digits)
            self._mark(symbol, bid, ask, info)
            return Tick(bid, ask, datetime.now(timezone.utc))

    def _mark(self, symbol, bid, ask, info) -> None:
        """Fill pending orders that were reached, update floating P/L and trigger SL/TP for this symbol."""
        for o in list(self._orders.values()):
            if o.symbol != symbol:
                continue
            px = ask if o.side == Side.BUY else bid
            hit = (px <= o.price if (o.side == Side.BUY) == (o.kind == "limit") else px >= o.price)
            if hit:
                del self._orders[o.ticket]
                # a limit fills at its price (or better), a stop at the market once it is triggered
                fill = min(px, o.price) if o.side == Side.BUY and o.kind == "limit" else \
                    max(px, o.price) if o.kind == "limit" else px
                self._positions[o.ticket] = Position(o.ticket, symbol, o.side, o.volume, fill, o.sl, o.tp, 0.0,
                                                     o.magic, o.comment, datetime.now(timezone.utc))
        for p in list(self._positions.values()):
            if p.symbol != symbol:
                continue
            exit_px = bid if p.side == Side.BUY else ask
            sign = 1 if p.side == Side.BUY else -1
            p.profit = round(sign * (exit_px - p.open_price) / info.pip * info.pip_value_per_lot * p.volume, 2)
            hit_sl = p.sl and (exit_px <= p.sl if sign == 1 else exit_px >= p.sl)
            hit_tp = p.tp and (exit_px >= p.tp if sign == 1 else exit_px <= p.tp)
            if hit_sl or hit_tp:
                self._finalize(p, exit_px, "sl" if hit_sl else "tp")

    def _finalize(self, p: Position, price: float, reason: str) -> None:
        self._balance += p.profit
        del self._positions[p.ticket]
        self._closed.append(ClosedTrade(
            p.ticket, p.symbol, p.side, p.volume, p.open_time, datetime.now(timezone.utc),
            p.open_price, price, p.profit, 0.0, 0.0, p.magic, p.comment, reason))

    def positions(self, symbol=None, magic=None) -> list[Position]:
        with self._lock:
            for sym in {p.symbol for p in self._positions.values()}:
                self.get_tick(sym)
            return [p for p in self._positions.values()
                    if (symbol is None or p.symbol == symbol.strip().upper()) and (magic is None or p.magic == magic)]

    def market_order(self, symbol, side, volume, sl, tp, magic, comment="") -> OrderResult:
        symbol = symbol.strip().upper()
        with self._lock:
            t = self.get_tick(symbol)
            price = t.ask if side == Side.BUY else t.bid
            ticket = self._next_ticket
            self._next_ticket += 1
            self._positions[ticket] = Position(ticket, symbol, side, volume, price, sl, tp, 0.0,
                                               magic, comment, datetime.now(timezone.utc))
            return OrderResult(True, ticket, price, "filled (paper)")

    def pending_order(self, symbol, side, kind, price, volume, sl, tp, magic, comment="") -> OrderResult:
        symbol = symbol.strip().upper()
        with self._lock:
            ticket = self._next_ticket
            self._next_ticket += 1
            self._orders[ticket] = PendingOrder(ticket, symbol, side, kind, volume, price, sl, tp, magic, comment,
                                                datetime.now(timezone.utc))
            return OrderResult(True, ticket, price, f"{kind} order placed (paper)")

    def orders(self, symbol=None, magic=None) -> list[PendingOrder]:
        with self._lock:
            for sym in {o.symbol for o in self._orders.values()}:
                self.get_tick(sym)                      # fills the ones that were reached
            return [o for o in self._orders.values()
                    if (symbol is None or o.symbol == symbol.strip().upper()) and (magic is None or o.magic == magic)]

    def cancel_order(self, ticket) -> OrderResult:
        with self._lock:
            if self._orders.pop(int(ticket), None) is None:
                return OrderResult(False, ticket, None, "pending order not found (filled or cancelled?)")
            return OrderResult(True, ticket, None, "cancelled (paper)")

    def modify_sl_tp(self, position, sl, tp) -> OrderResult:
        with self._lock:
            p = self._positions.get(position.ticket)
            if not p:
                return OrderResult(False, position.ticket, None, "position not found")
            p.sl, p.tp = sl, tp
            return OrderResult(True, p.ticket, None, "modified (paper)")

    def close_position(self, position) -> OrderResult:
        with self._lock:
            p = self._positions.get(position.ticket)
            if not p:
                return OrderResult(False, position.ticket, None, "position not found")
            t = self.get_tick(p.symbol)  # refreshes p.profit (may also hit SL/TP)
            price = t.bid if p.side == Side.BUY else t.ask
            if p.ticket in self._positions:
                self._finalize(p, price, "manual")
            return OrderResult(True, p.ticket, price, "closed (paper)")

    def history(self, since) -> list[ClosedTrade]:
        with self._lock:
            return [c for c in self._closed if c.close_time >= since]
