"""MetaTrader 5 broker via the official `MetaTrader5` Python package (Windows only).

The MT5 terminal must be installed and running on the same machine (logged into
your Vantage account, with "Algo Trading" enabled).
"""
import logging
import re
import threading
import time as _time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pandas as pd

from app.brokers.base import Broker
from app.models import TIMEFRAME_SECONDS, ClosedTrade, OrderResult, PendingOrder, Position, Side, SymbolInfo, Tick

try:
    import MetaTrader5 as mt5
except ImportError:  # non-Windows or not installed
    mt5 = None

_TF_NAMES = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15",
             "M30": "TIMEFRAME_M30", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4",
             "D1": "TIMEFRAME_D1"}

log = logging.getLogger("mt5")


def server_time_converter(spec: str):
    """Return f(naive DatetimeIndex of MT5 server wall-clock times) -> tz-aware UTC DatetimeIndex.

    MT5 reports times in the broker's server time zone, not UTC. spec:
      "ny+7"   (default) New York time + 7h -> UTC+2 in winter, UTC+3 in summer. Used by Vantage and most
               MT5 brokers ("New York close" servers).
      "+02:00" / "-05" fixed offset from UTC
      "Europe/Athens" any IANA time zone name
    """
    spec = (spec or "ny+7").strip()
    if spec.lower() in ("ny+7", "auto"):
        def conv(naive: pd.DatetimeIndex) -> pd.DatetimeIndex:
            shifted = naive - pd.Timedelta(hours=7)
            utc = shifted.tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT").tz_convert("UTC")
            fallback = (naive - pd.Timedelta(hours=2)).tz_localize("UTC")  # DST-switch hour (market closed anyway)
            return utc.where(~utc.isna(), fallback)
        return conv
    m = re.fullmatch(r"([+-])(\d{1,2})(?::?(\d{2}))?", spec)
    if m:
        off = pd.Timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0)) * (1 if m.group(1) == "+" else -1)
        return lambda naive: (naive - off).tz_localize("UTC")
    return lambda naive: naive.tz_localize(spec, ambiguous="NaT", nonexistent="shift_forward").tz_convert("UTC")


# SYMBOL_FILLING_* flags in symbol_info().filling_mode
_FILL_FOK, _FILL_IOC = 1, 2

# DEAL_REASON_* values
_DEAL_REASONS = {0: "manual", 1: "mobile", 2: "web", 3: "expert", 4: "sl", 5: "tp", 6: "stop_out"}


class MT5Broker(Broker):
    name = "mt5"

    def __init__(self, login: int | None, password: str, server: str, path: str | None = None,
                 server_tz: str = "ny+7", portable: bool = False):
        if mt5 is None:
            raise RuntimeError("MetaTrader5 package not available. It is Windows-only: pip install MetaTrader5")
        self.login, self.password, self.server, self.path = login, password, server, path
        self.portable = portable
        # The MT5 package is not thread-safe: serialise every call.
        self._lock = threading.RLock()
        self._names: dict[str, str] = {}   # user-typed symbol -> real MT5 name
        self.server_tz = server_tz
        self._to_utc = server_time_converter(server_tz)

    # ---------- connection ----------
    def connect(self) -> None:
        with self._lock:
            kwargs = {}
            if self.path:
                kwargs["path"] = self.path
            if self.portable:
                kwargs["portable"] = True
            if self.login:
                kwargs.update(login=self.login, password=self.password, server=self.server)
            if not mt5.initialize(**kwargs):
                raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
            acct = mt5.account_info()
            if self.login and (acct is None or acct.login != self.login):
                # never trade on a different account than the one configured (e.g. terminal logged into another)
                got = acct.login if acct else None
                mt5.shutdown()
                raise RuntimeError(f"MT5 terminal is logged into account {got}, expected {self.login}")
            info = mt5.terminal_info()
            if info is not None and not info.trade_allowed:
                print("WARNING: 'Algo Trading' is disabled in the MT5 terminal - orders will be rejected.")
            self._check_server_tz()

    def _check_server_tz(self) -> None:
        """Warn if MT5_SERVER_TZ doesn't match the live server clock (only checkable while ticks are fresh)."""
        for sym in ("EURUSD", "XAUUSD", "GBPUSD"):
            t = mt5.symbol_info_tick(sym)
            if t is None or not t.time:
                continue
            raw = t.time - _time.time()                       # server wall clock - real UTC, in seconds
            rounded = round(raw / 1800) * 1800
            if abs(raw - rounded) > 120:
                return                                        # tick is stale (market closed): can't verify
            expected = (pd.Timestamp(t.time, unit="s") - self._dt(t.time).replace(tzinfo=None)).total_seconds()
            if abs(expected - rounded) >= 1800:
                log.warning("MT5 server clock is UTC%+.1fh but MT5_SERVER_TZ=%r gives UTC%+.1fh. Session times "
                            "will be wrong; set MT5_SERVER_TZ=%+03d:00 in .env", rounded / 3600, self.server_tz,
                            expected / 3600, rounded // 3600)
            else:
                log.info("MT5 server time = UTC%+.0fh (MT5_SERVER_TZ=%s) - OK", rounded / 3600, self.server_tz)
            return

    def _dt(self, server_epoch: float) -> datetime:
        """MT5 server-time epoch -> real UTC datetime."""
        return self._to_utc(pd.DatetimeIndex([pd.Timestamp(server_epoch, unit="s")]))[0].to_pydatetime()

    def shutdown(self) -> None:
        with self._lock:
            mt5.shutdown()

    def terminal_status(self) -> dict:
        """Connection + 'Algo Trading' switch of the terminal (shown on the admin dashboard)."""
        with self._lock:
            t = mt5.terminal_info()
            if t is None:
                return {"connected": False, "trade_allowed": False, "path": self.path}
            return {"connected": bool(t.connected), "trade_allowed": bool(t.trade_allowed), "path": t.path}

    # ---------- account / symbols ----------
    def account_info(self) -> dict:
        with self._lock:
            a = mt5.account_info()
            if a is None:
                raise RuntimeError(f"account_info failed: {mt5.last_error()}")
            return {"login": a.login, "server": a.server, "currency": a.currency,
                    "balance": a.balance, "equity": a.equity, "margin": a.margin,
                    "margin_free": a.margin_free, "leverage": a.leverage, "broker": self.name}

    def _resolve(self, symbol: str) -> str:
        """Map what the user typed to the broker's exact symbol name: case-insensitive,
        and tolerant of broker suffixes (e.g. 'xauusd' -> 'XAUUSD', 'eurusd' -> 'EURUSD+')."""
        symbol = symbol.strip()
        if symbol in self._names:
            return self._names[symbol]
        if mt5.symbol_info(symbol) is not None:
            name = symbol
        else:
            names = [s.name for s in (mt5.symbols_get() or ())]
            up = symbol.upper()
            exact = [n for n in names if n.upper() == up]
            prefixed = [n for n in names if n.upper().startswith(up)]
            if exact:
                name = exact[0]
            elif len(prefixed) == 1:
                name = prefixed[0]
            elif prefixed:
                raise RuntimeError(f"Symbol '{symbol}' is ambiguous in MT5: {', '.join(prefixed[:6])}. Use the exact name.")
            else:
                raise RuntimeError(f"Symbol '{symbol}' not found in MT5. Use the exact name from Market Watch.")
        self._names[symbol] = name
        return name

    def _select(self, symbol: str):
        name = self._resolve(symbol)
        if not mt5.symbol_select(name, True):
            raise RuntimeError(f"Symbol {name} cannot be selected in MT5: {mt5.last_error()}")
        s = mt5.symbol_info(name)
        if s is None:
            raise RuntimeError(f"symbol_info({name}) failed: {mt5.last_error()}")
        return s

    def symbol_info(self, symbol: str) -> SymbolInfo:
        with self._lock:
            s = self._select(symbol)
            pip = s.point * 10 if s.digits in (3, 5) else s.point
            pip_value = s.trade_tick_value * pip / s.trade_tick_size if s.trade_tick_size else 0.0
            return SymbolInfo(name=s.name, digits=s.digits, point=s.point, pip=pip,
                              volume_min=s.volume_min, volume_max=s.volume_max,
                              volume_step=s.volume_step, stops_level_points=s.trade_stops_level,
                              pip_value_per_lot=pip_value)

    # ---------- market data ----------
    def get_bars(self, symbol: str, timeframe: str, count: int) -> pd.DataFrame:
        with self._lock:
            s = self._select(symbol)
            tf = getattr(mt5, _TF_NAMES[timeframe])
            rates = mt5.copy_rates_from_pos(s.name, tf, 0, count + 1)
        if rates is None or len(rates) == 0:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        df = pd.DataFrame(rates)
        df["time"] = self._to_utc(pd.DatetimeIndex(pd.to_datetime(df["time"], unit="s")))  # server time -> UTC
        df = df.set_index("time").rename(columns={"tick_volume": "volume"})
        return df[["open", "high", "low", "close", "volume"]].iloc[:-1]  # drop the still-forming bar

    def get_bars_range(self, symbol: str, timeframe: str, start, end) -> pd.DataFrame:
        # MT5 bar times are server times: pad by a day each side, convert to UTC, then cut exactly.
        s0, e0 = pd.Timestamp(start), pd.Timestamp(end)
        with self._lock:
            s = self._select(symbol)
            rates = mt5.copy_rates_range(s.name, getattr(mt5, _TF_NAMES[timeframe]),
                                         (s0 - pd.Timedelta(days=1)).to_pydatetime(), (e0 + pd.Timedelta(days=1)).to_pydatetime())
        if rates is None or len(rates) == 0:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        df = pd.DataFrame(rates)
        df["time"] = self._to_utc(pd.DatetimeIndex(pd.to_datetime(df["time"], unit="s")))
        df = df.set_index("time").rename(columns={"tick_volume": "volume"})[["open", "high", "low", "close", "volume"]]
        closed = df.index + pd.Timedelta(seconds=TIMEFRAME_SECONDS[timeframe]) <= pd.Timestamp.now(tz="UTC")  # drop the forming bar
        return df[(df.index >= s0) & (df.index <= e0) & closed]

    def trade_stops(self, position_id: int) -> tuple[float | None, float | None]:
        # The position's opening order keeps the LAST SL/TP it had (after trailing / edits).
        with self._lock:
            orders = mt5.history_orders_get(position=position_id)
        if not orders:
            return None, None
        o = min(orders, key=lambda o: o.time_setup_msc)
        return (o.sl or None), (o.tp or None)

    def get_forming_bar(self, symbol: str, timeframe: str) -> dict | None:
        with self._lock:
            s = self._select(symbol)
            rates = mt5.copy_rates_from_pos(s.name, getattr(mt5, _TF_NAMES[timeframe]), 0, 1)
        if rates is None or len(rates) == 0:
            return None
        r = rates[0]
        t = self._to_utc(pd.DatetimeIndex(pd.to_datetime([int(r["time"])], unit="s")))[0]
        return {"time": t.isoformat(), "open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]), "volume": int(r["tick_volume"])}

    _BOOK_SIDE = {1: "sell", 2: "buy", 3: "sell", 4: "buy"}   # BOOK_TYPE_SELL, BUY, SELL_MARKET, BUY_MARKET

    def market_book(self, symbol: str) -> list[dict] | None:
        with self._lock:
            s = self._select(symbol)
            subs = self.__dict__.setdefault("_book_subs", {})
            if s.name not in subs:
                subs[s.name] = bool(mt5.market_book_add(s.name))    # subscribe once; False = no depth for it
            if not subs[s.name]:
                return None
            book = mt5.market_book_get(s.name)
        if book is None:
            return None
        return [{"price": float(b.price), "volume": float(getattr(b, "volume_dbl", 0) or b.volume),
                 "side": self._BOOK_SIDE.get(b.type, "buy")} for b in book]

    def get_ticks_range(self, symbol: str, start, end, limit: int = 400_000) -> pd.DataFrame:
        """Every quote change between start and end (UTC): columns bid, ask, indexed by UTC time. MT5 stores tick
        times in server time, so the window is moved by the server's UTC offset before asking for it."""
        s0, e0 = pd.Timestamp(start), pd.Timestamp(end)
        guess = (s0 + pd.Timedelta(hours=2)).tz_localize(None)
        off = guess - self._to_utc(pd.DatetimeIndex([guess]))[0].tz_localize(None)   # server time - UTC
        f = int((s0.tz_localize(None) + off).timestamp()) - 60
        t = int((e0.tz_localize(None) + off).timestamp()) + 60
        with self._lock:
            s = self._select(symbol)
            ticks = mt5.copy_ticks_range(s.name, f, t, mt5.COPY_TICKS_INFO)
        if ticks is None or len(ticks) == 0:
            return pd.DataFrame(columns=["bid", "ask"])
        df = pd.DataFrame(ticks[-limit:])
        df["time"] = self._to_utc(pd.DatetimeIndex(pd.to_datetime(df["time_msc"], unit="ms")))
        df = df.set_index("time")[["bid", "ask"]]
        return df[(df.index >= s0) & (df.index < e0)]

    def get_tick(self, symbol: str) -> Tick:
        with self._lock:
            s = self._select(symbol)
            t = mt5.symbol_info_tick(s.name)
        if t is None:
            raise RuntimeError(f"No tick for {symbol}: {mt5.last_error()}")
        return Tick(bid=t.bid, ask=t.ask, time=self._dt(t.time))

    # ---------- positions / orders ----------
    def positions(self, symbol: str | None = None, magic: int | None = None) -> list[Position]:
        with self._lock:
            raw = mt5.positions_get(symbol=self._resolve(symbol)) if symbol else mt5.positions_get()
        out = []
        for p in raw or ():
            if magic is not None and p.magic != magic:
                continue
            out.append(Position(
                ticket=p.ticket, symbol=p.symbol,
                side=Side.BUY if p.type == mt5.POSITION_TYPE_BUY else Side.SELL,
                volume=p.volume, open_price=p.price_open, sl=p.sl or None, tp=p.tp or None,
                profit=p.profit, magic=p.magic, comment=p.comment,
                open_time=self._dt(p.time)))
        return out

    @staticmethod
    def _filling(s) -> int:
        if s.filling_mode & _FILL_FOK:
            return mt5.ORDER_FILLING_FOK
        if s.filling_mode & _FILL_IOC:
            return mt5.ORDER_FILLING_IOC
        return mt5.ORDER_FILLING_RETURN

    @staticmethod
    def _result(r) -> OrderResult:
        if r is None:
            return OrderResult(False, None, None, f"order_send returned None: {mt5.last_error()}")
        ok = r.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL)
        return OrderResult(ok, r.order or None, r.price or None, f"{r.retcode} {r.comment}")

    def market_order(self, symbol, side, volume, sl, tp, magic, comment="") -> OrderResult:
        with self._lock:
            s = self._select(symbol)
            tick = mt5.symbol_info_tick(s.name)
            price = tick.ask if side == Side.BUY else tick.bid
            req = {
                "action": mt5.TRADE_ACTION_DEAL, "symbol": s.name, "volume": float(volume),
                "type": mt5.ORDER_TYPE_BUY if side == Side.BUY else mt5.ORDER_TYPE_SELL,
                "price": price,
                "sl": round(sl, s.digits) if sl else 0.0,
                "tp": round(tp, s.digits) if tp else 0.0,
                "deviation": 20, "magic": int(magic), "comment": comment[:31],
                "type_time": mt5.ORDER_TIME_GTC, "type_filling": self._filling(s),
            }
            return self._result(mt5.order_send(req))

    _PENDING_TYPES = None

    @classmethod
    def _pending_types(cls) -> dict:
        if cls._PENDING_TYPES is None:
            cls._PENDING_TYPES = {
                (Side.BUY, "limit"): mt5.ORDER_TYPE_BUY_LIMIT, (Side.BUY, "stop"): mt5.ORDER_TYPE_BUY_STOP,
                (Side.SELL, "limit"): mt5.ORDER_TYPE_SELL_LIMIT, (Side.SELL, "stop"): mt5.ORDER_TYPE_SELL_STOP}
        return cls._PENDING_TYPES

    def pending_order(self, symbol, side, kind, price, volume, sl, tp, magic, comment="") -> OrderResult:
        with self._lock:
            s = self._select(symbol)
            req = {
                "action": mt5.TRADE_ACTION_PENDING, "symbol": s.name, "volume": float(volume),
                "type": self._pending_types()[(side, kind)], "price": round(price, s.digits),
                "sl": round(sl, s.digits) if sl else 0.0,
                "tp": round(tp, s.digits) if tp else 0.0,
                "magic": int(magic), "comment": comment[:31],
                "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_RETURN,
            }
            r = mt5.order_send(req)
            if r is not None and r.retcode == mt5.TRADE_RETCODE_INVALID_FILL:   # some brokers want FOK/IOC here too
                req["type_filling"] = self._filling(s)
                r = mt5.order_send(req)
            return self._result(r)

    def orders(self, symbol=None, magic=None) -> list[PendingOrder]:
        with self._lock:
            raw = mt5.orders_get(symbol=self._resolve(symbol)) if symbol else mt5.orders_get()
        kinds = {v: k for k, v in self._pending_types().items()}
        out = []
        for o in raw or ():
            if (magic is not None and o.magic != magic) or o.type not in kinds:
                continue
            side, kind = kinds[o.type]
            out.append(PendingOrder(ticket=o.ticket, symbol=o.symbol, side=side, kind=kind,
                                    volume=o.volume_current, price=o.price_open, sl=o.sl or None, tp=o.tp or None,
                                    magic=o.magic, comment=o.comment, time=self._dt(o.time_setup)))
        return out

    def cancel_order(self, ticket) -> OrderResult:
        with self._lock:
            return self._result(mt5.order_send({"action": mt5.TRADE_ACTION_REMOVE, "order": int(ticket)}))

    def modify_sl_tp(self, position, sl, tp) -> OrderResult:
        with self._lock:
            s = self._select(position.symbol)
            req = {"action": mt5.TRADE_ACTION_SLTP, "position": position.ticket,
                   "symbol": position.symbol,
                   "sl": round(sl, s.digits) if sl else 0.0,
                   "tp": round(tp, s.digits) if tp else 0.0}
            return self._result(mt5.order_send(req))

    def close_position(self, position) -> OrderResult:
        with self._lock:
            s = self._select(position.symbol)
            tick = mt5.symbol_info_tick(position.symbol)
            buy = position.side == Side.BUY
            req = {
                "action": mt5.TRADE_ACTION_DEAL, "symbol": position.symbol,
                "volume": position.volume, "position": position.ticket,
                "type": mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY,
                "price": tick.bid if buy else tick.ask, "deviation": 20,
                "magic": position.magic, "comment": "close",
                "type_time": mt5.ORDER_TIME_GTC, "type_filling": self._filling(s),
            }
            return self._result(mt5.order_send(req))

    # ---------- history ----------
    def history(self, since: datetime) -> list[ClosedTrade]:
        # Pad the window: entries can be older than `since`, and MT5 deal times are
        # broker-server times, which can be a few hours ahead of UTC.
        with self._lock:
            deals = mt5.history_deals_get(since - timedelta(days=30),
                                          datetime.now(timezone.utc) + timedelta(days=1))
        if deals is None:
            raise RuntimeError(f"history_deals_get failed: {mt5.last_error()}")

        by_pos = defaultdict(list)
        for d in deals:
            if d.position_id and d.type in (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL):
                by_pos[d.position_id].append(d)

        out = []
        for pid, ds in by_pos.items():
            ins = [d for d in ds if d.entry == mt5.DEAL_ENTRY_IN]
            outs = [d for d in ds if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY)]
            if not ins or not outs:
                continue
            vin, vout = sum(d.volume for d in ins), sum(d.volume for d in outs)
            if vout + 1e-9 < vin:
                continue  # partially closed, still open
            last = max(outs, key=lambda d: d.time_msc)
            close_time = self._dt(last.time)
            if close_time < since:
                continue
            first = min(ins, key=lambda d: d.time_msc)
            commission = sum(d.commission + getattr(d, "fee", 0.0) for d in ds)
            swap = sum(d.swap for d in ds)
            out.append(ClosedTrade(
                position_id=pid, symbol=first.symbol,
                side=Side.BUY if first.type == mt5.DEAL_TYPE_BUY else Side.SELL,
                volume=vin,
                open_time=self._dt(first.time), close_time=close_time,
                open_price=sum(d.price * d.volume for d in ins) / vin,
                close_price=sum(d.price * d.volume for d in outs) / vout,
                profit=round(sum(d.profit for d in ds) + commission + swap, 2),
                commission=round(commission, 2), swap=round(swap, 2),
                magic=first.magic, comment=first.comment,
                reason=_DEAL_REASONS.get(last.reason, str(last.reason))))
        return sorted(out, key=lambda t: t.close_time)
