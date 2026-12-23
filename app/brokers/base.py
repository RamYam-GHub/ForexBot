from abc import ABC, abstractmethod
from datetime import datetime

import pandas as pd

from app.models import ClosedTrade, OrderResult, PendingOrder, Position, Side, SymbolInfo, Tick


class Broker(ABC):
    """Interface every execution/data backend implements (MT5, paper, MetaApi, ...)."""

    name: str = "base"

    @abstractmethod
    def connect(self) -> None: ...

    def shutdown(self) -> None:
        pass

    @abstractmethod
    def account_info(self) -> dict: ...

    @abstractmethod
    def symbol_info(self, symbol: str) -> SymbolInfo: ...

    @abstractmethod
    def get_bars(self, symbol: str, timeframe: str, count: int) -> pd.DataFrame:
        """Return the last `count` CLOSED bars, indexed by UTC time,
        columns: open, high, low, close, volume."""

    def get_bars_range(self, symbol: str, timeframe: str, start, end) -> pd.DataFrame:
        """Closed bars with start <= time <= end (UTC). Default: derived from get_bars (count back from now)."""
        from app.models import TIMEFRAME_SECONDS
        now = pd.Timestamp.now(tz="UTC")
        count = int((now - pd.Timestamp(start)).total_seconds() // TIMEFRAME_SECONDS[timeframe]) + 5
        df = self.get_bars(symbol, timeframe, max(10, min(count, 100_000)))
        return df[(df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end))]

    def trade_stops(self, position_id: int) -> tuple[float | None, float | None]:
        """Final (sl, tp) of a closed position if the broker keeps them, else (None, None)."""
        return None, None

    def get_forming_bar(self, symbol: str, timeframe: str) -> dict | None:
        """The still-forming candle {time (UTC), open, high, low, close}, or None if unavailable."""
        return None

    def market_book(self, symbol: str) -> list[dict] | None:
        """Order book (market depth) as [{price, volume, side: "buy"|"sell"}], [] while empty,
        or None when the broker doesn't publish one for this symbol."""
        return None

    @abstractmethod
    def get_tick(self, symbol: str) -> Tick: ...

    @abstractmethod
    def positions(self, symbol: str | None = None, magic: int | None = None) -> list[Position]: ...

    @abstractmethod
    def market_order(self, symbol: str, side: Side, volume: float, sl: float | None,
                     tp: float | None, magic: int, comment: str = "") -> OrderResult: ...

    def pending_order(self, symbol: str, side: Side, kind: str, price: float, volume: float,
                      sl: float | None, tp: float | None, magic: int, comment: str = "") -> OrderResult:
        """Place a limit or stop order that fills when the market reaches `price`."""
        return OrderResult(False, None, None, f"{self.name} broker does not support pending orders")

    def orders(self, symbol: str | None = None, magic: int | None = None) -> list[PendingOrder]:
        """Pending orders still waiting for their entry price."""
        return []

    def cancel_order(self, ticket: int) -> OrderResult:
        return OrderResult(False, ticket, None, f"{self.name} broker does not support pending orders")

    @abstractmethod
    def modify_sl_tp(self, position: Position, sl: float | None, tp: float | None) -> OrderResult: ...

    @abstractmethod
    def close_position(self, position: Position) -> OrderResult: ...

    @abstractmethod
    def history(self, since: datetime) -> list[ClosedTrade]:
        """Fully closed positions whose close time is >= since, oldest first."""
