"""Strategy package. Every module in this folder is imported automatically, so to
add a strategy just drop a new .py file here with a @register-decorated class."""
import importlib
import pkgutil

from app.strategies.base import Strategy, check_timeframe, create_strategy, list_strategies, register, strategy_class

for _m in pkgutil.iter_modules(__path__):
    if _m.name != "base":
        importlib.import_module(f"{__name__}.{_m.name}")

__all__ = ["Strategy", "check_timeframe", "create_strategy", "list_strategies", "register", "strategy_class"]
