"""Strategy advisor: keeps studying the bots and records recommendations in a log.

Every run (every ADVISOR_HOURS, or on demand) it, for each bot:
  1. backtests every applicable improvement idea against the bot's current settings (recent history),
  2. reviews the bot's real closed trades (fast SL hits, winners given back, spread cost, live P/L),
  3. studies missed opportunities: signals the engine skipped (max positions, trading hours, global limit, ...)
     and what they would have made,
  4. checks the timeframe rating and scouts the other strategies (including new ones) on the bot's market.
Findings are upserted into data/recommendations.json (one entry per finding, with history). Nothing is changed
until the user applies a recommendation; applied changes can be undone.
"""
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from app.backtest import BacktestConfig, run_backtest
from app.ideas import RESEARCH_LOG, REFS, get_idea, ideas_for
from app.indicators import true_range
from app.models import TIMEFRAME_SECONDS, BotConfig, BotSettings, resolve_stops
from app.strategies.base import symbol_advice
from app.strategies import create_strategy, list_strategies

log = logging.getLogger("advisor")
STUDY_BARS = {"M1": 20000, "M5": 20000, "M15": 15000, "M30": 10000, "H1": 8000, "H4": 4000, "D1": 2000}
MIN_TRADES = 15
now_iso = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")


# ====================================================================== log store
class RecStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        if not isinstance(self.data, dict):
            self.data = {}
        self.data.setdefault("items", [])      # a hand-cleared file may lack either list
        self.data.setdefault("runs", [])

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, default=str), encoding="utf-8")
        tmp.replace(self.path)

    def items(self) -> list[dict]:
        with self._lock:
            return list(self.data["items"])

    def get(self, rec_id: str) -> dict | None:
        return next((i for i in self.data["items"] if i["id"] == rec_id), None)

    def upsert(self, key: str, **fields) -> dict:
        """Create or refresh a finding. Applied / dismissed entries are not reopened, only marked as re-seen."""
        with self._lock:
            it = next((i for i in self.data["items"] if i["key"] == key), None)
            if it is None:
                it = {"id": uuid.uuid4().hex[:8], "key": key, "created": now_iso(), "status": "new",
                      "history": [{"time": now_iso(), "event": "created", "note": fields.get("title", "")}], **fields}
                it["updated"] = it["created"]
                self.data["items"].insert(0, it)
            else:
                it["last_seen"] = now_iso()
                if it["status"] in ("new", "expired"):
                    changed = it.get("metrics") != fields.get("metrics") or it.get("detail") != fields.get("detail")
                    if it["status"] == "expired":
                        it["history"].append({"time": now_iso(), "event": "re-opened", "note": "recommended again"})
                    elif changed:
                        it["history"].append({"time": now_iso(), "event": "re-checked", "note": _metric_note(fields.get("metrics"))})
                    it.update(fields, status="new", updated=now_iso())
            self._save()
            return it

    def expire_missing(self, prefix: str, seen: set[str]) -> None:
        with self._lock:
            for it in self.data["items"]:
                if it["key"].startswith(prefix) and it["key"] not in seen and it["status"] == "new":
                    it["status"] = "expired"
                    it["updated"] = now_iso()
                    it["history"].append({"time": now_iso(), "event": "expired",
                                          "note": "no longer recommended by the latest study"})
            self._save()

    def set_status(self, rec_id: str, status: str, note: str = "", **extra) -> dict | None:
        with self._lock:
            it = self.get(rec_id)
            if not it:
                return None
            it.update(status=status, updated=now_iso(), **extra)
            it["history"].append({"time": now_iso(), "event": status, "note": note})
            self._save()
            return it

    def add(self, **fields) -> dict:
        return self.upsert(f"manual:{uuid.uuid4().hex}", **fields)

    def add_run(self, run: dict) -> None:
        with self._lock:
            self.data["runs"].insert(0, run)
            del self.data["runs"][50:]
            self._save()


def _metric_note(m):
    if not m:
        return ""
    b, a = m.get("before"), m.get("after")
    if b and a:
        return f"PF {b.get('profit_factor')} → {a.get('profit_factor')}, net {b.get('net_pips')} → {a.get('net_pips')} pips"
    return ""


# ====================================================================== settings changes
def median_atr_pips(df: pd.DataFrame, pip: float, n: int = 300) -> float:
    tr = true_range(df.iloc[-n:]).dropna()
    return float(tr.median() / pip) if len(tr) else 0.0


def apply_change(settings: dict, change: dict, atr_pips_for) -> dict:
    """Return new bot settings with an idea's change applied. atr_pips_for(timeframe) -> ATR in pips."""
    s = json.loads(json.dumps(settings))
    if "timeframe" in change:
        s["timeframe"] = change["timeframe"]
    if "params" in change:
        s["params"] = {**(s.get("params") or {}), **change["params"]}
    if "bot" in change:
        s.update(change["bot"])
    if "stops_atr" in change:
        a = atr_pips_for(s["timeframe"])
        st = change["stops_atr"]
        if a > 0:
            s["sl_pips"] = round(st["sl"] * a, 1)
            s["tp_pips"] = round(st["tp"] * a, 1) if st.get("tp") else None
            s["trail_pips"] = round(st["trail"] * a, 1) if st.get("trail") else None
            s["trail_activation_pips"] = round(st.get("act", st.get("trail") or 1) * a, 1) if st.get("trail") else s.get("trail_activation_pips", 0)
            s["trail_step_pips"] = round(max(a / 10, 0.1), 1)
    return s


STOP_FIELDS = ["sl_pips", "tp_pips", "trail_pips", "trail_activation_pips", "trail_step_pips"]


def idea_fields(change: dict) -> list[str]:
    """Settings an idea touches: 'timeframe', 'params.<key>', bot fields, stop fields."""
    out = []
    if "timeframe" in change:
        out.append("timeframe")
    out += [f"params.{k}" for k in change.get("params", {})]
    out += list(change.get("bot", {}))
    if "stops_atr" in change:
        out += STOP_FIELDS
    return out


def restore_fields(current: dict, fields: list[str], before: dict | None, defaults: dict) -> tuple[dict, list[str]]:
    """Put `fields` back to their values in `before` (the snapshot taken when the idea was applied).
    Without a snapshot, params go back to the strategy defaults and bot rules are switched off.
    Returns (new settings, fields that could not be restored)."""
    s = json.loads(json.dumps(current))
    s["params"] = dict(s.get("params") or {})
    missing = []
    for f in fields:
        if f.startswith("params."):
            k = f.split(".", 1)[1]
            src = (before or {}).get("params") or {}
            if before is not None:
                if k in src:
                    s["params"][k] = src[k]
                else:
                    s["params"].pop(k, None)          # wasn't set before: back to the default
            elif k in defaults.get("params", {}):
                s["params"][k] = defaults["params"][k]
            else:
                s["params"].pop(k, None)
        elif before is not None and f in before:
            s[f] = before[f]
        elif f in ("trade_hours", "max_hold_bars", "breakeven_r"):
            s[f] = None                               # optional rules: off
        elif f in defaults and f not in STOP_FIELDS and f != "timeframe":
            s[f] = defaults[f]
        else:
            missing.append(f)
    return s, missing


def diff_settings(before: dict, after: dict) -> dict:
    keys = ["timeframe", "params", "sl_pips", "tp_pips", "trail_pips", "trail_activation_pips", "trail_step_pips",
            "trade_hours", "max_hold_bars", "breakeven_r", "max_positions", "close_on_opposite"]
    return {k: {"from": before.get(k), "to": after.get(k)} for k in keys if before.get(k) != after.get(k)}


# ====================================================================== advisor
class Advisor:
    def __init__(self, broker, store, engine, settings):
        self.broker, self.store, self.engine, self.settings = broker, store, engine, settings
        self.recs = RecStore(settings.data_dir / "recommendations.json")
        self.running = False
        self.last_run: dict | None = self.recs.data["runs"][0] if self.recs.data["runs"] else None
        self._bars: dict = {}
        self._stop = threading.Event()
        self._seed_research()

    # ------------------------------------------------------------- scheduling
    def start(self):
        if self.settings.advisor_hours > 0:
            threading.Thread(target=self._loop, name="advisor", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        if self._stop.wait(120):     # let the engine settle after start-up
            return
        while not self._stop.is_set():
            due = True
            if self.last_run:
                age = datetime.now(timezone.utc) - datetime.fromisoformat(self.last_run["time"])
                due = age >= timedelta(hours=self.settings.advisor_hours)
            if due:
                self.run()
            self._stop.wait(600)

    def run_async(self) -> bool:
        if self.running:
            return False
        threading.Thread(target=self.run, name="advisor-run", daemon=True).start()
        return True

    # ------------------------------------------------------------- data helpers
    def bars(self, symbol, tf, n):
        k = (symbol.upper(), tf)
        if k not in self._bars or len(self._bars[k]) < n:
            self._bars[k] = self.broker.get_bars(symbol, tf, n)
        return self._bars[k].iloc[-n:]

    def atr_for(self, symbol):
        info = self.broker.symbol_info(symbol)
        return lambda tf: median_atr_pips(self.bars(symbol, tf, 400), info.pip)

    def backtest(self, s: dict, bars: int | None = None) -> dict:
        """Backtest bot settings `s` (dict) on recent broker history with the live spread."""
        strat = create_strategy(s["strategy"], s.get("params") or {})
        info = self.broker.symbol_info(s["symbol"])
        if s.get("stop_mode") == "money" and info.pip_value_per_lot > 0:   # $ stops -> pips at the bot's lots
            s = {**s, **resolve_stops(BotSettings.model_validate(s), info.pip_value_per_lot).model_dump()}
        n = bars or STUDY_BARS[s["timeframe"]]
        df = self.bars(s["symbol"], s["timeframe"], max(n, strat.min_bars + 50))
        tick = self.broker.get_tick(s["symbol"])
        cfg = BacktestConfig(sl_pips=s["sl_pips"], tp_pips=s.get("tp_pips"), trail_pips=s.get("trail_pips"),
                             trail_activation_pips=s.get("trail_activation_pips") or 0,
                             trail_step_pips=s.get("trail_step_pips") or 0,
                             spread_pips=round((tick.ask - tick.bid) / info.pip, 1), pip=info.pip,
                             pip_value_per_lot=info.pip_value_per_lot or 10, lots=s.get("lots") or 0.01,
                             close_on_opposite=s.get("close_on_opposite", True), trade_hours=s.get("trade_hours"),
                             max_hold_bars=s.get("max_hold_bars"), breakeven_r=s.get("breakeven_r"),
                             trail_atr=s.get("trail_atr"), trail_atr_start=s.get("trail_atr_start", 1.0),
                             stop_mode="atr" if s.get("stop_mode") == "atr" else "pips",
                             atr_period=s.get("atr_period") or 14, sl_atr=s.get("sl_atr") or 1.5,
                             rr=s.get("rr"), trail_start_r=s.get("trail_start_r"),
                             max_positions=int(s.get("max_positions") or 1))
        r = run_backtest(df, strat, cfg)
        st = r["stats"]
        return {"trades": st.get("trades", 0), "profit_factor": st.get("profit_factor"), "net_pips": st.get("net_pips", 0),
                "win_rate_pct": st.get("win_rate_pct"), "max_drawdown_pips": st.get("max_drawdown_pips"),
                "net_profit": st.get("net_profit"), "bars": len(df),
                "period": [str(df.index[0])[:10], str(df.index[-1])[:10]]}

    def test_ideas(self, settings: dict, idea_ids: list[str]) -> dict:
        """Backtest the settings before and after applying the given ideas together."""
        before = self.backtest(settings)
        after_s = settings
        for iid in idea_ids:
            idea = get_idea(settings["strategy"], iid)
            if not idea:
                raise ValueError(f"Unknown idea {iid!r} for {settings['strategy']}")
            after_s = apply_change(after_s, idea["change"], self.atr_for(settings["symbol"]))
        after = self.backtest(after_s)
        return {"before": before, "after": after, "settings": after_s, "changes": diff_settings(settings, after_s)}

    # ------------------------------------------------------------- the study
    def run(self) -> dict:
        if self.running:
            return {"skipped": "already running"}
        self.running = True
        t0, self._bars = time.time(), {}
        summary = {"time": now_iso(), "bots": 0, "findings": 0, "errors": []}
        try:
            bots = [b for b in self.store.list() if b.enabled] or self.store.list()
            for bot in bots:
                try:
                    summary["findings"] += self.study_bot(bot)
                    summary["bots"] += 1
                except Exception as e:
                    log.exception("advisor failed for %s", bot.name)
                    summary["errors"].append(f"{bot.name}: {e}")
            try:
                summary["findings"] += self.scout(bots)
            except Exception as e:
                log.exception("scout failed")
                summary["errors"].append(f"scout: {e}")
        finally:
            summary["seconds"] = round(time.time() - t0, 1)
            self.last_run = summary
            self.recs.add_run(summary)
            self.running = False
            self._bars = {}
        log.info("advisor run: %s", summary)
        return summary

    def study_bot(self, bot: BotConfig) -> int:
        s = bot.model_dump()
        prefix, seen, found = f"bot:{bot.id}:", set(), 0
        base = self.backtest(s)
        ctx = {"strategy": bot.strategy, "bot_id": bot.id, "bot_name": bot.name, "symbol": bot.symbol, "timeframe": bot.timeframe}

        # 1) improvement ideas, one at a time, against the current settings
        for idea in ideas_for(bot.strategy):
            try:
                new_s = apply_change(s, idea["change"], self.atr_for(bot.symbol))
                if new_s == s:
                    continue  # already in place
                after = self.backtest(new_s)
            except Exception as e:
                log.info("idea %s on %s failed: %s", idea["id"], bot.name, e)
                continue
            if self._better(base, after):
                key = f"{prefix}idea:{idea['id']}"
                seen.add(key)
                found += 1
                self.recs.upsert(key, **ctx, source=idea["source"], kind="idea", severity="suggest",
                                 title=f"{bot.name}: {idea['title']}", detail=idea["why"],
                                 evidence=[_cmp_line(base, after)], metrics={"before": base, "after": after},
                                 action={"bot_id": bot.id, "ideas": [idea["id"]], "changes": diff_settings(s, new_s)},
                                 refs=idea["refs"])

        # 2) review of the real closed trades
        for f in self.review_trades(bot, base):
            key = f"{prefix}review:{f.pop('code')}"
            seen.add(key)
            found += 1
            self.recs.upsert(key, **ctx, source="trade_review", kind="review", **f)

        # 3) missed opportunities
        for f in self.missed(bot):
            key = f"{prefix}missed:{f.pop('code')}"
            seen.add(key)
            found += 1
            self.recs.upsert(key, **ctx, source="missed", kind="missed", **f)

        # 4) timeframe rating
        adv = symbol_advice(next((x for x in list_strategies() if x["name"] == bot.strategy), {}), bot.symbol)[0]
        rating = adv.get(bot.timeframe, {}).get("rating")
        if rating in ("avoid", "weak"):
            good = [t for t, a in adv.items() if a.get("rating") == "good"]
            key = f"{prefix}tf"
            seen.add(key)
            found += 1
            self.recs.upsert(key, **ctx, source="backtest", kind="timeframe", severity="warn" if rating == "avoid" else "suggest",
                             title=f"{bot.name}: {bot.strategy} is rated {rating.upper()} on {bot.timeframe}",
                             detail=adv[bot.timeframe].get("summary", "") +
                                    (f" Better timeframes: {', '.join(good)}." if good else ""),
                             evidence=[adv[bot.timeframe].get("evidence", ""), f"This bot now: {_stat_line(base)}"],
                             metrics={"before": base}, action={"bot_id": bot.id, "ideas": [], "changes": {}},
                             refs=[REFS["own"]])
        self.recs.expire_missing(prefix, seen)
        return found

    @staticmethod
    def _better(b: dict, a: dict) -> bool:
        if a["trades"] < MIN_TRADES or (a["net_pips"] or 0) <= (b["net_pips"] or 0):
            return False
        pa, pb = a["profit_factor"] or 0, b["profit_factor"] or 0
        return pa >= 1.05 and pa >= pb + 0.05

    # ------------------------------------------------------------- trade review
    def review_trades(self, bot: BotConfig, base: dict) -> list[dict]:
        since = datetime.now(timezone.utc) - timedelta(days=30)
        trades = [t for t in self.broker.history(since) if t.magic == bot.magic]
        out = []
        if len(trades) < 3:
            return out
        info = self.broker.symbol_info(bot.symbol)
        if info.pip_value_per_lot > 0:
            bot = resolve_stops(bot, info.pip_value_per_lot)
        tf = timedelta(seconds=TIMEFRAME_SECONDS[bot.timeframe])
        pips = np.array([(1 if t.side.value == "buy" else -1) * (t.close_price - t.open_price) / info.pip for t in trades])
        profit = sum(t.profit for t in trades)
        wins, losses = pips[pips > 0], pips[pips <= 0]
        pf = round(wins.sum() / -losses.sum(), 2) if losses.sum() < 0 else None
        line = f"Last 30 days: {len(trades)} trades, {len(wins)} won, {pips.sum():+.0f} pips, {profit:+.2f} money" + (f", PF {pf}" if pf else "")
        if len(trades) >= 5 and profit < 0:
            out.append({"code": "losing", "severity": "warn", "title": f"{bot.name} is losing in live trading",
                        "detail": "Real results over the last 30 days are negative. Compare with the backtest and consider the "
                                  "ideas recommended for this bot, a better-rated timeframe, or stopping it.",
                        "evidence": [line, f"Backtest of the same settings: {_stat_line(base)}"],
                        "metrics": {"live": {"trades": len(trades), "net_pips": round(float(pips.sum()), 1), "profit": round(profit, 2), "profit_factor": pf}},
                        "action": {"bot_id": bot.id, "ideas": [], "changes": {}}, "refs": []})
        sl_trades = [t for t in trades if t.reason == "sl"]
        fast = [t for t in sl_trades if (t.close_time - t.open_time) <= 3 * tf]
        if len(sl_trades) >= 3 and len(fast) / len(sl_trades) >= 0.4:
            atr = median_atr_pips(self.bars(bot.symbol, bot.timeframe, 400), info.pip)
            out.append({"code": "fast_sl", "severity": "suggest",
                        "title": f"{bot.name}: stop loss is hit very quickly",
                        "detail": f"{len(fast)} of {len(sl_trades)} SL exits came within 3 candles of entry, so the SL sits "
                                  f"inside normal noise. SL {bot.sl_pips} pips vs a typical candle (ATR) of {atr:.0f} pips. "
                                  "Try the 'Size SL / TP / trailing from ATR' idea.",
                        "evidence": [line], "metrics": {}, "refs": [REFS["own"]],
                        "action": {"bot_id": bot.id, "ideas": ["atr_stops"], "changes": {}}})
        # winners given back: losing trades that were once >= 1R in profit
        try:
            df = self.bars(bot.symbol, "M1", 20000)
            gave_back = 0
            for t in trades:
                if t.profit >= 0:
                    continue
                seg = df[(df.index >= pd.Timestamp(t.open_time) - pd.Timedelta(minutes=1)) & (df.index <= pd.Timestamp(t.close_time))]
                if seg.empty:
                    continue
                buy = t.side.value == "buy"
                mfe = (seg["high"].max() - t.open_price) if buy else (t.open_price - seg["low"].min())
                risk = bot.sl_pips * info.pip
                if risk > 0 and mfe >= risk:
                    gave_back += 1
            n_loss = int((pips <= 0).sum())
            if n_loss >= 3 and gave_back / n_loss >= 0.3:
                out.append({"code": "gave_back", "severity": "suggest",
                            "title": f"{bot.name}: losing trades were in profit first",
                            "detail": f"{gave_back} of {n_loss} losing trades were at least 1R in profit before turning into losses. "
                                      "Moving the SL to break-even at +1R (or a trailing stop) would have protected them.",
                            "evidence": [line], "metrics": {}, "refs": [REFS["london_bo"]],
                            "action": {"bot_id": bot.id, "ideas": ["breakeven_1r"], "changes": {}}})
        except Exception as e:
            log.info("MFE review skipped for %s: %s", bot.name, e)
        tick = self.broker.get_tick(bot.symbol)
        spread = (tick.ask - tick.bid) / info.pip
        avg_move = float(np.abs(pips).mean())
        if avg_move > 0 and spread / avg_move >= 0.3:
            out.append({"code": "spread", "severity": "suggest", "title": f"{bot.name}: spread eats a large share of each trade",
                        "detail": f"Spread {spread:.1f} pips vs an average trade of {avg_move:.1f} pips ({spread / avg_move:.0%}). "
                                  "A higher timeframe gives bigger moves per trade for the same spread.",
                        "evidence": [line], "metrics": {}, "refs": [REFS["own"]],
                        "action": {"bot_id": bot.id, "ideas": [], "changes": {}}})
        return out

    # ------------------------------------------------------------- missed opportunities
    def missed(self, bot: BotConfig) -> list[dict]:
        since = datetime.now(timezone.utc) - timedelta(days=14)
        skips = [s for s in list(self.engine.skips) if s["bot_id"] == bot.id and datetime.fromisoformat(s["time"]) >= since]
        if not skips:
            return []
        info = self.broker.symbol_info(bot.symbol)
        if info.pip_value_per_lot > 0:
            bot = resolve_stops(bot, info.pip_value_per_lot)
        df = self.bars(bot.symbol, bot.timeframe, STUDY_BARS[bot.timeframe])
        by = {}
        for s in skips:
            by.setdefault(s["code"], []).append(s)
        out = []
        for code, items in by.items():
            results = [r for r in (self._simulate_skip(s, bot, df, info) for s in items) if r is not None]
            total = round(sum(results), 1)
            wins = sum(1 for r in results if r > 0)
            ev = f"{len(items)} skipped signals in 14 days; {len(results)} could be replayed: {wins} would have won, net {total:+.0f} pips"
            if code == "max_positions":
                pos = total > 0 and len(results) >= 3
                out.append({"code": code, "severity": "suggest" if pos else "info",
                            "title": f"{bot.name}: {len(items)} signals skipped by Max positions ({bot.max_positions})",
                            "detail": ("Those signals would have been profitable on average. Raising Max positions by 1 "
                                       "would have taken them, but it also raises exposure." if pos else
                                       "Replaying them shows they would not have helped, so the limit is doing its job."),
                            "evidence": [ev], "metrics": {"missed_pips": total, "replayed": len(results)}, "refs": [],
                            "action": {"bot_id": bot.id, "ideas": [], "changes": {"max_positions": {"from": bot.max_positions, "to": bot.max_positions + 1}} if pos else {}}})
            elif code == "trade_hours":
                pos = total > 0 and len(results) >= 3
                out.append({"code": code, "severity": "suggest" if pos else "info",
                            "title": f"{bot.name}: trading-hours filter skipped {len(items)} signals",
                            "detail": ("The skipped signals would have made money. Consider widening or removing "
                                       f"the {bot.trade_hours} window." if pos else "The filter avoided losing trades. Keep it."),
                            "evidence": [ev], "metrics": {"missed_pips": total}, "refs": [],
                            "action": {"bot_id": bot.id, "ideas": [], "changes": {"trade_hours": {"from": bot.trade_hours, "to": None}} if pos else {}}})
            elif code == "global_max":
                out.append({"code": code, "severity": "info",
                            "title": f"{bot.name}: {len(items)} signals blocked by the global position limit",
                            "detail": f"The account-wide limit of {getattr(self.engine, 'max_open_positions', self.settings.max_open_positions)} open positions (Admin page) was reached. Raise it only if "
                                      "your account can carry the extra exposure.",
                            "evidence": [ev], "metrics": {"missed_pips": total}, "refs": [],
                            "action": {"bot_id": bot.id, "ideas": [], "changes": {}}})
            elif code == "level":
                out.append({"code": code, "severity": "info",
                            "title": f"{bot.name}: {len(items)} entries skipped because the price ran away from the level",
                            "detail": "The order would have been too far from the strategy's entry level, so risk:reward was poor. "
                                      "Raising `max_entry_slip` takes more of these trades, at a worse average price.",
                            "evidence": [f"{len(items)} skipped in 14 days"], "metrics": {}, "refs": [],
                            "action": {"bot_id": bot.id, "ideas": [], "changes": {}}})
        return out

    @staticmethod
    def _simulate_skip(s, bot, df, info):
        """Pips a skipped signal would have made with the bot's pip SL/TP (entry at next bar open)."""
        if not s.get("bar_time"):
            return None
        t = pd.Timestamp(s["bar_time"])
        after = df[df.index > t]
        if after.empty:
            return None
        buy = s["side"] == "buy"
        sign = 1 if buy else -1
        entry = float(after["open"].iloc[0])
        sl, tp = entry - sign * bot.sl_pips * info.pip, (entry + sign * bot.tp_pips * info.pip) if bot.tp_pips else None
        for _, r in after.iloc[:500].iterrows():
            if (r["low"] <= sl) if buy else (r["high"] >= sl):
                return -bot.sl_pips
            if tp and ((r["high"] >= tp) if buy else (r["low"] <= tp)):
                return bot.tp_pips
        return round(sign * (float(after["close"].iloc[min(499, len(after) - 1)]) - entry) / info.pip, 1)

    # ------------------------------------------------------------- new strategy scouting
    def scout(self, bots: list[BotConfig]) -> int:
        """Backtest every other strategy (with ATR stops) on each active bot's market; record clear winners."""
        found, seen = 0, set()
        markets = {(b.symbol.upper(), b.timeframe): b for b in bots}
        for (sym, tf), bot in markets.items():
            base = self.backtest(bot.model_dump())
            atr = self.atr_for(sym)
            for st in list_strategies():
                if st["name"] == bot.strategy or (st["timeframes"] and tf not in st["timeframes"]):
                    continue
                cand = BotSettings(name=f"{sym} {st['name']} {tf}", symbol=sym, timeframe=tf, strategy=st["name"],
                                   params=dict(st["default_params"]), lots=bot.lots, max_positions=1,
                                   close_on_opposite=not st["sets_own_stops"]).model_dump()
                best = None
                variants = [{}] + [i["change"]["params"] for i in ideas_for(st["name"])
                                   if set(i["change"]) == {"params"}]
                stop_plans = [None] if st["sets_own_stops"] else [{"sl": 1.5, "tp": 3.0, "trail": 1.5, "act": 1.0},
                                                                   {"sl": 3.0, "tp": 6.0, "trail": None}]
                for pv in variants:
                    for stops in stop_plans:
                        c = apply_change(cand, {"params": pv} if pv else {}, atr)
                        if stops:
                            c = apply_change(c, {"stops_atr": stops}, atr)
                        try:
                            r = self.backtest(c)
                        except Exception:
                            continue
                        if r["trades"] >= 20 and (best is None or (r["net_pips"] or 0) > (best[1]["net_pips"] or 0)):
                            best = (c, r)
                if not best:
                    continue
                c, r = best
                if r["trades"] >= 20 and (r["profit_factor"] or 0) >= 1.2 and (r["net_pips"] or 0) > (base["net_pips"] or 0):
                    key = f"scout:{sym}:{tf}:{st['name']}"
                    seen.add(key)
                    found += 1
                    self.recs.upsert(key, strategy=st["name"], bot_id=None, bot_name=None, symbol=sym, timeframe=tf,
                                     source="new_strategy", kind="new_bot", severity="suggest",
                                     title=f"Candidate: {st['name']} on {sym} {tf} beats {bot.strategy}",
                                     detail=f"{st['description']} Best variant found: params {c['params']}, SL {c['sl_pips']} / "
                                            f"TP {c.get('tp_pips')} / trail {c.get('trail_pips')} pips (ATR-sized). Backtested on the "
                                            f"same market as '{bot.name}'. Creating it makes a STOPPED bot you can review first.",
                                     evidence=[f"{st['name']}: {_stat_line(r)}", f"{bot.name} ({bot.strategy}): {_stat_line(base)}"],
                                     metrics={"before": base, "after": r}, refs=[REFS["own"]],
                                     action={"new_bot": c, "ideas": [], "changes": {}})
        self.recs.expire_missing("scout:", seen)
        return found

    # ------------------------------------------------------------- research notes
    def _seed_research(self):
        keys = {i["key"] for i in self.recs.items()}
        for r in RESEARCH_LOG:
            if f"research:{r['id']}" in keys:
                continue
            self.recs.upsert(f"research:{r['id']}", strategy=r["strategy"], bot_id=None, bot_name=None, source="research",
                             kind="research", severity="info", title=r["title"], detail=r["detail"], evidence=[],
                             metrics={}, refs=[REFS[x] for x in r["refs"] if x in REFS], action={"ideas": [], "changes": {}},
                             date=r["date"])


def _stat_line(m: dict) -> str:
    if not m:
        return "–"
    return (f"{m['trades']} trades, PF {m['profit_factor']}, net {m['net_pips']:+.0f} pips, win {m['win_rate_pct']}%, "
            f"max DD {m['max_drawdown_pips']} pips ({m['period'][0]} → {m['period'][1]})") if m.get("trades") else "no trades"


def _cmp_line(b: dict, a: dict) -> str:
    return (f"Backtest {b['period'][0]} → {b['period'][1]}: PF {b['profit_factor']} → {a['profit_factor']}, "
            f"net {b['net_pips']:+.0f} → {a['net_pips']:+.0f} pips, trades {b['trades']} → {a['trades']}, "
            f"max DD {b['max_drawdown_pips']} → {a['max_drawdown_pips']} pips")
