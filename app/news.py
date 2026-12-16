"""Economic calendar: this week's events, each event's release history, and how gold / bitcoin moved after it.

Sources (public, cached on disk so they are fetched rarely):
  * the ForexFactory weekly calendar feed (nfs.faireconomy.media): this week's events, impact, forecast, previous
  * MQL5's economic calendar: the event's description and its past releases (actual / forecast / previous)
Market reaction comes from the broker's own M15 candles around each past release time.

A release is "better" when it beat the forecast (or the previous value when no forecast was published) in the
direction that is good for the currency: higher, except for unemployment / jobless claims / job cuts where lower is
better. Probabilities are plain frequencies over those past releases, so small samples are flagged.
"""
import difflib
import hashlib
import html as htmllib
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

log = logging.getLogger(__name__)

FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
MQL5 = "https://www.mql5.com/en/economic-calendar"
UA = {"User-Agent": "Mozilla/5.0 (economic-calendar reader)"}

# currency -> (MQL5 country slug, release time zone, the currency's main USD pair)
COUNTRY = {
    "USD": ("united-states", "America/New_York", None),
    "EUR": ("european-union", "Europe/Berlin", "EURUSD"),
    "GBP": ("united-kingdom", "Europe/London", "GBPUSD"),
    "JPY": ("japan", "Asia/Tokyo", "USDJPY"),
    "AUD": ("australia", "Australia/Sydney", "AUDUSD"),
    "CAD": ("canada", "America/Toronto", "USDCAD"),
    "CHF": ("switzerland", "Europe/Zurich", "USDCHF"),
    "NZD": ("new-zealand", "Pacific/Auckland", "NZDUSD"),
    "CNY": ("china", "Asia/Shanghai", None),
}
# euro-area national releases
EUR_NATIONS = {"German": ("germany", "Europe/Berlin"), "French": ("france", "Europe/Paris"),
               "Italian": ("italy", "Europe/Rome"), "Spanish": ("spain", "Europe/Madrid")}

# ForexFactory title -> MQL5 event name, where the two calendars word it differently
ALIASES = {
    "non-farm employment change": "nonfarm payrolls",
    "adp non-farm employment change": "adp nonfarm employment change",
    "federal funds rate": "fed interest rate decision",
    "unemployment claims": "initial jobless claims",
    "ism services pmi": "ism non-manufacturing pmi",
    "ism services prices": "ism non-manufacturing prices paid",
    "ism manufacturing prices": "ism manufacturing prices paid",
    "uom consumer sentiment": "michigan consumer sentiment",
    "uom inflation expectations": "michigan inflation expectations",
    "cb consumer confidence": "cb consumer confidence index",
    "empire state manufacturing index": "ny fed empire state manufacturing index",
    "philly fed manufacturing index": "philadelphia fed manufacturing index",
    "crude oil inventories": "eia crude oil stocks change",
    "natural gas storage": "eia natural gas storage change",
    "manufacturing pmi": "s&p global manufacturing pmi",
    "services pmi": "s&p global services pmi",
    "industrial production m/m": "fed industrial production m/m",
    "capacity utilization rate": "fed capacity utilization rate",
    "jolts job openings": "jolts job openings",
    "cb leading index m/m": "cb leading economic index m/m",
    "employment cost index q/q": "employment cost index q/q",
    "nonfarm productivity q/q": "nonfarm productivity q/q",
    "prelim gdp price index q/q": "gdp price index q/q",
    "gdp price index q/q": "gdp price index q/q",
    "fomc statement": "fomc statement",
    "fomc press conference": "fomc press conference",
    "fomc economic projections": "fomc economic projections",
}
PREFIXES = ("prelim ", "final ", "flash ", "revised ", "advance ", "second estimate ")
LOWER_IS_BETTER = ("unemployment", "jobless", "claims", "job cuts", "challenger", "inventories", "stocks change")
POLICY_WORDS = ("statement", "press conference", "projections", "policy", "rate decision",
                "cash rate", "overnight rate", "policy rate", "funds rate", "bank rate", "refinancing rate")
RATE_WORDS = ("cash rate", "overnight rate", "policy rate", "funds rate", "bank rate", "refinancing rate",
              "rate decision")
HORIZONS = [("15m", 15), ("1h", 60), ("4h", 240), ("1d", 1440)]
MAX_RELEASES = 40
HISTORY_YEARS = 4
BIG_MOVE = 2.0          # a first hour at least this many times the normal range for that hour = "big move"
# key events ranked every week, even when they are not on this week's calendar: (currency, title, local time)
CORE = [
    ("USD", "Non-Farm Employment Change", "08:30"), ("USD", "CPI m/m", "08:30"), ("USD", "Core CPI m/m", "08:30"),
    ("USD", "Federal Funds Rate", "14:00"), ("USD", "Core PCE Price Index m/m", "08:30"), ("USD", "PPI m/m", "08:30"),
    ("USD", "Retail Sales m/m", "08:30"), ("USD", "Unemployment Claims", "08:30"), ("USD", "Unemployment Rate", "08:30"),
    ("USD", "Average Hourly Earnings m/m", "08:30"), ("USD", "ADP Non-Farm Employment Change", "08:15"),
    ("USD", "ISM Manufacturing PMI", "10:00"), ("USD", "ISM Services PMI", "10:00"), ("USD", "JOLTS Job Openings", "10:00"),
    ("USD", "Advance GDP q/q", "08:30"), ("USD", "Prelim UoM Consumer Sentiment", "10:00"),
    ("USD", "CB Consumer Confidence", "10:00"), ("USD", "Core Retail Sales m/m", "08:30"),
]

_lock = threading.Lock()
_mem: dict = {}


class News:
    def __init__(self, data_dir: Path, broker):
        self.dir = Path(data_dir) / "news"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.broker = broker
        self._http = httpx.Client(headers=UA, timeout=25, follow_redirects=True)

    # ------------------------------------------------------------------ cached downloads
    def _cached(self, name: str, url: str, max_age: float) -> str | None:
        f = self.dir / name
        if f.exists() and time.time() - f.stat().st_mtime < max_age:
            return f.read_text(encoding="utf-8")
        try:
            r = self._http.get(url)
            if r.status_code == 404:
                f.write_text("", encoding="utf-8")       # remember "no such page" too
                return ""
            r.raise_for_status()
            f.write_text(r.text, encoding="utf-8")
            return r.text
        except httpx.HTTPError as e:
            log.warning("news: %s failed: %s", url, e)
            return f.read_text(encoding="utf-8") if f.exists() else None   # stale beats nothing

    # ------------------------------------------------------------------ the week
    def week(self, refresh: bool = False) -> dict:
        """This week's calendar. refresh=True re-downloads the feed now (at most once a minute) and re-checks results."""
        text = self._cached("ff_week.json", FF_URL, 60 if refresh else 30 * 60)
        if not text:
            raise RuntimeError("The economic calendar feed is not reachable right now")
        raw = json.loads(text)
        acts = self._actuals_file()
        now = pd.Timestamp.now(tz="UTC")
        events = []
        for e in raw:
            t = pd.Timestamp(e["date"]).tz_convert("UTC")
            eid = event_id(e)
            a = acts.get(eid) or {}
            events.append({
                "id": eid, "title": e["title"], "currency": e["country"], "impact": e["impact"],
                "time": t.isoformat(), "forecast": e.get("forecast") or "", "previous": e.get("previous") or "",
                "released": bool(t <= now), "actual": a.get("actual"), "result": a.get("result"), "vs": a.get("vs"),
            })
        events.sort(key=lambda x: x["time"])
        self._start_actuals(raw, refresh)
        f = self.dir / "ff_week.json"
        st = _mem.get("act_state", {})
        return {"events": events, "updated": datetime.fromtimestamp(f.stat().st_mtime, timezone.utc).isoformat(),
                "checking": bool(st.get("running")), "checked": st.get("ts")}

    # ------------------------------------------------------------------ results of released events
    def _actuals_file(self) -> dict:
        f = self.dir / "ff_actuals.json"
        try:
            return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except ValueError:
            return {}

    def _needs_actual(self, e: dict, acts: dict, now: pd.Timestamp) -> bool:
        t = pd.Timestamp(e["date"]).tz_convert("UTC")
        return (e["impact"] in ("High", "Medium") and "speaks" not in e["title"].lower()
                and now - timedelta(days=8) < t <= now - timedelta(minutes=2)
                and (acts.get(event_id(e)) or {}).get("actual") is None)

    def _start_actuals(self, raw: list[dict], refresh: bool) -> None:
        """Look up actual figures of released high/medium events on MQL5, in the background."""
        now = pd.Timestamp.now(tz="UTC")
        acts = self._actuals_file()
        todo = [e for e in raw if self._needs_actual(e, acts, now)]
        with _lock:
            st = _mem.setdefault("act_state", {"running": False, "last": 0, "ts": None})
            # without a manual refresh, re-check at most every 10 minutes
            if not todo or st["running"] or (not refresh and time.time() - st["last"] < 600):
                return
            st.update(running=True, last=time.time())
        threading.Thread(target=self._fill_actuals, args=(todo, refresh), daemon=True, name="news-actuals").start()

    def _fill_actuals(self, todo: list[dict], refresh: bool) -> None:
        st = _mem["act_state"]
        try:
            for e in todo:
                try:
                    m = self.match(e["title"], e["country"])
                    if m:   # the saved history has no result for this release yet: download it again
                        f = self.dir / f"hist_{m[0]}_{m[1]}.tsv"
                        if f.exists() and time.time() - f.stat().st_mtime > (120 if refresh else 1800):
                            f.unlink()
                    h = self._history(e)
                    if h["latest"]:
                        lt = dict(h["latest"])
                        if _num(e.get("forecast")) is not None:   # judge against this week's consensus forecast
                            lt["forecast"] = _num(e["forecast"])
                            lt["result"], lt["vs"] = classify(lt, h["lower_better"])
                        with _lock:
                            acts = self._actuals_file()
                            acts[event_id(e)] = {"actual": lt["actual"], "result": lt["result"], "vs": lt["vs"]}
                            (self.dir / "ff_actuals.json").write_text(json.dumps(acts), encoding="utf-8")
                except Exception as x:          # one bad event must not stop the rest
                    log.warning("news: result of %s failed: %s", e.get("title"), x)
        finally:
            st.update(running=False, ts=datetime.now(timezone.utc).isoformat())

    def find(self, eid: str) -> dict | None:
        if eid.startswith("core-"):                 # a key event that is not on this week's calendar
            try:
                cur, title, hhmm = CORE[int(eid[5:])]
            except (ValueError, IndexError):
                return None
            tz = ZoneInfo(COUNTRY[cur][1])
            h, m = map(int, hhmm.split(":"))
            ref = datetime.now(tz).replace(hour=h, minute=m, second=0, microsecond=0) - timedelta(days=3650)
            return {"title": title, "country": cur, "date": ref.isoformat(), "impact": "High", "forecast": "",
                    "previous": "", "core": True}
        text = self._cached("ff_week.json", FF_URL, 30 * 60)
        for e in json.loads(text or "[]"):
            if event_id(e) == eid:
                return e
        return None

    # ------------------------------------------------------------------ MQL5 matching
    def _country_index(self, slug: str) -> dict[str, str]:
        text = self._cached(f"mql5_{slug}.html", f"{MQL5}/{slug}", 7 * 86400) or ""
        out = {}
        for s, name in re.findall(rf'href="/en/economic-calendar/{slug}/([a-z0-9-]+)"[^>]*>([^<]+)<', text):
            out[_norm(htmllib.unescape(name))] = s
        return out

    def match(self, title: str, currency: str) -> tuple[str, str, str] | None:
        """(country slug, event slug, time zone) of the MQL5 event for a ForexFactory title, or None."""
        if currency not in COUNTRY:
            return None
        slug, tz, _ = COUNTRY[currency]
        t = title
        for nat, (nslug, ntz) in EUR_NATIONS.items():
            if currency == "EUR" and t.startswith(nat + " "):
                slug, tz, t = nslug, ntz, t[len(nat) + 1:]
        index = self._country_index(slug)
        if not index:
            return None
        n = re.sub(r" speaks$", " speech", _norm(t))
        cands = [n] + [n[len(p):] for p in PREFIXES if n.startswith(p)]
        cands += [ALIASES[c] for c in list(cands) if c in ALIASES]
        for c in cands:
            if c in index:
                return slug, index[c], tz
        best = difflib.get_close_matches(cands[-1], list(index), n=1, cutoff=0.86)
        if best:
            return slug, index[best[0]], tz
        if any(w in n for w in POLICY_WORDS):          # statements / press conferences: use the rate decision's dates
            rate = self._rate_slug(index)
            if rate:
                return slug, rate, tz
        return None

    @staticmethod
    def _rate_slug(index: dict[str, str]) -> str | None:
        return next((v for k, v in index.items() if "interest rate decision" in k), None)

    def _about(self, slug: str, ev: str) -> dict:
        text = self._cached(f"page_{slug}_{ev}.html", f"{MQL5}/{slug}/{ev}", 7 * 86400) or ""
        m = re.search(r'<meta name="description" content="([^"]*)"', text)
        desc = htmllib.unescape(m.group(1)) if m else ""
        desc = re.sub(r"^Overview with Chart & Report:\s*", "", desc)
        src = re.search(r"Source:\s*(?:<[^>]+>\s*)*([^<]+)<", text)
        sec = re.search(r"Sector:\s*(?:<[^>]+>\s*)*([^<]+)<", text)
        name = re.search(r"<h1[^>]*>([^<]+)</h1>", text)
        return {"description": desc.strip(), "source": htmllib.unescape(src.group(1)).strip() if src else "",
                "sector": htmllib.unescape(sec.group(1)).strip() if sec else "",
                "name": htmllib.unescape(name.group(1)).strip() if name else "",
                "url": f"{MQL5}/{slug}/{ev}"}

    def _releases(self, slug: str, ev: str) -> list[dict]:
        text = self._cached(f"hist_{slug}_{ev}.tsv", f"{MQL5}/{slug}/{ev}/export", 6 * 3600) or ""
        if not text.startswith("Date"):
            return []
        rows = []
        for line in text.strip().splitlines()[1:]:
            p = line.rstrip("\r").split("\t") + ["", "", ""]
            try:
                d = datetime.strptime(p[0].strip(), "%Y.%m.%d").date()
            except ValueError:
                continue
            rows.append({"date": d.isoformat(), "actual": _num(p[1]), "forecast": _num(p[2]), "previous": _num(p[3])})
        return rows

    # ------------------------------------------------------------------ release history
    def _history(self, e: dict) -> dict:
        """MQL5 match + past releases (with UTC times and better/worse) for a calendar event dict."""
        when = pd.Timestamp(e["date"]).tz_convert("UTC")
        lower_better = any(w in e["title"].lower() for w in LOWER_IS_BETTER)
        h = {"matched": False, "lower_better": lower_better, "releases": [], "latest": None, "basis": None,
             "about": None, "slug": None}
        m = self.match(e["title"], e["country"])
        if not m:
            h["note"] = "No release history was found for this event."
            return h
        slug, ev, tz = m
        h.update(matched=True, slug=f"{slug}/{ev}", about=self._about(slug, ev))
        # release time of day in the country's own clock, from this week's listing (keeps DST right for old dates)
        local = when.tz_convert(ZoneInfo(tz))
        released = when <= pd.Timestamp.now(tz="UTC")
        cutoff = local.date().isoformat() if released else (local.date() - timedelta(days=1)).isoformat()
        if e.get("core"):
            cutoff = datetime.now(ZoneInfo(tz)).date().isoformat()
        rel = [r for r in self._releases(slug, ev) if r["date"] <= cutoff][:MAX_RELEASES + 1]
        rate = self._rate_slug(self._country_index(slug))
        title_n = _norm(e["title"])
        is_decision = any(w in title_n for w in RATE_WORDS)
        if rate and (ev == rate or not rel) and not is_decision and any(w in title_n for w in POLICY_WORDS):
            # a statement / press conference: same meetings as the rate decision, judged by the decision's result
            rel = [r for r in self._releases(slug, rate) if r["date"] <= cutoff][:MAX_RELEASES + 1]
            h["basis"] = "Dates and results of the same meetings' interest rate decision"
        now = pd.Timestamp.now(tz="UTC")
        for r in rel:
            d = datetime.fromisoformat(r["date"]).replace(hour=local.hour, minute=local.minute, tzinfo=ZoneInfo(tz))
            r["time"] = pd.Timestamp(d).tz_convert("UTC").isoformat()
            r["result"], r["vs"] = classify(r, lower_better)
        rel = [r for r in rel if pd.Timestamp(r["time"]) <= now]
        if rel and not e.get("core") and rel[0]["date"] == local.date().isoformat():   # this week's release is out
            first = rel.pop(0)
            h["latest"] = first if first["actual"] is not None else None
        h["releases"] = rel[:MAX_RELEASES]
        if not h["releases"]:
            h["note"] = "MQL5 lists no past releases for this event."
        return h

    # ------------------------------------------------------------------ details
    def details(self, eid: str, symbols: list[str]) -> dict:
        e = self.find(eid)
        if not e:
            raise KeyError("This event is no longer in this week's calendar")
        cur = e["country"]
        pair = COUNTRY.get(cur, (None, None, None))[2]
        syms = list(dict.fromkeys(symbols + ([pair] if pair else [])))
        h = self._history(e)
        lower_better = h["lower_better"]
        out = {"id": eid, "title": e["title"], "currency": cur, "impact": e["impact"],
               "time": pd.Timestamp(e["date"]).tz_convert("UTC").isoformat(), "upcoming": not e.get("core"),
               "forecast": e.get("forecast") or "", "previous": e.get("previous") or "", "symbols": syms,
               "lower_is_better": lower_better, "impacts": impacts(e["title"], cur, lower_better, pair),
               "about": h["about"], "releases": [], "outlook": [], "matched": h["matched"], "has_values": False,
               "latest": h["latest"], "basis": h["basis"], "note": h.get("note")}
        rel = h["releases"]
        if not rel:
            return out
        out["has_values"] = any(r["actual"] is not None for r in rel)
        times = [pd.Timestamp(r["time"]) for r in rel]
        for s in syms:
            for r, mv in zip(rel, self._reactions(s, times)):
                r.setdefault("moves", {})[s] = mv
        out["releases"] = rel
        out["outlook"] = outlook(rel, syms, out["has_values"])
        f, p = _num(e.get("forecast")), _num(e.get("previous"))
        out["expected"] = None
        if f is not None and p is not None:
            out["expected"] = ("better" if (f < p if lower_better else f > p) else
                               "worse" if (f > p if lower_better else f < p) else "inline")
        return out

    # ------------------------------------------------------------------ candles
    def _long(self, symbol: str) -> pd.DataFrame:
        """M15 candles for the last HISTORY_YEARS years, fetched once and kept for a few hours."""
        key = ("long", symbol)
        with _lock:
            hit = _mem.get(key)
            if hit and time.time() - hit[0] < 4 * 3600:
                return hit[1]
        end = pd.Timestamp.now(tz="UTC")
        try:
            df = self.broker.get_bars_range(symbol, "M15", end - pd.Timedelta(days=365 * HISTORY_YEARS), end)
        except Exception as e:                  # unknown symbol on this broker, terminal offline ...
            log.info("news: no %s candles: %s", symbol, e)
            df = pd.DataFrame()
        with _lock:
            _mem[key] = (time.time(), df)
            _mem.pop(("base", symbol), None)
        return df

    def _reactions(self, symbol: str, times: list[pd.Timestamp]) -> list[dict | None]:
        df = self._long(symbol)
        return [reaction(df, t) for t in times] if not df.empty else [None] * len(times)

    def baseline(self, symbol: str) -> dict[int, float]:
        """Median first-hour range (% of price) of an ordinary hour, per UTC hour of day."""
        with _lock:
            hit = _mem.get(("base", symbol))
        if hit:
            return hit
        b = hourly_baseline(self._long(symbol))
        with _lock:
            _mem[("base", symbol)] = b
        return b

    # ------------------------------------------------------------------ impact ranking
    def ranking(self, symbols: list[str]) -> dict:
        """Ranked list (cached 12 h, built in the background): which events move the market most, how often."""
        f = self.dir / "ranking.json"
        with _lock:
            st = _mem.setdefault("rank_state", {"running": False, "done": 0, "total": 0, "error": None})
            cached = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
            stale = not cached or time.time() - cached.get("ts", 0) > 12 * 3600 or cached.get("symbols") != symbols
            if stale and not st["running"]:
                st.update(running=True, done=0, total=0, error=None)
                threading.Thread(target=self._build_ranking, args=(symbols,), daemon=True, name="news-rank").start()
            return {"running": st["running"], "done": st["done"], "total": st["total"], "error": st["error"],
                    **(cached or {"items": [], "ts": None, "symbols": symbols})}

    def _candidates(self) -> list[dict]:
        out, seen = [], set()
        try:
            week = json.loads(self._cached("ff_week.json", FF_URL, 30 * 60) or "[]")
        except ValueError:
            week = []
        now = pd.Timestamp.now(tz="UTC")
        for e in sorted(week, key=lambda x: x["date"]):
            if e["impact"] not in ("High", "Medium") or "speaks" in e["title"].lower():
                continue
            k = (e["country"], e["title"])
            if k in seen:
                continue
            seen.add(k)
            out.append({**e, "id": event_id(e), "next": pd.Timestamp(e["date"]).tz_convert("UTC").isoformat()
                        if pd.Timestamp(e["date"]) > now else None})
        for i, (cur, title, _) in enumerate(CORE):
            if (cur, title) not in seen:
                seen.add((cur, title))
                out.append({**self.find(f"core-{i}"), "id": f"core-{i}", "next": None})
        return out

    def _build_ranking(self, symbols: list[str]) -> None:
        st = _mem["rank_state"]
        try:
            cands = self._candidates()
            st["total"] = len(cands)
            base = {s: self.baseline(s) for s in symbols}
            items, done_slugs = [], {}
            for e in cands:
                h = self._history(e)
                st["done"] += 1
                if not h["releases"] or h["basis"]:
                    continue                       # no history, or a press conference that repeats the decision
                if h["slug"] in done_slugs:        # e.g. "Prelim" and "Final" of the same release
                    continue
                times = [pd.Timestamp(r["time"]) for r in h["releases"]]
                same = (e["country"], tuple(times[:3]))      # released together (NFP + unemployment rate + ...)
                twin = next((it for it in items if it["_key"] == same), None)
                if twin:
                    twin["also"].append(e["title"])
                    done_slugs[h["slug"]] = True
                    continue
                per = {s: impact_stats(self._reactions(s, times), times, base[s]) for s in symbols}
                score = impact_score(per)
                if score is None:
                    continue
                done_slugs[h["slug"]] = True
                items.append({"id": e["id"], "title": e["title"], "currency": e["country"], "impact": e["impact"],
                              "next": e.get("next"), "releases": len(times), "score": score, "symbols": per,
                              "time_utc": times[0].strftime("%H:%M"), "also": [], "_key": same})
            items.sort(key=lambda x: -x["score"])
            for i, it in enumerate(items, 1):
                it["rank"] = i
                del it["_key"]
            (self.dir / "ranking.json").write_text(json.dumps(
                {"ts": time.time(), "symbols": symbols, "items": items}), encoding="utf-8")
        except Exception as e:                     # keep the old list; show the reason
            log.exception("news ranking failed")
            st["error"] = str(e)
        finally:
            st["running"] = False


    # ------------------------------------------------------------------ chart markers
    def markers(self, currencies: list[str], start: float, end: float) -> dict:
        """News releases between two unix times, for marking on the price chart.

        This week's calendar (all impacts, with results once known) plus the past releases of the high / medium
        events and the key US releases. The past part is built in the background and kept for 6 hours."""
        f = self.dir / "markers.json"
        with _lock:
            st = _mem.setdefault("mark_state", {"running": False})
            cached = _mem.get("markers")
            if cached is None and f.exists():
                try:
                    cached = _mem["markers"] = json.loads(f.read_text(encoding="utf-8"))
                except ValueError:
                    cached = None
            if (not cached or time.time() - cached.get("ts", 0) > 6 * 3600) and not st["running"]:
                st["running"] = True
                threading.Thread(target=self._build_markers, daemon=True, name="news-markers").start()
            past = list((cached or {}).get("items", []))
        cur = set(currencies)
        out, seen = [], set()
        try:
            week = self.week()["events"]
        except Exception:                          # calendar feed down: past releases still help
            week = []
        for e in week:
            k = (e["currency"], e["title"], e["time"])
            seen.add(k)
            out.append({**e, "impact": "Holiday" if e["impact"] == "Non-Economic" else e["impact"], "week": True})
        for r in past:
            if (r["currency"], r["title"], r["time"]) not in seen:
                out.append(r)
        out = [m for m in out if (not cur or m["currency"] in cur)
               and start <= pd.Timestamp(m["time"]).timestamp() <= end]
        out.sort(key=lambda m: m["time"])
        return {"items": out, "building": st["running"]}

    def _build_markers(self) -> None:
        try:
            items, seen = [], set()
            for e in self._candidates():
                try:
                    h = self._history(e)
                except Exception as x:
                    log.warning("news markers: %s failed: %s", e.get("title"), x)
                    continue
                for r in h["releases"]:
                    if (h["slug"], r["time"]) in seen:      # "Prelim" and "Revised" can share one history
                        continue
                    seen.add((h["slug"], r["time"]))
                    items.append({"id": e["id"], "title": e["title"], "currency": e["country"], "impact": e["impact"],
                                  "time": r["time"], "actual": r["actual"], "forecast": r["forecast"],
                                  "previous": r["previous"], "result": r["result"], "vs": r["vs"],
                                  "basis": bool(h["basis"])})
            data = {"ts": time.time(), "items": items}
            (self.dir / "markers.json").write_text(json.dumps(data), encoding="utf-8")
            with _lock:
                _mem["markers"] = data
        except Exception:
            log.exception("news markers failed")
        finally:
            _mem["mark_state"]["running"] = False


# ====================================================================== pure helpers (tested)
def event_id(e: dict) -> str:
    return hashlib.sha1(f"{e['country']}|{e['title']}|{e['date']}".encode()).hexdigest()[:12]


def _norm(s: str) -> str:
    s = htmllib.unescape(s).lower().replace("–", "-")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _num(v) -> float | None:
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    m = re.match(r"^([-+]?\d*\.?\d+)\s*([%KMBT]?)", s)
    if not m:
        return None
    return float(m.group(1))             # units (%, K, M, B) are the same within one event, so drop them


def classify(r: dict, lower_better: bool) -> tuple[str | None, str | None]:
    """'better' / 'worse' / 'inline' for the currency, and what it was compared with."""
    a = r.get("actual")
    if a is None:
        return None, None
    ref, vs = (r["forecast"], "forecast") if r.get("forecast") is not None else (r.get("previous"), "previous")
    if ref is None:
        return None, None
    if abs(a - ref) < 1e-12:
        return "inline", vs
    up = a > ref
    return ("better" if up != lower_better else "worse"), vs


def reaction(df: pd.DataFrame, t: pd.Timestamp) -> dict | None:
    """Price change from just before the release to 15 min / 1 h / 4 h / 1 day after, plus the first hour's range."""
    if df.empty:
        return None
    end = df.index + pd.Timedelta(minutes=15)

    def price_at(x):                     # close of the last candle that finished by x
        k = end.searchsorted(x, side="right") - 1
        return None if k < 0 else float(df["close"].iloc[k])

    p0 = price_at(t)
    if p0 is None or (t - df.index[max(0, end.searchsorted(t, side="right") - 1)]) > pd.Timedelta(hours=1):
        return None                      # no candles right before the release (market closed / no history)
    out = {"p0": p0}
    for name, mins in HORIZONS:
        x = t + pd.Timedelta(minutes=mins)
        if x > df.index[-1] + pd.Timedelta(minutes=15):
            out[name] = None
            continue
        p = price_at(x)
        out[name] = None if p is None else round((p - p0) / p0 * 100, 3)
    win = df[(df.index >= t) & (df.index < t + pd.Timedelta(hours=1))]
    out["range1h"] = round((float(win["high"].max()) - float(win["low"].min())) / p0 * 100, 3) if len(win) else None
    return out


def outlook(rel: list[dict], syms: list[str], has_values: bool) -> list[dict]:
    """Per outcome (better / worse / inline / all) and symbol: how often price rose, average move, average range."""
    groups = [("all", rel)]
    if has_values:
        for g in ("better", "worse", "inline"):
            groups.append((g, [r for r in rel if r.get("result") == g]))
    out = []
    for g, rows in groups:
        item = {"result": g, "n": len(rows), "symbols": {}}
        for s in syms:
            st = {}
            for name, _ in HORIZONS:
                v = [r["moves"][s][name] for r in rows if r.get("moves", {}).get(s) and r["moves"][s].get(name) is not None]
                if v:
                    up = sum(1 for x in v if x > 0)
                    st[name] = {"n": len(v), "up": up, "down": sum(1 for x in v if x < 0),
                                "p_up": round(up / len(v) * 100), "avg": round(sum(v) / len(v), 3),
                                "avg_abs": round(sum(abs(x) for x in v) / len(v), 3)}
            rng = [r["moves"][s]["range1h"] for r in rows if r.get("moves", {}).get(s) and r["moves"][s].get("range1h") is not None]
            st["range1h"] = round(sum(rng) / len(rng), 3) if rng else None
            item["symbols"][s] = st
        out.append(item)
    return out


def impacts(title: str, cur: str, lower_better: bool, pair: str | None) -> list[str]:
    t = title.lower()
    kind = ("inflation" if any(w in t for w in ("cpi", "pce", "ppi", "inflation", "price index", "prices")) else
            "jobs" if any(w in t for w in ("employment", "payroll", "jobless", "claims", "unemployment", "earnings", "jolts", "job")) else
            "rates" if any(w in t for w in POLICY_WORDS) else
            "growth" if any(w in t for w in ("gdp", "retail", "pmi", "production", "sales", "orders", "sentiment", "confidence")) else
            "other")
    better = "lower" if lower_better else "higher"
    lines = [f"Moves the {cur} first: a {better}-than-forecast number is good for the {cur}."]
    if pair:
        lines.append(f"Main pair: {pair}.")
    if cur == "USD":
        lines.append("Gold (XAUUSD) is priced in dollars: a stronger dollar and higher US yields usually push gold "
                     "down, a weaker dollar pushes it up.")
        lines.append("Bitcoin (BTCUSD) trades like a risk asset: higher rates / a strong dollar tend to weigh on it, "
                     "rate-cut hopes tend to lift it.")
    else:
        lines.append(f"Gold and bitcoin react mostly through the dollar; {cur} news usually moves them less than US news.")
    lines.append({
        "inflation": "Inflation data moves interest-rate expectations: hot inflation means rates stay high for longer.",
        "jobs": "Jobs data feeds the central bank's view of the economy: strong hiring argues against rate cuts.",
        "rates": "Central-bank decisions and their wording set the interest rate itself: the guidance often matters "
                 "more than the decision, and price can swing both ways during a press conference.",
        "growth": "Growth and activity data shapes how strong the economy is and so the rate outlook.",
        "other": "Watch the volatility around the release even if the direction is unclear.",
    }[kind])
    return lines


def hourly_baseline(df: pd.DataFrame) -> dict[int, float]:
    """Median one-hour high-low range in % of price, for windows starting at each UTC hour."""
    if df is None or df.empty or len(df) < 100:
        return {}
    hi = df["high"][::-1].rolling(4, min_periods=4).max()[::-1]
    lo = df["low"][::-1].rolling(4, min_periods=4).min()[::-1]
    rng = ((hi - lo) / df["close"] * 100).dropna()
    rng = rng[rng.index.minute == 0]
    return {int(h): float(v) for h, v in rng.groupby(rng.index.hour).median().items() if v > 0}


def impact_stats(moves: list, times: list, base: dict[int, float]) -> dict | None:
    """Intensity (first-hour range vs a normal hour), big-move frequency and average 1 h move for one symbol."""
    ratios, abs1h = [], []
    for m, t in zip(moves, times):
        if not m or m.get("range1h") is None or not base.get(t.hour):
            continue
        ratios.append(m["range1h"] / base[t.hour])
        if m.get("1h") is not None:
            abs1h.append(abs(m["1h"]))
    if len(ratios) < 3:
        return None
    return {"n": len(ratios), "intensity": round(sum(ratios) / len(ratios), 2),
            "big_pct": round(sum(1 for r in ratios if r >= BIG_MOVE) / len(ratios) * 100),
            "avg_abs_1h": round(sum(abs1h) / len(abs1h), 3) if abs1h else None,
            "avg_range1h": round(sum(m["range1h"] for m in moves if m and m.get("range1h") is not None)
                                 / max(1, sum(1 for m in moves if m and m.get("range1h") is not None)), 3)}


def impact_score(per: dict) -> float | None:
    """Intensity x (0.5 + big-move share), averaged over the symbols that have data."""
    v = [p["intensity"] * (0.5 + p["big_pct"] / 100) for p in per.values() if p]
    return round(sum(v) / len(v), 2) if v else None
