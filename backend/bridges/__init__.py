"""External messaging bridges for Monika AI Agent."""
from backend.bridges.telegram_bot import TelegramBridge, parse_allowed_users, telegram_router

__all__ = ["TelegramBridge", "parse_allowed_users", "telegram_router"]
