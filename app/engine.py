"""Live trading engine: polls the broker, evaluates strategies on each new closed bar,
places orders with SL/TP, and manages trailing stops on every poll."""
import json
import logging
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import pandas as pd

from app.brokers.base import Broker
from app.close_reasons import CloseReasons
from app.config import Settings
from app.history import trade_pips
from app.manual_orders import plan_order
from app.models import (MANUAL_MAGIC, TIMEFRAME_SECONDS, BotConfig, Position, Side, SymbolInfo, atr_stops,
                        atr_trail, resolve_stops)
from app.indicators import atr
from app.notifier import TelegramNotifier, esc
from app.risk import DailyLossGuard, lots_for_risk, normalize_volume
from app.storage import BotStore
from app.strategies import create_strategy
from app.rules import breakeven_sl, in_hours, parse_hours
from app.trailing import compute_trailing_sl

log = logging.getLogger("engine")

# Candle timing: wake up just after each candle closes instead of on the next regular poll, then re-check quickly
# until the broker has the new candle (it appears with the first tick of the next candle).
BAR_WAKE_DELAY = 0.15     # seconds after the candle boundary
FAST_POLL = 0.5           # seconds between checks while a bot is still waiting for its new candle
FAST_WINDOW = 6.0         # ... for at most this long after the boundary


def _aware(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def read_history_start(data_dir) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat((data_dir / "history_start.txt").read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):
        return None


def intrabar_secs(bot) -> int | None:
    """Seconds between "run every" checks when they are shorter than the bot's candle, else None."""
    run = getattr(bot, "run_every", None)
    if not run:
        return None
    secs = TIMEFRAME_SECONDS[run]
    return secs if secs < TIMEFRAME_SECONDS[bot.timeframe] else None


class TradingEngine:
    def __init__(self, broker: Broker, store: BotStore, settings: Settings,
                 notifier: TelegramNotifier | None = None):
        self.broker, self.store, self.settings = broker, store, settings
        self.notifier = notifier or TelegramNotifier()
        self.guard = DailyLossGuard(settings.max_daily_loss_pct)
        # why the engine closed each position; trade history shows it instead of MT5's generic "expert"
        self.close_reasons = CloseReasons(settings.data_dir / "close_reasons.json")
        _raw_history = broker.history
        # "history starts" (DATA_DIR/history_start.txt, an ISO time): trades closed before it are hidden from the
        # site, the advisor and the reports. The broker keeps them; this only resets what the app shows.
        self.history_start = read_history_start(settings.data_dir)

        def _history(*a, **k):
            rows = self.close_reasons.label(_raw_history(*a, **k))
            hs = self.history_start
            return rows if hs is None else [t for t in rows if _aware(t.close_time) >= hs]
        broker.history = _history
        # account-wide cap on open positions of all bots; the gateway admin can change it live (PUT /api/limits)
        self.max_open_positions = settings.max_open_positions
        self._atr_cache: dict[tuple[str, str], tuple[int, float | None]] = {}
        self.halted = False
        self.events: deque[dict] = deque(maxlen=500)
        self._last_bar: dict[str, pd.Timestamp] = {}
        self._last_run: dict[str, int] = {}                 # bot id -> last "run every" slot evaluated
        self._fired: dict[str, tuple] = {}                  # bot id -> (candle time, signal) already acted on
        self._known: dict[int, Position] | None = None  # open positions of our bots, for close detection
        # ticket -> [{"time", "sl", "reason"}]: stop-loss changes seen by this process (chart panel)
        self.sl_log: dict[int, list[dict]] = {}
        # signals the engine did not trade (max positions, hours, price ran away, ...): studied by the advisor
        self.skips: deque[dict] = deque(maxlen=2000)
        self._skips_file = settings.data_dir / "skips.jsonl"
        try:
            for line in self._skips_file.read_text(encoding="utf-8").splitlines()[-2000:]:
                self.skips.append(json.loads(line))
        except (OSError, ValueError):
            pass
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Serialises trading cycles with manual controls (kill switch, stop) coming from
        # the API / Telegram threads, so a kill can't interleave with an order being placed.
        self._lock = threading.RLock()

    # ---------- lifecycle ----------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self._thread.start()
        self._event("info", "Engine started")
        running = [b.name for b in self.store.list() if b.enabled]
        self.notifier.send(f"▶️ <b>Engine started</b> ({esc(self.broker.name)})\n"
                           f"Running bots: {esc(', '.join(running)) or 'none'}")

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:  # never let the loop die
                log.exception("engine tick failed")
                self._event("error", f"Tick failed: {e}")
            try:
                wait = self.next_wait()
            except Exception:  # noqa: BLE001
                wait = self.settings.poll_seconds
            self._stop.wait(wait)

    def next_wait(self, now: float | None = None) -> float:
        """Seconds until the next tick: the regular poll, or sooner when a running bot's candle is about to close
        (or has just closed and its new candle isn't in yet), so orders go out right at the candle open."""
        now = time.time() if now is None else now
        poll = self.settings.poll_seconds
        running = [b for b in self.store.list() if b.enabled]
        if not running:
            return poll
        wait = poll
        for b in running:
            secs = TIMEFRAME_SECONDS[b.timeframe]
            since = now % secs                                   # seconds into the current candle
            last = self._last_bar.get(b.id)
            closed_open = (now - since) - secs                   # open time of the candle that just closed
            if since < FAST_WINDOW and last is not None and last.timestamp() < closed_open:
                wait = min(wait, FAST_POLL)                      # new candle not seen yet: check again soon
            else:
                wait = min(wait, secs - since + BAR_WAKE_DELAY)  # wake right after the next candle closes
            run = intrabar_secs(b)
            if run:
                wait = min(wait, run - now % run + BAR_WAKE_DELAY)  # wake at the next "run every" interval
        return max(0.05, wait)

    def _event(self, level: str, msg: str, bot: BotConfig | None = None) -> None:
        e = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "level": level, "bot": bot.name if bot else None, "message": msg}
        self.events.appendleft(e)
        getattr(log, "error" if level == "error" else "info")(f"[{e['bot'] or '-'}] {msg}")
        if level == "error" and self.settings.telegram_notify_errors:
            who = f" [{esc(bot.name)}]" if bot else ""
            self.notifier.send(f"⚠️ <b>Error</b>{who}\n{esc(msg)}", dedupe_key=f"err:{e['bot']}:{msg}")

    def _skip(self, bot: BotConfig, side: Side, code: str, reason: str, bar_time=None, price=None) -> None:
        """Record a signal that was not traded, for the advisor's missed-opportunity study."""
        s = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "bot_id": bot.id, "bot": bot.name,
             "symbol": bot.symbol, "timeframe": bot.timeframe, "side": side.value, "code": code, "reason": reason,
             "bar_time": bar_time.isoformat() if bar_time is not None else None, "price": price}
        self.skips.append(s)
        try:
            self._skips_file.parent.mkdir(parents=True, exist_ok=True)
            with self._skips_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(s) + "\n")
        except OSError:
            pass

    # ---------- main loop ----------
    def tick(self) -> None:
        with self._lock:
            self._tick()

    def _tick(self) -> None:
        try:
            self.track_closures()
        except Exception as e:
            self._event("error", f"Close tracking failed: {e}")
        acct = self.broker.account_info()
        equity = acct["equity"]
        if self.guard.breached(equity):
            if not self.halted:
                self.halted = True
                self._event("error", f"Daily loss limit {self.settings.max_daily_loss_pct}% hit "
                                     f"(start equity {self.guard.start_equity}, now {equity}). Kill switch engaged.")
                self.notifier.send(f"🛑 <b>Daily loss limit hit</b> ({self.settings.max_daily_loss_pct}%)\n"
                                   f"Start equity {self.guard.start_equity:,.2f} → now {equity:,.2f} "
                                   f"{esc(acct.get('currency', ''))}\nAll bots stopped, positions closed.")
                self.kill_switch(reason="daily loss limit")
            return
        if self.halted:
            return
        for bot in self.store.list():
            try:
                if bot.enabled:
                    self.process_bot(bot)
                else:
                    # stopped bot: no new trades, but keep managing the positions it still has open
                    strategy = self._strategy_or_none(bot)
                    trails = bot.trail_atr or (bot.trail_start_money if bot.stop_mode == "money" else bot.trail_pips)
                    managed = trails or bot.max_hold_bars or bot.breakeven_r or (
                        strategy is not None and strategy.exit_at_bar_close)
                    if not managed or not self.broker.positions(bot.symbol, bot.magic):
                        continue
                    info = self.broker.symbol_info(bot.symbol)
                    bot = self._resolve(bot, info)
                    self.manage_trailing(bot, info)
                    self.manage_exits(bot, info, strategy)
            except Exception as e:
                log.exception("bot %s failed", bot.id)
                self._event("error", str(e), bot)

    def _resolve(self, bot: BotConfig, info: SymbolInfo) -> BotConfig:
        """The bot with every stop in pips: $ stops at its lot size, ATR stops / ATR trailing at the current ATR."""
        if bot.stop_mode == "atr":
            return atr_stops(bot, self.current_atr(bot.symbol, bot.timeframe, bot.atr_period), info.pip)
        bot = resolve_stops(bot, info.pip_value_per_lot)
        if bot.trail_atr:
            bot = atr_trail(bot, self.current_atr(bot.symbol, bot.timeframe), info.pip)
        return bot

    def current_atr(self, symbol: str, timeframe: str, period: int = 14) -> float | None:
        """ATR(period) of the last closed candle, cached until the next candle."""
        key, slot = (symbol, timeframe, period), int(time.time() // TIMEFRAME_SECONDS[timeframe])
        hit = self._atr_cache.get(key)
        if hit and hit[0] == slot:
            return hit[1]
        df = self.broker.get_bars(symbol, timeframe, max(100, period * 4))
        val = float(atr(df, period).iloc[-1]) if len(df) >= period + 1 else None
        self._atr_cache[key] = (slot, val)
        return val

    @staticmethod
    def _strategy_or_none(bot: BotConfig):
        try:
            return create_strategy(bot.strategy, bot.params)
        except Exception:
            return None

    def process_bot(self, bot: BotConfig) -> None:
        info = self.broker.symbol_info(bot.symbol)
        bot = self._resolve(bot, info)          # $ stops and ATR trailing -> pips
        strategy = create_strategy(bot.strategy, bot.params)
        self.manage_trailing(bot, info)
        self.manage_exits(bot, info, strategy)

        df = self.broker.get_bars(bot.symbol, bot.timeframe, strategy.min_bars + 50)
        if len(df) < strategy.min_bars:
            return
        last_closed = df.index[-1]
        seen_before = bot.id in self._last_bar
        run = intrabar_secs(bot)
        slot = int(time.time() // run) if run else None
        new_bar = self._last_bar.get(bot.id) != last_closed
        self._last_bar[bot.id] = last_closed
        if new_bar and strategy.has_exits:
            self._strategy_exits(bot, strategy, df)
        if not seen_before:
            self._last_run[bot.id] = slot
            return  # first look after (re)start: don't act on a bar that closed before we were watching
        forming = False
        if new_bar:
            self._last_run[bot.id] = slot   # the candle-close check counts as this interval's run
        elif run and self._last_run.get(bot.id) != slot:
            self._last_run[bot.id] = slot   # "run every": evaluate on the still-forming candle
            bar = self._forming_bar(bot, df, last_closed)
            if bar is None:
                return
            df = pd.concat([df, bar])
            last_closed, forming = df.index[-1], True
        else:
            return  # no new bar yet (and no "run every" interval due)

        orders = strategy.generate_orders(df)   # strategies with their own SL/TP price levels
        levels = orders.iloc[-1] if orders is not None else None
        signal = int(levels["signal"]) if levels is not None else int(strategy.generate_signals(df).iloc[-1])
        if signal == 0:
            return
        if self._fired.get(bot.id) == (last_closed, signal):
            return  # already acted on this signal on this candle (it fired while the candle was forming)
        self._fired[bot.id] = (last_closed, signal)
        side = Side.BUY if signal > 0 else Side.SELL
        extra = ""
        if levels is not None:
            tp_ = f"{levels['tp']:.{info.digits}f}" if pd.notna(levels.get("tp")) else "basket exit"
            extra = f" (strategy levels: SL {levels['sl']:.{info.digits}f}, TP {tp_})"
        self._event("info", f"Signal {side.value.upper()} on {bot.symbol} {bot.timeframe} "
                            f"{'forming ' if forming else ''}bar {last_closed}{extra}", bot)
        close_px = float(df["close"].iloc[-1])
        if not in_hours(parse_hours(bot.trade_hours), datetime.now(timezone.utc)):
            self._event("info", f"{side.value.upper()} signal skipped: outside trading hours {bot.trade_hours} UTC", bot)
            self._skip(bot, side, "trade_hours", f"outside {bot.trade_hours} UTC", last_closed, close_px)
            return

        mine = self.broker.positions(bot.symbol, bot.magic)
        opposite = [p for p in mine if p.side != side]
        if bot.close_on_opposite and opposite:
            for p in opposite:
                r = self._close(p, "opposite signal")
                self._event("info" if r.ok else "error", f"Close opposite #{p.ticket}: {r.message}", bot)
            mine = self.broker.positions(bot.symbol, bot.magic)  # re-read: a close can fail
        # max_positions counts ALL of this bot's open positions (both directions)
        if len(mine) >= bot.max_positions:
            self._event("info", f"Max positions for bot reached ({len(mine)}/{bot.max_positions}), "
                                f"{side.value.upper()} signal skipped", bot)
            self._skip(bot, side, "max_positions", f"{len(mine)}/{bot.max_positions} open", last_closed, close_px)
            return
        if levels is not None and pd.notna(levels.get("level")) and int(levels["level"]) >= 0:
            # martingale basket: level k is only added on top of exactly k open trades of the same side
            k, same = int(levels["level"]), sum(1 for p in mine if p.side == side)
            if k != same:
                why = (f"basket out of sync: this is level {k + 1} but the bot has {same} {side.value.upper()} "
                       f"trade(s) open")
                self._event("info", f"{side.value.upper()} signal skipped: {why}", bot)
                self._skip(bot, side, "basket", why, last_closed, close_px)
                return
        total = len(self.broker.positions())
        if total >= self.max_open_positions:
            self._event("info", f"Global max open positions reached ({total}/{self.max_open_positions}), "
                                f"signal skipped", bot)
            self._skip(bot, side, "global_max", f"{total}/{self.max_open_positions} open overall",
                       last_closed, close_px)
            return
        self.open_trade(bot, side, info, levels)

    def _strategy_exits(self, bot: BotConfig, strategy, df: pd.DataFrame) -> None:
        """The strategy's own exit rule at a candle close (e.g. price closed beyond the Donchian exit channel)."""
        ex = strategy.generate_exits(df)
        e = int(ex.iloc[-1]) if ex is not None and len(ex) else 0
        if not e:
            return
        for p in self.broker.positions(bot.symbol, bot.magic):
            if e == 2 or (e == 1 and p.side == Side.BUY) or (e == -1 and p.side == Side.SELL):
                r = self._close(p, "strategy exit")
                self._event("info" if r.ok else "error",
                            f"Exit rule ({bot.strategy}) at the {df.index[-1]} close: closing #{p.ticket} -> {r.message}", bot)

    def _forming_bar(self, bot: BotConfig, df: pd.DataFrame, last_closed) -> pd.DataFrame | None:
        """The still-forming candle as a 1-row frame (from the broker, else built from the live price)."""
        start = last_closed + pd.Timedelta(seconds=TIMEFRAME_SECONDS[bot.timeframe])
        fb = self.broker.get_forming_bar(bot.symbol, bot.timeframe)
        if fb and pd.Timestamp(fb["time"]) >= start:
            row = {k: float(fb[k]) for k in ("open", "high", "low", "close")} | {"volume": fb.get("volume", 0)}
            t = pd.Timestamp(fb["time"])
        else:
            bid = float(self.broker.get_tick(bot.symbol).bid)
            o = float(df["close"].iloc[-1])
            row, t = {"open": o, "high": max(o, bid), "low": min(o, bid), "close": bid, "volume": 0}, start
        return pd.DataFrame([row], index=pd.DatetimeIndex([t if t.tzinfo else t.tz_localize("UTC")], name=df.index.name))

    def open_trade(self, bot: BotConfig, side: Side, info: SymbolInfo, levels=None) -> None:
        tick = self.broker.get_tick(bot.symbol)
        buy = side == Side.BUY
        price = tick.ask if buy else tick.bid          # entry price
        sign = 1 if buy else -1
        # The broker validates stops against the price the position CLOSES at (BID for a buy,
        # ASK for a sell) plus its minimum stop distance. With a wide spread (e.g. gold) a small
        # SL measured from the entry can already be on the wrong side -> "10016 Invalid stops".
        exit_px = tick.bid if buy else tick.ask
        min_dist = info.stops_level_points * info.point + info.point   # +1 point safety for rounding

        if levels is not None and pd.notna(levels.get("sl")):
            # Strategy-defined price levels: use them as-is, but skip if the market already moved too far
            sl = round(float(levels["sl"]), info.digits)
            tp = round(float(levels["tp"]), info.digits) if pd.notna(levels.get("tp")) else None
            max_entry = levels.get("max_entry")
            px = f".{info.digits}f"
            reason = None
            if pd.notna(max_entry) and (price > max_entry if buy else price < max_entry):
                reason = f"entry {price:{px}} is beyond the allowed {float(max_entry):{px}} (price ran away from the level)"
            elif (sl >= exit_px - min_dist) if buy else (sl <= exit_px + min_dist):
                reason = f"price {exit_px:{px}} is already at/through the SL {sl:{px}}"
            elif tp and ((tp <= exit_px + min_dist) if buy else (tp >= exit_px - min_dist)):
                reason = f"price {exit_px:{px}} has already reached the TP {tp:{px}}"
            if reason:
                self._event("info", f"{side.value.upper()} signal skipped: {reason}", bot)
                self._skip(bot, side, "level", reason, None, price)
                self.notifier.send(f"⏭ {esc(bot.name)}: {side.value.upper()} {esc(bot.symbol)} skipped, {esc(reason)}")
                return
            sl_dist = abs(price - sl)
        else:
            sl, tp, sl_dist = self._pip_stops(bot, info, tick, buy, price, exit_px, min_dist, sign)

        if bot.risk_percent:  # sized from the real SL distance (pips or strategy level)
            equity = self.broker.account_info()["equity"]
            lots = lots_for_risk(equity, bot.risk_percent, sl_dist / info.pip, info)
        else:
            lots = normalize_volume(bot.lots, info)
        if levels is not None and pd.notna(levels.get("lot_mult")) and float(levels["lot_mult"]) != 1.0:
            lots = normalize_volume(lots * float(levels["lot_mult"]), info)   # martingale level size

        r = self.broker.market_order(bot.symbol, side, lots, sl, tp, bot.magic, comment=f"bot:{bot.id}")
        sl_txt = f"{sl:.{info.digits}f}"
        tp_txt = f"{tp:.{info.digits}f}" if tp else "-"
        hint = ""
        if not r.ok and r.message.startswith("10016"):
            hint = (f" (bid {tick.bid} / ask {tick.ask}: SL/TP too close to the market for this symbol - "
                    f"increase SL/TP pips)")
        self._event("info" if r.ok else "error",
                    f"{side.value.upper()} {lots} {bot.symbol} @ {r.price if r.ok else 'rejected'} "
                    f"SL {sl_txt} TP {tp_txt} -> {r.message}{hint}", bot)
        if r.ok:
            if r.ticket:
                self._log_sl(r.ticket, sl, "open")
            if self._known is not None:  # track it now so an SL/TP hit before the next poll is still reported
                for p in self.broker.positions(bot.symbol, bot.magic):
                    self._known.setdefault(p.ticket, p)
            icon = "🟢" if side == Side.BUY else "🔴"
            self.notifier.send(
                f"{icon} <b>{side.value.upper()} {lots} {esc(bot.symbol)}</b> @ {r.price}\n"
                f"SL {sl_txt} · TP {tp_txt}"
                f"{self._trail_text(bot)}\n"
                f"Bot: {esc(bot.name)} ({esc(bot.strategy)} {bot.timeframe}) · #{r.ticket}")

    @staticmethod
    def _trail_text(bot: BotConfig) -> str:
        if bot.stop_mode == "money":
            t = f" · SL ${bot.sl_money:g}" + (f" · TP ${bot.tp_money:g}" if bot.tp_money else "")
            if bot.trail_start_money:
                t += (f" · trail from +${bot.trail_start_money:g} (lock ${bot.trail_lock_money:g}, "
                      f"step ${bot.trail_step_money:g})")
            return t
        if bot.stop_mode == "atr":
            t = f" · SL {bot.sl_atr:g}×ATR({bot.atr_period})" + (f" · TP {bot.rr:g}R" if bot.rr else "")
            if bot.breakeven_r:
                t += f" · BE at {bot.breakeven_r:g}R"
            if bot.trail_pips:
                t += f" · trail {bot.trail_pips}p from {bot.trail_start_r:g}R"
            return t
        return f" · trail {bot.trail_pips}p" if bot.trail_pips else ""

    def _pip_stops(self, bot, info, tick, buy, price, exit_px, min_dist, sign):
        """SL/TP from the bot's pip settings, widened if they would be inside spread + broker minimum."""
        sl = price - sign * bot.sl_pips * info.pip
        tp = price + sign * bot.tp_pips * info.pip if bot.tp_pips else None
        orig_sl, orig_tp = sl, tp
        if buy:
            sl = min(sl, exit_px - min_dist)
            tp = max(tp, exit_px + min_dist) if tp else None
        else:
            sl = max(sl, exit_px + min_dist)
            tp = min(tp, exit_px - min_dist) if tp else None
        sl, tp = round(sl, info.digits), (round(tp, info.digits) if tp else None)
        sl_dist = abs(price - sl)
        if abs(sl - orig_sl) > info.point / 2 or (tp and abs(tp - orig_tp) > info.point / 2):
            spread = (tick.ask - tick.bid) / info.pip
            self._event("error",
                        f"SL/TP widened: {bot.sl_pips}/{bot.tp_pips} pips is inside spread ({spread:.0f} pips) + "
                        f"broker minimum ({info.stops_level_points * info.point / info.pip:.0f} pips). "
                        f"Using SL {sl_dist / info.pip:.0f} pips. Increase SL/TP for {bot.symbol}.", bot)
        return sl, tp, sl_dist

    def _close(self, p: Position, reason: str):
        """Close a position and remember why (noted first, so a close seen by track_closures is already labelled)."""
        self.close_reasons.record(p.ticket, reason)
        r = self.broker.close_position(p)
        if not r.ok:
            self.close_reasons.record(p.ticket, "")       # not closed by us after all
        return r

    def manage_exits(self, bot: BotConfig, info: SymbolInfo, strategy=None) -> None:
        """Exit at candle close (strategy rule), time stop (max_hold_bars) and move-to-break-even (breakeven_r)."""
        at_close = bool(strategy is not None and strategy.exit_at_bar_close)
        if not (bot.max_hold_bars or bot.breakeven_r or at_close):
            return
        positions = self.broker.positions(bot.symbol, bot.magic)
        if not positions:
            return
        now = datetime.now(timezone.utc)
        bar = timedelta(seconds=TIMEFRAME_SECONDS[bot.timeframe])
        if at_close:
            # close every trade opened before the candle that is forming now (= its candle has closed)
            secs = TIMEFRAME_SECONDS[bot.timeframe]
            bar_start = datetime.fromtimestamp(int(now.timestamp()) // secs * secs, timezone.utc)
            still = []
            for p in positions:
                if p.open_time < bar_start:
                    r = self._close(p, "candle close")
                    self._event("info" if r.ok else "error", f"Candle closed: closing #{p.ticket} -> {r.message}", bot)
                    if not r.ok:
                        still.append(p)
                else:
                    still.append(p)
            positions = still
            if not positions or not (bot.max_hold_bars or bot.breakeven_r):
                return
        tick = self.broker.get_tick(bot.symbol)
        min_dist = info.stops_level_points * info.point
        for p in positions:
            if bot.max_hold_bars and now - p.open_time >= bot.max_hold_bars * bar:
                r = self._close(p, "time stop")
                self._event("info" if r.ok else "error",
                            f"Time stop #{p.ticket}: open for {bot.max_hold_bars} candles, closing -> {r.message}", bot)
                continue
            if bot.breakeven_r:
                buy = p.side == Side.BUY
                first = self.sl_log.get(p.ticket, [{}])[0].get("sl")
                init_sl = first if first is not None else (p.open_price - (1 if buy else -1) * bot.sl_pips * info.pip)
                price = tick.bid if buy else tick.ask
                new_sl = breakeven_sl(buy, p.open_price, price, p.sl, abs(p.open_price - init_sl),
                                      bot.breakeven_r, buffer=info.point)
                if new_sl is None or abs(price - new_sl) < min_dist:
                    continue
                new_sl = round(new_sl, info.digits)
                r = self.broker.modify_sl_tp(p, new_sl, p.tp)
                if r.ok:
                    if p.ticket not in self.sl_log and p.sl:
                        self._log_sl(p.ticket, p.sl, "before break-even")
                    self._log_sl(p.ticket, new_sl, "break-even")
                self._event("info" if r.ok else "error", f"Break-even #{p.ticket} SL {p.sl} -> {new_sl}: {r.message}", bot)

    def manage_trailing(self, bot: BotConfig, info: SymbolInfo) -> None:
        """Pip trailing. Bots with $ stops arrive here already converted (resolve_stops)."""
        if not bot.trail_pips:
            return
        positions = self.broker.positions(bot.symbol, bot.magic)
        if not positions:
            return
        tick = self.broker.get_tick(bot.symbol)
        min_dist = info.stops_level_points * info.point
        for p in positions:
            price = tick.bid if p.side == Side.BUY else tick.ask
            act = bot.trail_activation_pips * info.pip
            if bot.stop_mode == "atr" and bot.trail_start_r is not None:
                first = self.sl_log.get(p.ticket, [{}])[0].get("sl")   # ATR stops: start at +R of this trade's real risk
                if first is not None:
                    act = bot.trail_start_r * abs(p.open_price - first)
            new_sl = compute_trailing_sl(p.side, p.open_price, price, p.sl,
                                         bot.trail_pips * info.pip, act,
                                         bot.trail_step_pips * info.pip)
            if new_sl is None or abs(price - new_sl) < min_dist:
                continue
            new_sl = round(new_sl, info.digits)
            r = self.broker.modify_sl_tp(p, new_sl, p.tp)
            if r.ok:
                if p.ticket not in self.sl_log and p.sl:
                    self._log_sl(p.ticket, p.sl, "before trail")
                self._log_sl(p.ticket, new_sl, "trail")
            self._event("info" if r.ok else "error", f"Trail #{p.ticket} SL {p.sl} -> {new_sl}: {r.message}", bot)
            if r.ok and self.settings.telegram_notify_trailing:
                self.notifier.send(f"↗️ Trailing SL #{p.ticket} {esc(p.symbol)}: {p.sl} → {new_sl}\n"
                                   f"Bot: {esc(bot.name)}")

    def _log_sl(self, ticket: int, sl: float | None, reason: str) -> None:
        log_ = self.sl_log.setdefault(ticket, [])
        log_.append({"time": datetime.now(timezone.utc).isoformat(), "sl": sl, "reason": reason})
        del log_[:-200]
        if len(self.sl_log) > 500:  # forget the oldest tickets
            for t in list(self.sl_log)[:-500]:
                self.sl_log.pop(t, None)

    def track_closures(self) -> None:
        """Detect positions of our bots that disappeared (SL/TP hit, closed manually, kill switch)
        and report them with the realised result from broker history."""
        bots = {b.magic: b for b in self.store.list()}
        current = {p.ticket: p for p in self.broker.positions() if p.magic in bots}
        if self._known is None:          # first run: just take a snapshot
            self._known = current
            return
        gone = [p for t, p in self._known.items() if t not in current]
        self._known = current
        if not gone:
            return
        since = min(p.open_time for p in gone) - timedelta(minutes=5)
        closed = {t.position_id: t for t in self.broker.history(since)}
        currency = self.broker.account_info().get("currency", "")
        for p in gone:
            bot = bots.get(p.magic)
            t = closed.get(p.ticket)
            if t is None:
                self._event("info", f"Position #{p.ticket} closed (details not yet in history)", bot)
                self.notifier.send(f"⚪ Closed #{p.ticket} {esc(p.symbol)} {p.side.value.upper()} {p.volume}\n"
                                   f"Bot: {esc(bot.name if bot else '?')}")
                continue
            info = self.broker.symbol_info(t.symbol)
            pips = trade_pips(t, info.pip)
            self._event("info", f"Closed #{t.position_id} {t.symbol} ({t.reason}) {pips:+} pips, "
                                f"{t.profit:+.2f} {currency}", bot)
            icon = "✅" if t.profit > 0 else "❌"
            self.notifier.send(
                f"{icon} <b>Closed {t.side.value.upper()} {t.volume} {esc(t.symbol)}</b> ({esc(t.reason.upper())})\n"
                f"{t.open_price:.{info.digits}f} → {t.close_price:.{info.digits}f} ·<b>{pips:+} pips · {t.profit:+,.2f} {esc(currency)}</b>\n"
                f"Bot: {esc(bot.name if bot else '?')} · #{t.position_id}")

    # ---------- manual controls ----------
    def stop_bots(self, bot_ids: list[str]) -> list[str]:
        """Disable bots (no new trades). Open positions are left alone. Returns names stopped."""
        stopped = []
        with self._lock:
            for bot_id in bot_ids:
                bot = self.store.get(bot_id)
                if bot and bot.enabled:
                    self.store.set_enabled(bot_id, False)
                    stopped.append(bot.name)
                    self._event("info", "Bot stopped", bot)
        return stopped

    def kill_switch(self, reason: str = "manual") -> int:
        """Disable all bots and close every position opened by them."""
        with self._lock:
            return self._kill_switch(reason)

    def _kill_switch(self, reason: str) -> int:
        bots = self.store.list()
        magics = {b.magic for b in bots}
        for b in bots:
            if b.enabled:
                self.store.set_enabled(b.id, False)
        closed = 0
        for p in self.broker.positions():
            if p.magic in magics:
                r = self._close(p, "daily loss limit" if reason == "daily loss limit" else "kill switch")
                closed += r.ok
                self._event("info" if r.ok else "error", f"Kill switch close #{p.ticket}: {r.message}")
        self.notifier.send(f"🛑 <b>Kill switch</b> ({esc(reason)})\nAll bots disabled, {closed} position(s) closed.")
        return closed

    # ---------- manual orders (Chart page) ----------
    def manual_order(self, symbol: str, side: Side, order_type: str, entry: float | None, sl: float | None,
                     tp: float | None, volume: float, check_only: bool = False) -> dict:
        """Check, then (unless check_only) place a hand-made order on this account. Raises ValueError."""
        with self._lock:
            if self.halted:
                raise ValueError("Trading is halted (kill switch / daily loss limit). Resume trading first.")
            info = self.broker.symbol_info(symbol)
            tick = self.broker.get_tick(symbol)
            plan = plan_order(info, tick, side, order_type, entry, sl, tp, volume)
            plan["symbol"] = info.name
            if check_only:
                return plan
            what = f"{side.value.upper()} {plan['volume']} {info.name}"
            if order_type == "market":
                r = self.broker.market_order(info.name, side, plan["volume"], plan["sl"], plan["tp"], MANUAL_MAGIC,
                                             comment="chart")
                label = f"Manual {what} at market"
            else:
                r = self.broker.pending_order(info.name, side, plan["kind"], plan["entry"], plan["volume"],
                                              plan["sl"], plan["tp"], MANUAL_MAGIC, comment="chart")
                label = f"Manual {what} {plan['kind']} at {plan['entry']}"
            stops = f"SL {plan['sl'] if plan['sl'] is not None else 'none'} / TP {plan['tp'] if plan['tp'] is not None else 'none'}"
            if not r.ok:
                self._event("error", f"{label} failed: {r.message}")
                raise ValueError(f"The broker rejected the order: {r.message}")
            plan.update(ticket=r.ticket, price=r.price, message=r.message)
            self._event("info", f"{label} placed (#{r.ticket}{f', filled {r.price}' if order_type == 'market' and r.price else ''}), {stops}")
            self.notifier.send(f"🖐 <b>{esc(label)}</b> (#{r.ticket})\n{esc(stops)}"
                               + (f"\nRisk ${plan['risk']:,.2f}" if plan["risk"] is not None else "\nNo stop loss"))
            return plan

    def cancel_manual_order(self, ticket: int) -> dict:
        with self._lock:
            o = next((o for o in self.broker.orders(magic=MANUAL_MAGIC) if o.ticket == ticket), None)
            if not o:
                raise ValueError("Pending order not found (already filled or cancelled?)")
            r = self.broker.cancel_order(ticket)
            if not r.ok:
                raise ValueError(f"The broker could not cancel it: {r.message}")
            self._event("info", f"Manual {o.side.value.upper()} {o.kind} {o.symbol} at {o.price} cancelled (#{ticket})")
            return {"ok": True, "ticket": ticket}

    def resume(self) -> None:
        self.halted = False
        self._event("info", "Trading resumed (halt cleared)")
        self.notifier.send("▶️ Trading resumed (halt cleared). Bots must be started again.")

    def forget_bot(self, bot_id: str) -> None:
        self._last_bar.pop(bot_id, None)
        self._last_run.pop(bot_id, None)
        self._fired.pop(bot_id, None)
