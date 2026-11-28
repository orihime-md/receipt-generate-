"""Feature entry points for the one unlocked menu button."""

from html import escape

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup, Message


async def show_first_feature(
    message: Message,
    *,
    button_name: str,
    bot_name: str,
    reply_markup: InlineKeyboardMarkup,
) -> None:
    """Current placeholder: replace this body with the first feature.

    Keep feature-specific handlers/helpers in this file or split them into
    another module. The membership gate runs in bot.py before this is called.
    """
    text = (
        f"<b>{escape(bot_name)}</b>\n\n"
        f"<b>{escape(button_name)}</b> is the active feature slot.\n\n"
        "The menu and join verification are ready. Add the actual first feature "
        "inside <code>show_first_feature()</code> in <code>features.py</code>."
    )
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramAPIError:
        await message.answer(text, reply_markup=reply_markup)
