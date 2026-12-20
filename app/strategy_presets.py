"""Saved default parameters per strategy, with version history (DATA_DIR/strategy_params.json).

Only strategies with `editable_defaults = True` can be edited. The saved values replace the strategy's built-in
defaults wherever the dashboard fills in a new bot or backtest; existing bots keep the params they were saved with.
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

MAX_HISTORY = 100


def _coerce(key: str, value, factory, choices: list | None):
    """Value converted to the type of the built-in default, or ValueError."""
    if isinstance(factory, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false", "yes", "no"):
            return value.lower() in ("true", "yes")
        raise ValueError(f"{key}: must be true or false")
    if isinstance(factory, (int, float)):
        if isinstance(value, bool):
            raise ValueError(f"{key}: must be a number")
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key}: must be a number") from None
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError(f"{key}: must be a number")
        if isinstance(factory, int):
            if v != int(v):
                raise ValueError(f"{key}: must be a whole number")
            return int(v)
        return v
    if isinstance(factory, str):
        v = str(value).strip()
        if choices and v not in choices:
            raise ValueError(f"{key}: must be one of {', '.join(choices)}")
        return v
    return value


class StrategyPresets:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def custom(self, name: str) -> dict | None:
        """Saved values (only the keys that differ are not tracked: the full set is stored), or None = built-in."""
        e = self._data.get(name)
        return dict(e["current"]) if e and e.get("current") else None

    def effective(self, name: str, factory: dict) -> dict:
        c = self.custom(name) or {}
        return {**factory, **{k: v for k, v in c.items() if k in factory}}

    def info(self, name: str, factory: dict) -> dict:
        e = self._data.get(name) or {}
        hist = e.get("history", [])
        return {"factory": dict(factory), "current": self.effective(name, factory),
                "custom": bool(e.get("current")), "version": hist[-1]["version"] if hist else 0,
                "history": list(reversed(hist))}

    def validate(self, cls, params: dict) -> dict:
        factory = cls.default_params
        if not isinstance(params, dict):
            raise ValueError("params must be an object")
        unknown = set(params) - set(factory)
        if unknown:
            raise ValueError(f"Unknown params: {', '.join(sorted(unknown))}")
        choices = getattr(cls, "param_choices", {}) or {}
        out = {**factory}
        for k, v in params.items():
            out[k] = _coerce(k, v, factory[k], choices.get(k))
        cls(**out)          # the strategy's own range checks
        return out

    def _record(self, name: str, factory: dict, action: str, new: dict | None, note: str = "", restored: int | None = None):
        e = self._data.setdefault(name, {"current": None, "history": []})
        before = self.effective(name, factory)
        after = {**factory, **(new or {})}
        changed = {k: [before.get(k), after[k]] for k in after if before.get(k) != after[k]}
        hist = e["history"]
        ver = (hist[-1]["version"] if hist else 0) + 1
        entry = {"version": ver, "action": action, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "params": after, "changed": changed, "note": (note or "").strip()[:200]}
        if restored is not None:
            entry["restored"] = restored
        hist.append(entry)
        del hist[:-MAX_HISTORY]
        e["current"] = None if new is None else after
        self._save()
        return entry

    def save(self, cls, params: dict, note: str = "") -> dict:
        with self._lock:
            p = self.validate(cls, params)
            if p == self.effective(cls.name, cls.default_params):
                raise ValueError("No changes to save")
            return self._record(cls.name, cls.default_params, "save", None if p == cls.default_params else p, note)

    def reset(self, cls, note: str = "") -> dict:
        with self._lock:
            if not self.custom(cls.name):
                raise ValueError("Already using the built-in defaults")
            return self._record(cls.name, cls.default_params, "reset", None, note)

    def restore(self, cls, version: int, note: str = "") -> dict:
        with self._lock:
            hist = (self._data.get(cls.name) or {}).get("history", [])
            if version == 0:
                target = dict(cls.default_params)
            else:
                h = next((x for x in hist if x["version"] == version), None)
                if not h:
                    raise ValueError(f"Version {version} not found")
                # drop keys the strategy no longer has; validate against today's rules
                target = self.validate(cls, {k: v for k, v in h["params"].items() if k in cls.default_params})
            if target == self.effective(cls.name, cls.default_params):
                raise ValueError(f"Version {version} is what you already have")
            return self._record(cls.name, cls.default_params, "restore",
                                None if target == cls.default_params else target, note, restored=version)
