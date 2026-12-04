import json
import threading
import uuid
from pathlib import Path

from app.models import BotConfig, BotSettings

MAGIC_BASE = 260000


class BotStore:
    """Bot configs persisted in a JSON file. Swap for Postgres/SQLite when you outgrow it."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._bots: dict[str, BotConfig] = {}
        if path.exists():
            for d in json.loads(path.read_text(encoding="utf-8")):
                b = BotConfig(**d)
                self._bots[b.id] = b

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([b.model_dump() for b in self._bots.values()], indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list(self) -> list[BotConfig]:
        with self._lock:
            return list(self._bots.values())

    def get(self, bot_id: str) -> BotConfig | None:
        return self._bots.get(bot_id)

    def create(self, s: BotSettings) -> BotConfig:
        with self._lock:
            magic = max([b.magic for b in self._bots.values()] + [MAGIC_BASE]) + 1
            bot = BotConfig(**s.model_dump(), id=uuid.uuid4().hex[:8], magic=magic)
            self._bots[bot.id] = bot
            self._save()
            return bot

    def update(self, bot_id: str, s: BotSettings) -> BotConfig | None:
        with self._lock:
            old = self._bots.get(bot_id)
            if not old:
                return None
            bot = BotConfig(**s.model_dump(), id=old.id, magic=old.magic, enabled=old.enabled)
            self._bots[bot_id] = bot
            self._save()
            return bot

    def set_enabled(self, bot_id: str, enabled: bool) -> BotConfig | None:
        with self._lock:
            bot = self._bots.get(bot_id)
            if not bot:
                return None
            bot = bot.model_copy(update={"enabled": enabled})
            self._bots[bot_id] = bot
            self._save()
            return bot

    def delete(self, bot_id: str) -> bool:
        with self._lock:
            if self._bots.pop(bot_id, None) is None:
                return False
            self._save()
            return True
