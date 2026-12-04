"""Telegram commands: /status, /stop, /kill, /help.

Uses long polling (getUpdates), so no public URL / webhook is needed.
Security:
  * only messages from TELEGRAM_CHAT_ID are accepted (everything else is ignored silently)
  * optionally only specific users (TELEGRAM_ALLOWED_USER_IDS), useful when the chat is a group
  * commands sent while the app was offline are discarded on startup (no stale /kill)
  * /kill needs a confirmation button press (or "/kill confirm") within 60 seconds
"""
import logging
import secrets
import threading
import time
from datetime import datetime, timezone

from app.brokers.base import Broker
from app.engine import TradingEngine
from app.history import build_history
from app.notifier import TelegramNotifier, esc
from app.storage import BotStore

log = logging.getLogger("telegram.commands")

COMMANDS = [
    ("status", "Account, bots and open positions"),
    ("stop", "Stop all bots, or one: /stop <bot name>"),
    ("kill", "Stop all bots AND close their positions"),
    ("help", "List commands"),
]
KILL_CONFIRM_SECONDS = 60


class TelegramCommandHandler:
    def __init__(self, tg: TelegramNotifier, engine: TradingEngine, store: BotStore, broker: Broker,
                 allowed_user_ids: set[int] | None = None):
        self.tg, self.engine, self.store, self.broker = tg, engine, store, broker
        self.allowed_user_ids = allowed_user_ids or set()
        self._offset: int | None = None
        self._pending_kill: dict[str, float] = {}   # nonce -> expiry
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------- lifecycle ----------
    def start(self) -> None:
        if not self.tg.enabled:
            return
        self.tg.api("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})
        self._skip_backlog()
        self._thread = threading.Thread(target=self._run, name="telegram-commands", daemon=True)
        self._thread.start()
        log.info("Telegram command listener started")

    def stop(self) -> None:
        self._stop.set()

    def _skip_backlog(self) -> None:
        ok, res = self.tg.api("getUpdates", {"offset": -1, "timeout": 0})
        if ok and res:
            self._offset = res[-1]["update_id"] + 1

    def _run(self) -> None:
        while not self._stop.is_set():
            payload = {"timeout": 25, "allowed_updates": ["message", "callback_query"]}
            if self._offset is not None:
                payload["offset"] = self._offset
            ok, res = self.tg.api("getUpdates", payload, timeout=35)
            if not ok:
                msg = str(res)
                if msg.startswith("409"):
                    log.error("Telegram getUpdates conflict: another instance is polling this bot token, "
                              "or a webhook is set. Retrying in 30s.")
                    self._stop.wait(30)
                else:
                    log.warning("getUpdates failed: %s", msg)
                    self._stop.wait(5)
                continue
            for upd in res or []:
                self._offset = upd["update_id"] + 1
                try:
                    self.handle_update(upd)
                except Exception as e:
                    log.exception("command failed")
                    self._reply(f"⚠️ Command failed: {esc(str(e))}")

    # ---------- dispatch ----------
    def _authorized(self, chat_id, user_id) -> bool:
        if str(chat_id) != str(self.tg.chat_id):
            return False
        return not self.allowed_user_ids or user_id in self.allowed_user_ids

    def handle_update(self, upd: dict) -> None:
        if "callback_query" in upd:
            cq = upd["callback_query"]
            msg = cq.get("message") or {}
            if not self._authorized(msg.get("chat", {}).get("id"), cq.get("from", {}).get("id")):
                log.warning("Ignored callback from unauthorized chat/user %s", cq.get("from", {}).get("id"))
                return
            self._on_callback(cq)
            return

        m = upd.get("message") or {}
        text = (m.get("text") or "").strip()
        if not text.startswith("/"):
            return
        if not self._authorized(m.get("chat", {}).get("id"), m.get("from", {}).get("id")):
            log.warning("Ignored %r from unauthorized chat %s", text[:30], m.get("chat", {}).get("id"))
            return
        cmd, *args = text.split()
        cmd = cmd[1:].split("@")[0].lower()      # "/stop@MyBot" -> "stop"
        handler = {"status": self.cmd_status, "stop": self.cmd_stop, "kill": self.cmd_kill,
                   "help": self.cmd_help, "start": self.cmd_help}.get(cmd)
        if handler:
            handler(args)
        else:
            self._reply(f"Unknown command /{esc(cmd)}. Try /help")

    def _reply(self, text: str, markup: dict | None = None) -> None:
        payload = {"chat_id": self.tg.chat_id, "text": text[:4000], "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        if markup:
            payload["reply_markup"] = markup
        ok, res = self.tg.api("sendMessage", payload)
        if not ok:
            log.warning("reply failed: %s", res)

    # ---------- commands ----------
    def cmd_help(self, args) -> None:
        self._reply("<b>Forex Bot commands</b>\n" + "\n".join(f"/{c} – {esc(d)}" for c, d in COMMANDS))

    def cmd_status(self, args) -> None:
        acct = self.broker.account_info()
        cur = acct.get("currency", "")
        state = "🛑 HALTED (use dashboard → Resume)" if self.engine.halted else "✅ running"
        lines = [f"📊 <b>Status</b> · {esc(self.broker.name)} · {state}",
                 f"Balance {acct['balance']:,.2f} · Equity <b>{acct['equity']:,.2f}</b> {esc(cur)}"]

        start_eq = self.engine.guard.start_equity
        midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        today = build_history(self.broker, self.store.list(), midnight)["summary"]
        day_line = f"Today: {today['trades']} closed"
        if today["trades"]:
            day_line += f", {today['net_profit']:+,.2f} realised"
        if start_eq:
            day_line += f" · equity {acct['equity'] - start_eq:+,.2f} since 00:00 UTC"
        lines.append(day_line)

        bots = self.store.list()
        running = [b for b in bots if b.enabled]
        lines.append(f"\n<b>Bots</b> ({len(running)}/{len(bots)} running)")
        for b in bots:
            lines.append(f"{'▶️' if b.enabled else '⏸'} {esc(b.name)} · {esc(b.symbol)} {b.timeframe} · {esc(b.strategy)}")
        if not bots:
            lines.append("none")

        by_magic = {b.magic: b.name for b in bots}
        positions = self.broker.positions()
        lines.append(f"\n<b>Open positions</b> ({len(positions)})")
        for p in positions[:20]:
            lines.append(f"#{p.ticket} {p.side.value.upper()} {p.volume} {esc(p.symbol)} @ {p.open_price} · "
                         f"SL {p.sl or '-'} TP {p.tp or '-'} · <b>{p.profit:+,.2f}</b> · "
                         f"{esc(by_magic.get(p.magic, 'manual'))}")
        if len(positions) > 20:
            lines.append(f"… and {len(positions) - 20} more")
        if positions:
            lines.append(f"Floating P/L: <b>{sum(p.profit for p in positions):+,.2f}</b> {esc(cur)}")
        self._reply("\n".join(lines))

    def cmd_stop(self, args) -> None:
        bots = self.store.list()
        if args and args[0].lower() != "all":
            query = " ".join(args).lower()
            matches = [b for b in bots if b.id == query or b.name.lower() == query] or \
                      [b for b in bots if b.name.lower().startswith(query)]
            if not matches:
                self._reply(f"No bot matches “{esc(query)}”. Bots: " +
                            (", ".join(esc(b.name) for b in bots) or "none"))
                return
            if len(matches) > 1:
                self._reply("Several bots match: " + ", ".join(esc(b.name) for b in matches) +
                            ". Use the full name.")
                return
            targets = matches
        else:
            targets = [b for b in bots if b.enabled]
        stopped = self.engine.stop_bots([b.id for b in targets])
        if not stopped:
            self._reply("No running bots to stop.")
            return
        self._reply(f"⏸ Stopped: {esc(', '.join(stopped))}\n"
                    "Open positions stay open with their SL/TP, and trailing stops keep being managed. "
                    "Use /kill to close them.")

    def cmd_kill(self, args) -> None:
        if args and args[0].lower() == "confirm":
            self._do_kill()
            return
        now = time.time()
        self._pending_kill = {k: v for k, v in self._pending_kill.items() if v > now}
        nonce = secrets.token_hex(4)
        self._pending_kill[nonce] = now + KILL_CONFIRM_SECONDS
        n_pos = len([p for p in self.broker.positions() if p.magic in {b.magic for b in self.store.list()}])
        self._reply(f"🛑 <b>Kill switch</b>: disable ALL bots and close {n_pos} bot position(s)?\n"
                    f"Confirm within {KILL_CONFIRM_SECONDS}s.",
                    markup={"inline_keyboard": [[
                        {"text": "🛑 Yes, kill", "callback_data": f"kill:yes:{nonce}"},
                        {"text": "Cancel", "callback_data": f"kill:no:{nonce}"}]]})

    def _on_callback(self, cq: dict) -> None:
        data = cq.get("data", "")
        msg = cq.get("message") or {}
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != "kill":
            self.tg.api("answerCallbackQuery", {"callback_query_id": cq["id"]})
            return
        _, action, nonce = parts
        expiry = self._pending_kill.pop(nonce, None)
        if action == "no":
            result = "Kill cancelled."
        elif not expiry or expiry < time.time():
            result = "Kill confirmation expired – send /kill again."
        else:
            result = None
        self.tg.api("answerCallbackQuery", {"callback_query_id": cq["id"], "text": result or "Killing…"})
        if msg.get("message_id"):  # remove the buttons so it can't be pressed twice
            self.tg.api("editMessageReplyMarkup", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                                   "reply_markup": {"inline_keyboard": []}})
        if result:
            self._reply(result)
        else:
            self._do_kill()

    def _do_kill(self) -> None:
        self.engine.kill_switch(reason="Telegram /kill")  # kill_switch sends the result alert itself
