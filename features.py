"""Feature entry point for the one unlocked menu button."""

from aiogram.types import Message

import receipt


async def show_first_feature(
    message: Message,
    *,
    button_name: str,
    bot_name: str,
    reply_markup,
    user_id: int,
) -> None:
    """The working button starts the OPay receipt flow."""
    await receipt.start_flow_for_user(user_id, message)
