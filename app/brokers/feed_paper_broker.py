"""Paper (simulated) trading on REAL prices.

Orders, positions and P/L are simulated locally exactly like PaperBroker, but candles, ticks and
symbol details come from the market-data feed: the admin's MT5 account, reached through the gateway
(FEED_URL + FEED_KEY). Balance, open positions and closed trades are saved to PAPER_STATE_FILE so a
restart does not lose them.
"""
import json
import logging
import threading
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pandas as pd

from app.brokers.paper_broker import PaperBroker
from app.models import ClosedTrade, OrderResult, PendingOrder, Position, Side, SymbolInfo, Tick

log = logging.getLogger("feedpaper")


class FeedPaperBroker(PaperBroker):
    name = "paper"

    def __init__(self, feed_url: str, feed_key: str, state_file: Path | None = None, balance: float = 10_000.0):
        super().__init__(balance=balance)
        if not feed_url:
            raise RuntimeError("FEED_URL is not set: the paper account has no market-data feed")
        self._http = httpx.Client(base_url=feed_url.rstrip("/"), headers={"X-Feed-Key": feed_key}, timeout=20,
                                  # drop idle connections before the server's 5 s keep-alive timeout closes them
                                  limits=httpx.Limits(keepalive_expiry=2))
        self._state_file = state_file
        self._info: dict[str, SymbolInfo] = {}
        self._ticks: dict[str, tuple[float, Tick]] = {}
        self._bar_cache: dict[tuple, tuple[float, pd.DataFrame]] = {}
        self._http_lock = threading.Lock()
        self._load()

    # ---------- feed ----------
    def _get(self, path: str, **params):
        try:
            with self._http_lock:
                try:
                    r = self._http.get(path, params=params)
                except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError):
                    # a reused connection was closed by the server at the same moment: retry once on a fresh one
                    r = self._http.get(path, params=params)
        except httpx.HTTPError as e:
            raise RuntimeError(f"Market data feed unavailable ({e.__class__.__name__}). "
                               "The admin's MT5 account must be running.") from e
        if r.status_code != 200:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise RuntimeError(f"Market data feed: {detail}")
        return r.json()

    @staticmethod
    def _frame(d: dict) -> pd.DataFrame:
        df = pd.DataFrame({"open": d["o"], "high": d["h"], "low": d["l"], "close": d["c"], "volume": d["v"]},
                          index=pd.to_datetime(d["t"], unit="s", utc=True))
        df.index.name = "time"
        return df

    def symbol_info(self, symbol: str) -> SymbolInfo:
        key = symbol.strip().upper()
        if key not in self._info:
            self._info[key] = SymbolInfo(**self._get(f"/symbol/{symbol.strip()}"))
        return self._info[key]

    def get_bars(self, symbol, timeframe, count) -> pd.DataFrame:
        k = (symbol.strip().upper(), timeframe, int(count))
        hit = self._bar_cache.get(k)
        if hit and time.time() - hit[0] < 2:
            return hit[1].copy()
        df = self._frame(self._get("/bars", symbol=symbol.strip(), timeframe=timeframe, count=int(count)))
        self._bar_cache[k] = (time.time(), df)
        if len(self._bar_cache) > 200:
            self._bar_cache.pop(next(iter(self._bar_cache)))
        return df.copy()

    def get_bars_range(self, symbol, timeframe, start, end) -> pd.DataFrame:
        return self._frame(self._get("/bars_range", symbol=symbol.strip(), timeframe=timeframe,
                                     start=pd.Timestamp(start).isoformat(), end=pd.Timestamp(end).isoformat()))

    def market_book(self, symbol):
        return self._get(f"/book/{symbol.strip()}").get("book")

    def get_forming_bar(self, symbol, timeframe):
        d = self._get("/forming", symbol=symbol.strip(), timeframe=timeframe)
        if not d:
            return None
        d["time"] = pd.Timestamp(d["time"]).to_pydatetime()
        return d

    def get_tick(self, symbol) -> Tick:
        key = symbol.strip().upper()
        hit = self._ticks.get(key)
        if hit and time.time() - hit[0] < 1:
            t = hit[1]
        else:
            d = self._get(f"/tick/{symbol.strip()}")
            t = Tick(d["bid"], d["ask"], datetime.fromisoformat(d["time"]))
            self._ticks[key] = (time.time(), t)
        info = self.symbol_info(symbol)
        with self._lock:
            before = (len(self._closed), len(self._orders))
            self._mark(key, t.bid, t.ask, info)
            if (len(self._closed), len(self._orders)) != before:
                self._save()
        return t

    # ---------- orders (simulated) ----------
    def market_order(self, symbol, side, volume, sl, tp, magic, comment="") -> OrderResult:
        symbol = symbol.strip().upper()
        with self._lock:
            t = self.get_tick(symbol)
            price = t.ask if side == Side.BUY else t.bid
            ticket = self._next_ticket
            self._next_ticket += 1
            self._positions[ticket] = Position(ticket, symbol, side, volume, price, sl, tp, 0.0,
                                               magic, comment, datetime.now(timezone.utc))
            self._save()
            return OrderResult(True, ticket, price, "filled (paper)")

    def modify_sl_tp(self, position, sl, tp) -> OrderResult:
        r = super().modify_sl_tp(position, sl, tp)
        if r.ok:
            with self._lock:
                self._save()
        return r

    def pending_order(self, *a, **k) -> OrderResult:
        r = super().pending_order(*a, **k)
        with self._lock:
            self._save()
        return r

    def cancel_order(self, ticket) -> OrderResult:
        r = super().cancel_order(ticket)
        with self._lock:
            self._save()
        return r

    def close_position(self, position) -> OrderResult:
        r = super().close_position(position)
        with self._lock:
            self._save()
        return r

    # ---------- persistence ----------
    def _save(self) -> None:
        if not self._state_file:
            return
        data = {"balance": self._balance, "next_ticket": self._next_ticket,
                "positions": [p.to_dict() for p in self._positions.values()],
                "orders": [o.to_dict() for o in self._orders.values()],
                "closed": [c.to_dict() for c in self._closed[-5000:]]}
        tmp = self._state_file.with_suffix(".tmp")
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(self._state_file)
        except OSError as e:
            log.warning("could not save paper state: %s", e)

    def _load(self) -> None:
        if not self._state_file or not self._state_file.exists():
            return
        try:
            d = json.loads(self._state_file.read_text(encoding="utf-8"))
            self._balance = float(d.get("balance", self._balance))
            self._next_ticket = int(d.get("next_ticket", 1))
            for p in d.get("positions", []):
                p["side"] = Side(p["side"])
                p["open_time"] = datetime.fromisoformat(p["open_time"])
                self._positions[p["ticket"]] = Position(**p)
            for o in d.get("orders", []):
                o["side"] = Side(o["side"])
                o["time"] = datetime.fromisoformat(o["time"])
                self._orders[o["ticket"]] = PendingOrder(**o)
            for c in d.get("closed", []):
                c["side"] = Side(c["side"])
                c["open_time"] = datetime.fromisoformat(c["open_time"])
                c["close_time"] = datetime.fromisoformat(c["close_time"])
                self._closed.append(ClosedTrade(**c))
        except (OSError, ValueError, TypeError, KeyError) as e:
            log.warning("could not load paper state %s: %s", self._state_file, e)


def symbol_info_dict(info: SymbolInfo) -> dict:
    return asdict(info)
