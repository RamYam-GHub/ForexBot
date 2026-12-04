"""Telegram alerts. Messages are queued and sent from a background thread, so a slow
or unreachable Telegram API never blocks the trading engine."""
import html
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger("telegram")

esc = html.escape  # messages use parse_mode=HTML: escape anything dynamic


class TelegramNotifier:
    def __init__(self, token: str = "", chat_id: str = "", prefix: str = ""):
        self.token, self.chat_id, self.prefix = token, chat_id, prefix
        self.enabled = bool(token and chat_id)
        self._q: queue.Queue[str] = queue.Queue(maxsize=200)
        self._recent: dict[str, float] = {}   # de-dup key -> last sent time
        if self.enabled:
            threading.Thread(target=self._worker, name="telegram", daemon=True).start()

    def send(self, text: str, dedupe_key: str | None = None, dedupe_seconds: int = 900) -> None:
        """Queue a message. With dedupe_key, identical alerts are suppressed for dedupe_seconds."""
        if not self.enabled:
            return
        if dedupe_key:
            now = time.time()
            if now - self._recent.get(dedupe_key, 0) < dedupe_seconds:
                return
            self._recent[dedupe_key] = now
        try:
            self._q.put_nowait(text)
        except queue.Full:
            log.warning("Telegram queue full, dropping message")

    def send_now(self, text: str) -> tuple[bool, str]:
        """Synchronous send (used by the 'test' endpoint) so errors can be shown to the user."""
        if not self.enabled:
            return False, "Telegram not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID)"
        return self._post(text)

    def _worker(self) -> None:
        while True:
            text = self._q.get()
            for attempt in range(3):
                ok, msg = self._post(text)
                if ok:
                    self._blocked_logged = False
                    break
                if msg.startswith("403"):  # user blocked/deleted the chat or never pressed Start: retrying won't help
                    if not getattr(self, "_blocked_logged", False):
                        log.error("Telegram refuses to deliver (%s). Open the bot in Telegram and press Start "
                                  "(or unblock it). Alerts are dropped until then.", msg[:120])
                        self._blocked_logged = True
                    break
                retry_after = 3
                if msg.startswith("429"):
                    try:
                        retry_after = int(json.loads(msg[4:])["parameters"]["retry_after"])
                    except Exception:
                        pass
                log.warning("Telegram send failed (attempt %d): %s", attempt + 1, msg)
                time.sleep(retry_after)
            time.sleep(0.05)  # stay far below Telegram's 30 msg/s limit

    def _post(self, text: str) -> tuple[bool, str]:
        ok, res = self.api("sendMessage", {"chat_id": self.chat_id, "text": f"{self.prefix}{text}"[:4000],
                                           "parse_mode": "HTML", "disable_web_page_preview": True})
        return ok, res if isinstance(res, str) else "sent"

    def api(self, method: str, payload: dict, timeout: float = 10) -> tuple[bool, object]:
        """Call any Bot API method. Returns (True, result) or (False, "<http code> <error body>")."""
        req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/{method}",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return True, json.loads(r.read().decode()).get("result")
        except urllib.error.HTTPError as e:
            return False, f"{e.code} {e.read().decode(errors='replace')[:300]}"
        except Exception as e:  # network errors, timeouts
            return False, str(e)
