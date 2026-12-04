from app.brokers.base import Broker
from app.config import Settings


def create_broker(settings: Settings) -> Broker:
    if settings.broker == "mt5":
        from app.brokers.mt5_broker import MT5Broker
        return MT5Broker(settings.mt5_login, settings.mt5_password, settings.mt5_server, settings.mt5_path,
                         settings.mt5_server_tz, portable=settings.mt5_portable)
    if settings.broker == "paper":
        from app.brokers.paper_broker import PaperBroker
        return PaperBroker()
    if settings.broker == "feedpaper":
        from app.brokers.feed_paper_broker import FeedPaperBroker
        return FeedPaperBroker(settings.feed_url, settings.feed_key, settings.paper_state_file)
    raise ValueError(f"Unknown BROKER={settings.broker!r} (use 'mt5', 'paper' or 'feedpaper')")
