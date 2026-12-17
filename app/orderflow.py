"""Free order-flow data for crypto symbols from Binance's public market-data API (no account, no key).

* Order book: BTCUSDT depth (1,000 levels each side), moved by the price difference to the broker's own quote
  so its levels line up with the chart, and grouped into round price steps.
* Buy / sell volume per candle: Binance klines carry the taker-buy volume, so delta = buy - sell is real traded
  flow, not an estimate.
* Footprint: the same taker volume from 1-second (or 1-minute) klines, so each candle's volume can be split by price.

Forex and gold have no public order book (no central exchange), so this only covers crypto pairs.
"""
from __future__ import annotations

import logging
import threading
import time

import httpx

log = logging.getLogger(__name__)

API = "https://data-api.binance.vision/api/v3"     # Binance's public market-data host
CRYPTO = ("BTC", "ETH", "SOL", "XRP", "LTC", "BNB", "DOGE", "ADA")
# chart timeframe -> Binance kline interval and how many of them make one chart candle. H4 uses 1h klines because
# MT5's H4 candles start at broker-server hours, not at Binance's 00/04/08 UTC.
INTERVAL = {"M1": ("1m", 1), "M5": ("5m", 1), "M15": ("15m", 1), "M30": ("30m", 1), "H1": ("1h", 1),
            "H4": ("1h", 4), "D1": ("1d", 1)}
STEP_CHOICES = (0.5, 1, 2, 5, 10, 20, 25, 50, 100, 250, 500)


def binance_pair(symbol: str) -> str | None:
    """BTCUSD, BTCUSDm, BTCUSD.a ... -> BTCUSDT; anything that isn't crypto against the dollar -> None."""
    u = "".join(ch for ch in symbol.upper() if ch.isalpha())
    for base in CRYPTO:
        if u.startswith(base) and u[len(base):len(base) + 3] == "USD":
            return base + "USDT"
    return None


def gold_pair(symbol: str) -> str | None:
    """XAUUSD, XAUUSDm, GOLD ... -> PAXGUSDT: Binance's gold-backed token (1 PAXG = 1 troy ounce), a free source of
    real buy / sell trades for gold. A different, much thinner market than spot gold, so it is a proxy only."""
    u = "".join(ch for ch in symbol.upper() if ch.isalpha())
    return "PAXGUSDT" if u.startswith("XAUUSD") or u.startswith("GOLD") else None


def book_step(lo: float, hi: float, target: int = 120) -> float:
    """A round price step that splits lo..hi into at most about `target` rows."""
    span = max(hi - lo, 1e-9)
    for s in STEP_CHOICES:
        if span / s <= target:
            return s
    return STEP_CHOICES[-1]


def group_book(bids: list, asks: list, shift: float) -> tuple[list[dict], float]:
    """Binance [[price, qty], ...] -> chart levels {price, volume, side}, moved by `shift` and grouped by price step.
    Bids round down and asks round up, so a group never crosses to the other side of the spread."""
    pb = [(float(p) + shift, float(q)) for p, q in bids]
    pa = [(float(p) + shift, float(q)) for p, q in asks]
    if not pb or not pa:
        return [], 0.0
    step = book_step(min(p for p, _ in pb), max(p for p, _ in pa))
    out: dict[tuple[str, float], float] = {}
    for side, rows, rnd in (("buy", pb, lambda p: (p // step) * step), ("sell", pa, lambda p: -((-p) // step) * step)):
        for p, q in rows:
            k = (side, round(rnd(p), 8))
            out[k] = out.get(k, 0.0) + q
    return [{"price": p, "volume": round(v, 6), "side": s} for (s, p), v in out.items()], step


# chart timeframe -> kline interval used for the footprint (about 60-900 klines per candle)
FOOT_INTERVAL = {"M1": ("1s", 1), "M5": ("1s", 1), "M15": ("1s", 1), "M30": ("1m", 60), "H1": ("1m", 60),
                 "H4": ("1m", 60), "D1": ("1m", 60)}


class Binance:
    def __init__(self) -> None:
        self._http = httpx.Client(timeout=8, headers={"User-Agent": "forex-bot/1.0"})
        self._lock = threading.Lock()
        self._cache: dict = {}

    def _get(self, key, ttl: float, fn):
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        val = fn()
        with self._lock:
            self._cache[key] = (time.time(), val)
        return val

    def depth(self, pair: str) -> dict:
        """Raw order book, kept 4 s (Binance counts request weight per minute; the chart polls every 2 s)."""
        def fetch():
            r = self._http.get(f"{API}/depth", params={"symbol": pair, "limit": 1000})
            r.raise_for_status()
            return r.json()
        return self._get(("depth", pair), 4, fetch)

    def book(self, pair: str, broker_mid: float | None) -> tuple[list[dict], dict]:
        d = self.depth(pair)
        if not d.get("bids") or not d.get("asks"):
            return [], {}
        mid = (float(d["bids"][0][0]) + float(d["asks"][0][0])) / 2
        shift = (broker_mid - mid) if broker_mid else 0.0
        levels, step = group_book(d["bids"], d["asks"], shift)
        return levels, {"source": f"Binance {pair}", "shift": round(shift, 2), "step": step, "mid": mid}

    def footprint(self, pair: str, timeframe: str, start: int, end: int) -> dict:
        """Klines (1 s for M1-M15 charts, 1 min above) from start to end (epoch seconds): time, high, low, close and
        taker buy / sell volume each. Fetched in blocks of 1,000 klines; finished blocks are kept an hour."""
        interval, sec = FOOT_INTERVAL[timeframe]
        block = 1000 * sec
        now = time.time()
        t, h, l, c, buy, sell = [], [], [], [], [], []
        for b0 in range(start // block * block, end, block):
            if b0 > now:
                break

            def fetch(b0=b0):
                r = self._http.get(f"{API}/klines", params={"symbol": pair, "interval": interval, "limit": 1000,
                                                           "startTime": b0 * 1000, "endTime": (b0 + block) * 1000 - 1})
                r.raise_for_status()
                return r.json()
            rows = self._get(("foot", pair, interval, b0), 3600 if b0 + block < now - 5 else 3, fetch)
            for k in rows:
                ts = k[0] // 1000
                if start <= ts < end and float(k[5]) > 0:
                    t.append(ts); h.append(float(k[2])); l.append(float(k[3])); c.append(float(k[4]))
                    buy.append(round(float(k[9]), 6)); sell.append(round(float(k[5]) - float(k[9]), 6))
        with self._lock:                                       # keep the cache from growing without limit
            if len(self._cache) > 600:
                for key in sorted(self._cache, key=lambda k: self._cache[k][0])[:200]:
                    self._cache.pop(key, None)
        proxy = pair == "PAXGUSDT"
        return {"source": f"Binance {pair}", "real": True, "proxy": proxy, "unit": pair[:-4],
                "detail": (f"gold-backed token, {interval} klines, taker buy / sell volume, moved onto your broker's price"
                           if proxy else f"{interval} klines, taker buy / sell volume"), "t": t, "h": h, "l": l, "c": c,
                "buy": buy, "sell": sell}

    def flow(self, pair: str, timeframe: str, bars: int) -> dict:
        """Taker buy and sell volume per Binance kline, enough to cover `bars` chart candles. Kept 15 s."""
        interval, per = INTERVAL[timeframe]
        need = min(max(bars, 50) * per, 5000)

        def fetch():
            rows, end = [], None
            while len(rows) < need:
                params = {"symbol": pair, "interval": interval, "limit": min(1000, need - len(rows))}
                if end is not None:
                    params["endTime"] = end
                r = self._http.get(f"{API}/klines", params=params)
                r.raise_for_status()
                chunk = r.json()
                if not chunk:
                    break
                rows = chunk + rows
                end = chunk[0][0] - 1
                if len(chunk) < params["limit"]:
                    break
            t = [k[0] // 1000 for k in rows]
            buy = [float(k[9]) for k in rows]                  # taker buy base-asset volume
            sell = [float(k[5]) - float(k[9]) for k in rows]   # the rest of the volume hit the bid
            return {"source": f"Binance {pair}", "interval": interval, "t": t,
                    "buy": [round(x, 6) for x in buy], "sell": [round(x, 6) for x in sell]}
        return self._get(("flow", pair, timeframe, need), 15, fetch)
