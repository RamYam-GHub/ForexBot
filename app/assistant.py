"""AI assistant for the dashboard's floating chat: answers questions about the strategies, bots, performance,
improvements, recommendations and failures, using Claude with READ-ONLY tools over this app's own data
(bots, positions, trade history, backtests, ideas, advisor log, skipped signals, engine log).

It never changes anything: applying ideas, starting/stopping bots etc. stays in the UI. The tool loop runs here
(Anthropic SDK tool runner); every tool reads local data, so nothing but the conversation and tool results is
sent to the API.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from app.history import build_history
from app.ideas import ideas_for
from app.models import TIMEFRAME_SECONDS
from app.strategies import create_strategy
from app.strategies import list_strategies as _all_strategies

log = logging.getLogger("assistant")
MODEL = os.getenv("CHAT_MODEL", "claude-opus-5-5")
MAX_TOOL_CHARS = 12000      # keep each tool result compact

SYSTEM = """You are the analyst built into "Forex Bot", a trading app that runs strategy bots on MetaTrader 5
(Vantage). You help the trader understand their strategies and bots: how they work, how they perform, why trades or
bots fail, what to improve, and what the app's advisor recommends.

How to work:
- Base every number on the tools. Call them freely (several in parallel when independent): bots, positions,
  trade history, backtests, idea tests, strategies (rules, params, timeframe ratings), the advisor's recommendation
  log, skipped signals and the engine log. Never invent figures. If data is missing, say so.
- For "why did X fail / lose": look at the bot's closed trades (exit reasons, durations, pips), the engine log
  (errors, rejected orders, skipped signals, kill switch), its settings vs. the timeframe rating, and the advisor's
  findings. Name the most likely causes, with the evidence.
- For "how to improve": prefer measured answers. Use test_ideas / run_backtest to compare before vs. after on the
  bot's own market, and report profit factor, net pips, trades, win rate and drawdown for both. Mention sample size;
  results on M1 cover only a few weeks.
- You are read-only. To change anything (apply ideas, edit SL/TP, start/stop bots) tell the user where to do it in the
  app: Strategies page → Improvement ideas / New bot form; Dashboard → Bots; Advisor page → Recommendations log.
- Pips: XAUUSD, CL-OIL, NG-Cr and BTCUSD use 0.01 per pip; EURUSD 0.0001. Times from tools are UTC; the trader is in
  India (IST = UTC+5:30), so convert when you mention times of day.
- Backtests and past results don't guarantee future results. Don't give personal investment advice (how much money
  to risk, whether to trade at all); stick to analysing the strategies and the data.
- Style: concise and concrete. Lead with the answer, then the evidence. Use short bullet lists and small markdown
  tables for numbers. No filler."""


def _j(obj, limit: int = MAX_TOOL_CHARS) -> str:
    s = json.dumps(obj, default=str, separators=(",", ":"))
    return s if len(s) <= limit else s[:limit] + '..."(truncated)"'


class Assistant:
    def __init__(self, broker, store, engine, advisor, settings):
        self.broker, self.store, self.engine, self.advisor, self.settings = broker, store, engine, advisor, settings
        self._client = None

    # ------------------------------------------------------------------ setup
    @property
    def configured(self) -> bool:
        return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))

    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic()
        return self._client

    def _bot(self, name_or_id: str | None):
        if not name_or_id:
            return None
        bots = self.store.list()
        q = name_or_id.strip().lower()
        return (next((b for b in bots if b.id == name_or_id), None)
                or next((b for b in bots if b.name.lower() == q), None)
                or next((b for b in bots if q in b.name.lower()), None))

    # ------------------------------------------------------------------ tools
    def tools(self):
        from anthropic import beta_tool
        A = self

        @beta_tool
        def get_account() -> str:
            """Account status: broker, balance, equity, whether trading is HALTED (kill switch / daily loss limit),
            limits, and the start-of-day equity used by the daily loss guard."""
            acct = A.broker.account_info()
            return _j({"broker": A.broker.name, "account": acct, "halted": A.engine.halted,
                       "start_of_day_equity": A.engine.guard.start_equity,
                       "max_daily_loss_pct": A.settings.max_daily_loss_pct,
                       "max_open_positions": A.settings.max_open_positions})

        @beta_tool
        def list_bots() -> str:
            """All bots with their settings (symbol, timeframe, strategy, params, lots/risk, SL/TP/trailing pips,
            trading hours, time stop, break-even, max positions, close on opposite), running/stopped and magic number."""
            return _j([b.model_dump() for b in A.store.list()])

        @beta_tool
        def get_open_positions() -> str:
            """Open positions with the bot that opened each one (by magic number), entry, SL, TP, profit and open time."""
            by = {b.magic: b.name for b in A.store.list()}
            return _j([{**p.to_dict(), "bot": by.get(p.magic, "deleted bot" if p.magic else "manual")}
                       for p in A.broker.positions()])

        @beta_tool
        def get_trade_history(days: int = 30, bot: str = "", symbol: str = "", max_trades: int = 60) -> str:
            """Closed trades and performance from the broker history: overall summary, per-bot stats (trades, win %,
            net profit, pips, profit factor, max drawdown) and the most recent trades with exit reason (sl/tp/...),
            duration and pips.

            Args:
                days: How many days back (1-365).
                bot: Optional bot name (partial match) to filter on.
                symbol: Optional symbol filter, e.g. XAUUSD.
                max_trades: How many recent trades to include (max 200).
            """
            b = A._bot(bot) if bot else None
            if bot and not b:
                return f"No bot matches {bot!r}. Bots: {[x.name for x in A.store.list()]}"
            since = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 365)))
            h = build_history(A.broker, A.store.list(), since, None, b.id if b else None, symbol or None)
            trades = sorted(h["trades"], key=lambda t: t["close_time"], reverse=True)[:max(1, min(max_trades, 200))]
            keep = ("bot_name", "symbol", "side", "volume", "open_time", "close_time", "open_price", "close_price",
                    "reason", "pips", "profit", "duration_min")
            return _j({"summary": h["summary"], "by_bot": h["by_bot"], "currency": A.broker.account_info().get("currency"),
                       "recent_trades": [{k: t.get(k) for k in keep} for t in trades]})

        @beta_tool
        def list_strategies() -> str:
            """Every strategy: description, rules, parameters with meanings, defaults, allowed timeframes, whether it
            sets its own SL/TP, the timeframe ratings from our backtests (good/ok/weak/avoid with evidence) and
            improvement notes."""
            out = []
            for s in _all_strategies():
                out.append({k: s[k] for k in ("name", "description", "default_params", "param_info", "timeframes",
                                              "sets_own_stops", "rules", "notes", "improvements")}
                           | {"tf_ratings": {tf: {"rating": a.get("rating"), "summary": a.get("summary"),
                                                  "evidence": a.get("evidence"), "params": a.get("params")}
                                             for tf, a in s.get("tf_advice", {}).items()}})
            return _j(out, 60000)

        @beta_tool
        def get_improvement_ideas(strategy: str) -> str:
            """The improvement-idea catalog for a strategy (ids, what each changes, why, source research/backtest).
            Use the ids with test_ideas.

            Args:
                strategy: Strategy name, e.g. rsi_reversion.
            """
            return _j([{k: i[k] for k in ("id", "title", "why", "source", "change", "generic")} | {"refs": [r["title"] for r in i["refs"]]}
                       for i in ideas_for(strategy)])

        @beta_tool
        def run_backtest(bot: str = "", strategy: str = "", symbol: str = "", timeframe: str = "",
                         params_json: str = "", sl_pips: float = 0, tp_pips: float = 0, trail_pips: float = 0,
                         bars: int = 0) -> str:
            """Backtest on recent broker history with the live spread. Give a bot name to test that bot's exact
            settings; any other argument overrides the bot's value (or builds a new setup when no bot is given).
            Returns trades, profit factor, net pips, win rate, max drawdown and the period covered.

            Args:
                bot: Bot name to start from (optional).
                strategy: Strategy name (required when no bot).
                symbol: Symbol, e.g. XAUUSD.
                timeframe: M1, M5, M15, M30, H1, H4 or D1.
                params_json: Strategy params as a JSON object string, merged over the bot's/defaults.
                sl_pips: Stop loss in pips (0 = keep).
                tp_pips: Take profit in pips (0 = keep; -1 = no TP).
                trail_pips: Trailing distance in pips (0 = keep; -1 = no trailing).
                bars: Candles of history (0 = default for the timeframe).
            """
            b = A._bot(bot) if bot else None
            if bot and not b:
                return f"No bot matches {bot!r}."
            from app.models import BotSettings
            s = b.model_dump() if b else BotSettings(strategy=strategy or "sma_cross").model_dump()
            if strategy:
                s["strategy"] = strategy
                if not b or b.strategy != strategy:
                    s["params"] = {}
            if symbol:
                s["symbol"] = symbol
            if timeframe:
                s["timeframe"] = timeframe.upper()
            if params_json:
                try:
                    s["params"] = {**(s.get("params") or {}), **json.loads(params_json)}
                except ValueError as e:
                    return f"params_json is not valid JSON: {e}"
            if sl_pips > 0:
                s["sl_pips"] = sl_pips
            if tp_pips:
                s["tp_pips"] = None if tp_pips < 0 else tp_pips
            if trail_pips:
                s["trail_pips"] = None if trail_pips < 0 else trail_pips
            try:
                create_strategy(s["strategy"], s["params"])
                if s["timeframe"] not in TIMEFRAME_SECONDS:
                    return "Unknown timeframe"
                r = A.advisor.backtest(s, bars or None)
            except Exception as e:
                return f"Backtest failed: {e}"
            return _j({"settings": {k: s.get(k) for k in ("symbol", "timeframe", "strategy", "params", "sl_pips", "tp_pips",
                                                           "trail_pips", "trail_activation_pips", "trade_hours",
                                                           "max_hold_bars", "breakeven_r", "close_on_opposite")},
                       "result": r})

        @beta_tool
        def test_ideas(bot: str, idea_ids: list[str]) -> str:
            """Backtest a bot before vs. after applying improvement ideas together (does not change the bot).

            Args:
                bot: Bot name.
                idea_ids: Idea ids from get_improvement_ideas, e.g. ["rsi_trend200", "atr_stops"].
            """
            b = A._bot(bot)
            if not b:
                return f"No bot matches {bot!r}."
            try:
                t = A.advisor.test_ideas(b.model_dump(), idea_ids)
            except Exception as e:
                return f"Test failed: {e}"
            return _j({"before": t["before"], "after": t["after"], "changes": t["changes"]})

        @beta_tool
        def get_recommendations(status: str = "new", bot: str = "", strategy: str = "", source: str = "",
                                limit: int = 25) -> str:
            """The advisor's recommendation log: findings from idea backtests, trade reviews, missed opportunities,
            new-strategy scouting and research notes, with evidence, before/after metrics and history.

            Args:
                status: new, applied, dismissed, expired, reverted, or "" for all.
                bot: Optional bot name filter.
                strategy: Optional strategy filter.
                source: backtest, trade_review, missed, new_strategy, research, manual, or "".
                limit: Max entries (default 25).
            """
            b = A._bot(bot) if bot else None
            items = A.advisor.recs.items()
            for k, v in (("status", status), ("strategy", strategy), ("source", source), ("bot_id", b.id if b else "")):
                if v:
                    items = [i for i in items if i.get(k) == v]
            keep = ("id", "status", "source", "kind", "severity", "title", "detail", "evidence", "metrics", "action",
                    "created", "updated", "bot_name", "strategy", "symbol", "timeframe")
            out = [{k: i.get(k) for k in keep} | {"history": i.get("history", [])[-4:]} for i in items[:max(1, min(limit, 60))]]
            last = A.advisor.last_run
            return _j({"last_study": last, "count": len(items), "items": out})

        @beta_tool
        def get_skipped_signals(bot: str = "", days: int = 14) -> str:
            """Signals the engine did NOT trade (max positions, trading hours, global position limit, price ran away
            from the strategy level), with time, side, reason and price.

            Args:
                bot: Optional bot name filter.
                days: How many days back.
            """
            b = A._bot(bot) if bot else None
            since = datetime.now(timezone.utc) - timedelta(days=days)
            sk = [s for s in A.engine.skips if (not b or s["bot_id"] == b.id) and datetime.fromisoformat(s["time"]) >= since]
            return _j({"count": len(sk), "by_reason": {c: sum(1 for s in sk if s["code"] == c) for c in {s["code"] for s in sk}},
                       "latest": sk[-60:][::-1]})

        @beta_tool
        def get_engine_log(bot: str = "", errors_only: bool = False, limit: int = 80) -> str:
            """Recent engine events (newest first): signals, orders sent and their broker result codes, SL/TP hits,
            trailing moves, skipped signals, errors, kill switch / daily loss limit events.

            Args:
                bot: Optional bot name filter (partial match).
                errors_only: Only error events.
                limit: Max events (max 300).
            """
            ev = list(A.engine.events)
            if bot:
                q = bot.lower()
                ev = [e for e in ev if e.get("bot") and q in e["bot"].lower()]
            if errors_only:
                ev = [e for e in ev if e["level"] == "error"]
            return _j(ev[:max(1, min(limit, 300))])

        @beta_tool
        def get_strategy_state(bot: str) -> str:
            """Where a bot's strategy stands right now on live candles: indicator values in plain words and what the
            next signal needs.

            Args:
                bot: Bot name.
            """
            b = A._bot(bot)
            if not b:
                return f"No bot matches {bot!r}."
            try:
                strat = create_strategy(b.strategy, b.params)
                df = A.broker.get_bars(b.symbol, b.timeframe, strat.min_bars + 200)
                info = A.broker.symbol_info(b.symbol)
                tick = A.broker.get_tick(b.symbol)
                return _j({"bot": b.name, "last_closed_candle_utc": str(df.index[-1]), "bid": tick.bid, "ask": tick.ask,
                           "spread_pips": round((tick.ask - tick.bid) / info.pip, 1),
                           "state": strat.explain_state(df, info.pip)})
            except Exception as e:
                return f"Could not read the strategy state: {e}"

        return [get_account, list_bots, get_open_positions, get_trade_history, list_strategies, get_improvement_ideas,
                run_backtest, test_ideas, get_recommendations, get_skipped_signals, get_engine_log, get_strategy_state]

    # ------------------------------------------------------------------ chat
    def chat_events(self, history: list[dict], message: str, context: str = ""):
        """Generator of UI events: {"type": "tool", ...} while working, then {"type": "answer", "text": ...}."""
        if not self.configured:
            yield {"type": "error", "text": "The assistant needs an Anthropic API key. Add ANTHROPIC_API_KEY=... to the .env "
                                            "file in the project folder and restart the server."}
            return
        import anthropic
        msgs = []
        for m in history[-20:]:                  # text-only history; tools are re-queried as needed
            if m.get("role") in ("user", "assistant") and m.get("text"):
                msgs.append({"role": m["role"], "content": m["text"]})
        now = datetime.now(timezone.utc)
        ctx = f"[Context: now {now:%Y-%m-%d %H:%M} UTC ({(now + timedelta(hours=5, minutes=30)):%H:%M} IST)"
        ctx += f"; the user is on: {context}]" if context else "]"
        msgs.append({"role": "user", "content": f"{ctx}\n\n{message}"})
        try:
            runner = self.client().beta.messages.tool_runner(
                model=MODEL,
                max_tokens=16000,
                system=SYSTEM,
                tools=self.tools(),
                messages=msgs,
                cache_control={"type": "ephemeral"},
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                max_iterations=12,
            )
            final = None
            for message_ in runner:
                final = message_
                for block in message_.content:
                    if block.type == "tool_use":
                        yield {"type": "tool", "name": block.name, "input": block.input}
            if final is None:
                yield {"type": "error", "text": "No response."}
                return
            if final.stop_reason == "refusal":
                yield {"type": "error", "text": "The model declined to answer this request."}
                return
            text = "\n".join(b.text for b in final.content if b.type == "text").strip()
            if final.stop_reason == "tool_use" and not text:
                text = "I ran out of steps before finishing. Ask a narrower question (e.g. one bot or one period)."
            yield {"type": "answer", "text": text or "(no answer)", "model": final.model}
        except anthropic.AuthenticationError:
            yield {"type": "error", "text": "The Anthropic API key was rejected. Check ANTHROPIC_API_KEY in .env."}
        except anthropic.RateLimitError:
            yield {"type": "error", "text": "Rate limited by the Anthropic API. Try again in a minute."}
        except anthropic.APIStatusError as e:
            log.warning("assistant API error: %s", e)
            yield {"type": "error", "text": f"Anthropic API error {e.status_code}: {e.message}"}
        except anthropic.APIConnectionError:
            yield {"type": "error", "text": "Could not reach the Anthropic API (network)."}
        except Exception as e:
            log.exception("assistant failed")
            yield {"type": "error", "text": f"Assistant error: {e}"}
