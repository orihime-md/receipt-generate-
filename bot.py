"""Banera gated Telegram bot starter.

A fresh aiogram implementation with a strict channel-membership gate.
Every callback and incoming message checks membership against Telegram live.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from html import escape
from typing import Optional

from aiohttp import web
from aiogram import Bot, Dispatcher, Router
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.client.default import DefaultBotProperties
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

import receipt                                  # ← CHANGED: connect the receipt flow
from features import show_first_feature


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "@banera_exe").strip()
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/banera_exe").strip()
BOT_NAME = os.getenv("BOT_NAME", "BANERA BOT").strip() or "BANERA BOT"
PORT = int(os.getenv("PORT", "10000"))
WEBHOOK_BASE_URL = (
    os.getenv("WEBHOOK_BASE_URL", "").strip()
    or os.getenv("PUBLIC_URL", "").strip()
    or os.getenv("RENDER_EXTERNAL_URL", "").strip()
).rstrip("/")
WEBHOOK_PATH = "/telegram/webhook"

BUTTON_NAMES = [
    os.getenv("BUTTON_1_NAME", "Choice 1").strip() or "Choice 1",
    os.getenv("BUTTON_2_NAME", "Choice 2").strip() or "Choice 2",
    os.getenv("BUTTON_3_NAME", "Choice 3").strip() or "Choice 3",
    os.getenv("BUTTON_4_NAME", "Choice 4").strip() or "Choice 4",
]

try:
    OPEN_BUTTON_INDEX = int(os.getenv("OPEN_BUTTON_INDEX", "1"))
except ValueError as exc:
    raise RuntimeError("OPEN_BUTTON_INDEX must be a number from 1 to 4") from exc

if OPEN_BUTTON_INDEX not in range(1, 5):
    raise RuntimeError("OPEN_BUTTON_INDEX must be a number from 1 to 4")

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("banera_bot")
router = Router()


# ---------------------------------------------------------------------------
# Membership checks and screens
# ---------------------------------------------------------------------------

async def check_membership(bot: Bot, user_id: int) -> Optional[bool]:
    """Return True (joined), False (not joined), or None (check failed).

    There is deliberately no positive membership cache: this is called for
    every user-facing callback and incoming message so a user who leaves is
    gated the next time they interact.
    """
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
    except TelegramAPIError as exc:
        log.warning("Membership check failed for user %s: %s", user_id, exc)
        return None

    status = member.status.value if hasattr(member.status, "value") else str(member.status)
    if status in {"creator", "administrator", "member"}:
        return True
    if status == "restricted" and bool(getattr(member, "is_member", False)):
        return True
    return False


def join_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Join channel", url=CHANNEL_URL)],
        [InlineKeyboardButton(text="✅ I've joined — verify", callback_data="verify_join")],
    ])


def main_menu_keyboard() -> InlineKeyboardMarkup:
    buttons = []
    for index, name in enumerate(BUTTON_NAMES, start=1):
        if index == OPEN_BUTTON_INDEX:
            label = name
        else:
            label = f"🔒 {name}"
        buttons.append(InlineKeyboardButton(text=label, callback_data=f"choice:{index}"))

    return InlineKeyboardMarkup(inline_keyboard=[
        buttons[:2],
        buttons[2:],
    ])


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅ Back to menu", callback_data="menu")]
    ])


async def edit_or_send(target: Message, text: str, reply_markup: InlineKeyboardMarkup) -> None:
    """Edit the existing bot screen when possible; otherwise send a new one."""
    try:
        await target.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        try:
            await target.answer(text, reply_markup=reply_markup)
        except TelegramAPIError:
            log.exception("Could not edit or send a screen")
    except TelegramAPIError:
        log.exception("Could not edit the current screen")
        try:
            await target.answer(text, reply_markup=reply_markup)
        except TelegramAPIError:
            log.exception("Could not send replacement screen")


async def show_join_screen(
    target: Message,
    *,
    verification_error: bool = False,
    needs_rejoin: bool = False,
) -> None:
    if verification_error:
        heading = "⚠️ I couldn't verify your channel membership right now. Please try again."
    elif needs_rejoin:
        heading = "🔒 You are no longer a channel member. Join again to continue."
    else:
        heading = "🔒 To use this bot, join our Telegram channel first."

    body = (
        f"<b>{escape(BOT_NAME)}</b>\n\n"
        f"{heading}\n\n"
        "After joining, tap <b>I've joined — verify</b>."
    )
    await edit_or_send(target, body, join_keyboard())


async def show_main_menu(target: Message) -> None:
    body = (
        f"<b>{escape(BOT_NAME)}</b>\n\n"
        "✅ Membership verified.\n\n"
        "<b>Choose your choice:</b>"
    )
    await edit_or_send(target, body, main_menu_keyboard())


# ---------------------------------------------------------------------------
# User actions
# ---------------------------------------------------------------------------

@router.message(CommandStart())
async def start_handler(message: Message, bot: Bot) -> None:
    if not message.from_user:
        return

    receipt.cancel(message.from_user.id)        # ← CHANGED: /start clears any half-finished flow

    result = await check_membership(bot, message.from_user.id)
    if result is True:
        await message.answer(
            f"<b>{escape(BOT_NAME)}</b>\n\n"
            "✅ Membership verified.\n\n"
            "<b>Choose your choice:</b>",
            reply_markup=main_menu_keyboard(),
        )
    else:
        intro = (
            "⚠️ I couldn't verify your membership right now. Tap verify to retry."
            if result is None
            else "🔒 To use this bot, join our Telegram channel first."
        )
        await message.answer(
            f"<b>{escape(BOT_NAME)}</b>\n\n"
            f"{intro}\n\n"
            "After joining, tap <b>I've joined — verify</b>.",
            reply_markup=join_keyboard(),
        )


@router.callback_query()
async def callback_handler(query: CallbackQuery) -> None:
    # Check membership fresh for every button press, including locked buttons
    # and navigation buttons. Answer the callback exactly once after the check.
    message = query.message
    if not message:
        await query.answer("Please open the bot again with /start.", show_alert=True)
        return

    membership = await check_membership(query.bot, query.from_user.id)
    if membership is not True:
        await query.answer()
        await show_join_screen(
            message,
            verification_error=(membership is None),
            needs_rejoin=(membership is False),
        )
        return

    data = query.data or ""
    selected_index = None
    if data.startswith("choice:"):
        try:
            selected_index = int(data.split(":", 1)[1])
        except ValueError:
            await query.answer("Invalid menu choice.", show_alert=True)
            return
        if selected_index not in range(1, 5):
            await query.answer("Invalid menu choice.", show_alert=True)
            return
        if selected_index != OPEN_BUTTON_INDEX:
            await query.answer("🔒 This section is locked for now.", show_alert=True)
            return

    await query.answer()

    if data == "verify_join":
        # Membership was checked immediately above. Successful verification
        # edits the join screen into the choice menu.
        await show_main_menu(message)
        return

    if data == "receipt:new":                   # ← CHANGED: "New receipt" button
        await receipt.start_flow_for_user(query.from_user.id, message)
        return

    if data == "menu":
        receipt.cancel(query.from_user.id)       # ← CHANGED: leaving to menu cancels the flow
        await show_main_menu(message)
        return

    if selected_index is not None:
        await show_first_feature(
            message,
            button_name=BUTTON_NAMES[selected_index - 1],
            bot_name=BOT_NAME,
            reply_markup=back_keyboard(),
            user_id=query.from_user.id,          # ← CHANGED: pass the user into the flow
        )
        return

    # Unknown/stale callback: return the user to a valid screen.
    await show_main_menu(message)


@router.message()
async def fallback_message_handler(message: Message, bot: Bot) -> None:
    """Check membership on every incoming message, not only button presses."""
    if not message.from_user:
        return

    result = await check_membership(bot, message.from_user.id)
    if result is not True:
        await message.answer(
            "🔒 Join the channel to continue, then verify your membership.",
            reply_markup=join_keyboard(),
        )
        return

    if receipt.is_active(message.from_user.id):   # ← CHANGED: route replies into the flow
        await receipt.handle_message(message)
        return

    await message.answer(
        "Use /start to open the menu.",
        reply_markup=main_menu_keyboard(),
    )


# ---------------------------------------------------------------------------
# Render web service health endpoint
# ---------------------------------------------------------------------------

async def health_check(_request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "banera-join-bot"})


async def start_health_server(
    dispatcher: Optional[Dispatcher] = None,
    bot: Optional[Bot] = None,
    webhook_secret: Optional[str] = None,
) -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", health_check)
    app.router.add_get("/health", health_check)
    if dispatcher is not None and bot is not None and webhook_secret:
        SimpleRequestHandler(
            dispatcher=dispatcher,
            bot=bot,
            secret_token=webhook_secret,
        ).register(app, path=WEBHOOK_PATH)
        setup_application(app, dispatcher, bot=bot)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=PORT)
    await site.start()
    log.info("Health server listening on port %s", PORT)
    return runner


async def verify_bot_is_channel_admin(bot: Bot) -> None:
    """Fail early with a clear log if the channel admin setup is incomplete."""
    me = await bot.get_me()
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_ID, user_id=me.id)
    except TelegramAPIError as exc:
        raise RuntimeError(
            f"Could not read membership for {CHANNEL_ID}. Check CHANNEL_ID and that the bot "
            f"is an administrator in the channel. Telegram said: {exc}"
        ) from exc
    status = member.status.value if hasattr(member.status, "value") else str(member.status)
    if status not in {"creator", "administrator"}:
        raise RuntimeError(
            f"The bot @{me.username or me.id} is not an administrator in {CHANNEL_ID}. "
            "Add it as a channel administrator, then redeploy/restart."
        )
    log.info("Channel admin check passed for @%s in %s", me.username, CHANNEL_ID)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Add it in Render environment variables.")
    if not CHANNEL_ID or not CHANNEL_URL:
        raise RuntimeError("CHANNEL_ID and CHANNEL_URL must be configured.")

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    health_runner: Optional[web.AppRunner] = None

    try:
        await verify_bot_is_channel_admin(bot)
        log.info("%s is starting with open button %s", BOT_NAME, OPEN_BUTTON_INDEX)
        allowed_updates = dispatcher.resolve_used_update_types()

        if WEBHOOK_BASE_URL:
            webhook_secret = hashlib.sha256(BOT_TOKEN.encode("utf-8")).hexdigest()
            health_runner = await start_health_server(
                dispatcher=dispatcher,
                bot=bot,
                webhook_secret=webhook_secret,
            )
            await bot.set_webhook(
                url=f"{WEBHOOK_BASE_URL}{WEBHOOK_PATH}",
                secret_token=webhook_secret,
                allowed_updates=allowed_updates,
            )
            log.info("Telegram webhook is active at %s%s", WEBHOOK_BASE_URL, WEBHOOK_PATH)
            await asyncio.Event().wait()
        else:
            log.warning(
                "No webhook URL configured; using long polling. Set WEBHOOK_BASE_URL "
                "or deploy to Render so RENDER_EXTERNAL_URL is available."
            )
            health_runner = await start_health_server()
            await dispatcher.start_polling(
                bot,
                allowed_updates=allowed_updates,
                close_bot_session=False,
            )
    finally:
        if health_runner is not None:
            await health_runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception:
        log.exception("Bot stopped because startup/runtime setup failed")
        raise
