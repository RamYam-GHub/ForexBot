"""Small persisted app settings (UI switches changed from the Settings page), stored as JSON in DATA_DIR."""
import json
import threading
from pathlib import Path

DEFAULTS = {
    "assistant_enabled": False,   # floating AI chat (needs ANTHROPIC_API_KEY and API credits)
}


class AppSettings:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._data = dict(DEFAULTS)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self._data.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except (FileNotFoundError, ValueError):
            pass

    def get(self, key: str):
        with self._lock:
            return self._data[key]

    def all(self) -> dict:
        with self._lock:
            return dict(self._data)

    def update(self, changes: dict) -> dict:
        with self._lock:
            self._data.update({k: v for k, v in changes.items() if k in DEFAULTS})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self.path)
            return dict(self._data)
