import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

# Member trading workers (started by the gateway) get their whole configuration from the environment the gateway
# builds. They must NOT read .env, which holds the admin's MT5 login and other secrets.
IS_WORKER = os.getenv("FB_WORKER") == "1"
if not IS_WORKER:
    load_dotenv()


def _opt_int(name: str) -> int | None:
    v = os.getenv(name, "").strip()
    return int(v) if v else None


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name, "").strip().lower()
    return default if not v else v in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    broker: str
    mt5_login: int | None
    mt5_password: str
    mt5_server: str
    mt5_path: str | None
    api_key: str
    poll_seconds: float
    data_dir: Path
    max_daily_loss_pct: float
    max_open_positions: int
    mt5_server_tz: str = "ny+7"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_notify_trailing: bool = False
    telegram_notify_errors: bool = True
    telegram_commands: bool = True
    telegram_allowed_user_ids: frozenset[int] = frozenset()
    advisor_hours: float = 6.0   # how often the advisor re-studies the bots (0 = only on demand)
    mt5_portable: bool = False   # start the terminal with /portable (per-account terminal copies)
    feed_url: str = ""           # paper broker with real prices: base URL of the market-data feed
    feed_key: str = ""           # key for that feed (and, on the feed worker, the key it accepts)
    paper_state_file: Path | None = None   # where the paper broker keeps balance/positions between restarts
    parent_pid: int | None = None          # worker exits when the gateway process is gone


@lru_cache
def get_settings() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "data")).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        broker=os.getenv("BROKER", "paper").strip().lower(),
        mt5_login=_opt_int("MT5_LOGIN"),
        mt5_password=os.getenv("MT5_PASSWORD", ""),
        mt5_server=os.getenv("MT5_SERVER", ""),
        mt5_path=os.getenv("MT5_PATH") or None,
        mt5_server_tz=os.getenv("MT5_SERVER_TZ", "ny+7").strip() or "ny+7",
        api_key=os.getenv("API_KEY", ""),
        poll_seconds=float(os.getenv("POLL_SECONDS", "5")),
        data_dir=data_dir,
        max_daily_loss_pct=float(os.getenv("MAX_DAILY_LOSS_PCT", "3")),
        max_open_positions=int(os.getenv("MAX_OPEN_POSITIONS", "5")),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
        telegram_notify_trailing=_bool("TELEGRAM_NOTIFY_TRAILING", False),
        telegram_notify_errors=_bool("TELEGRAM_NOTIFY_ERRORS", True),
        telegram_commands=_bool("TELEGRAM_COMMANDS", True),
        advisor_hours=float(os.getenv("ADVISOR_HOURS", "6")),
        mt5_portable=_bool("MT5_PORTABLE", False),
        feed_url=os.getenv("FEED_URL", "").strip(),
        feed_key=os.getenv("FEED_KEY", "").strip(),
        paper_state_file=Path(os.getenv("PAPER_STATE_FILE")).resolve() if os.getenv("PAPER_STATE_FILE") else None,
        parent_pid=_opt_int("FB_PARENT_PID"),
        telegram_allowed_user_ids=frozenset(
            int(x) for x in os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x),
    )
