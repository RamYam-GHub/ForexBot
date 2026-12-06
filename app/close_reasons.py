"""Why the bot closed a position. MT5 only records "expert" (closed by a program) for every close the engine makes,
so the engine notes its own reason (candle close, opposite signal, time stop, kill switch, ...) per ticket and the
trade history shows that instead. Kept in DATA_DIR so it survives restarts."""
import json
import threading
from pathlib import Path

# broker close reasons that mean "closed by a program / by request", which the engine's own reason replaces.
# Real SL / TP / stop-out hits are never relabelled.
_GENERIC = {"expert", "manual", "client"}
_KEEP = 5000


class CloseReasons:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        try:
            self._data: dict[str, str] = {str(k): str(v) for k, v in
                                          json.loads(path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError):
            self._data = {}

    def record(self, ticket: int, reason: str) -> None:
        with self._lock:
            self._data.pop(str(ticket), None)
            self._data[str(ticket)] = reason
            for k in list(self._data)[:-_KEEP]:
                del self._data[k]
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self._data), encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass

    def get(self, ticket: int) -> str | None:
        with self._lock:
            return self._data.get(str(ticket))

    def label(self, trades: list) -> list:
        """Replace the generic broker reason of closed trades with the engine's own, where it has one."""
        for t in trades:
            if t.reason in _GENERIC:
                r = self.get(t.position_id)
                if r:
                    t.reason = r
        return trades
