
"""OPay receipt filler.

Collects details step-by-step in chat, then renders them onto the blank
`empty.png` template with Pillow. All step messages are edited in place
(Telegram only allows bots to edit their own messages, so we store the
flow message id and always edit that one).

Fonts (Roboto-Regular.ttf / Roboto-Bold.ttf) and the template
(empty.png) all live in the repository root, next to this file.
"""

from __future__ import annotations

import logging
import os
import random
import re
from datetime import datetime
from html import escape
from io import BytesIO
from typing import Any, Dict, List, Optional

from PIL import Image, ImageDraw, ImageFont
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

log = logging.getLogger("receipt")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.getenv("RECEIPT_TEMPLATE", os.path.join(BASE_DIR, "empty.png"))

if not os.path.exists(TEMPLATE_PATH):
    log.warning("Receipt template not found at %s — uploads will fail until empty.png is present.", TEMPLATE_PATH)


# ---------------------------------------------------------------------------
# Fonts — repo root first, RECEIPT_FONT_DIR override, system fonts last.
# ---------------------------------------------------------------------------

_FONT_DIR = os.getenv("RECEIPT_FONT_DIR", "").strip() or BASE_DIR

_SYSTEM_REG = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
]
_SYSTEM_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
]

_font_cache: Dict[tuple, ImageFont.FreeTypeFont] = {}


def _resolve_font(bold: bool) -> Optional[str]:
    candidates: List[str] = []
    if os.path.isdir(_FONT_DIR):
        preferred = "Roboto-Bold.ttf" if bold else "Roboto-Regular.ttf"
        preferred_path = os.path.join(_FONT_DIR, preferred)
        if os.path.exists(preferred_path):
            candidates.append(preferred_path)
        for name in sorted(os.listdir(_FONT_DIR)):
            low = name.lower()
            if not low.endswith((".ttf", ".otf")):
                continue
            if "italic" in low or "oblique" in low or "light" in low or "thin" in low:
                continue
            is_bold = "bold" in low or "black" in low or "semib" in low
            if is_bold == bold:
                candidates.append(os.path.join(_FONT_DIR, name))
    candidates.extend(_SYSTEM_BOLD if bold else _SYSTEM_REG)
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


_REG_PATH = _resolve_font(False)
_BOLD_PATH = _resolve_font(True)
if not _REG_PATH or not _BOLD_PATH:
    log.warning(
        "No usable font found. Upload Roboto-Regular.ttf and Roboto-Bold.ttf "
        "to the repository root, next to bot.py."
    )


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    path = _BOLD_PATH if bold else _REG_PATH
    if not path:
        raise RuntimeError(
            "No TTF font available. Upload Roboto-Regular.ttf and "
            "Roboto-Bold.ttf to the repository root."
        )
    key = (path, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, size)
    return _font_cache[key]


# ---------------------------------------------------------------------------
# Random IDs and helpers
# ---------------------------------------------------------------------------

def _gen_transaction_no() -> str:
    return "5475" + "".join(str(random.randint(0, 9)) for _ in range(19))


def _gen_session_id() -> str:
    return str(random.randint(10**28, 10**29 - 1))


def _mask_sender_account(acct: str) -> str:
    if len(acct) >= 7:
        return f"{acct[:3]}****{acct[-3:]}"
    return "*" * max(0, len(acct) - 2) + acct[-2:]


def _day_suffix(day: int) -> str:
    if 11 <= day <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _auto_date() -> str:
    now = datetime.now()
    return f"{now:%b} {now.day}{_day_suffix(now.day)}, {now:%Y} {now:%H:%M:%S}"


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

SCALE = 2  # supersample for smooth glyph edges
REFERENCE_SIZE = (540, 794)  # coordinates below are specified in sample-image pixels


def _fit_size(draw: ImageDraw.ImageDraw, text: str, bold: bool, size: int, max_width: int) -> int:
    while size > 9:
        if draw.textlength(text, font=_font(size, bold)) <= max_width:
            return size
        size -= 1
    return size


def _wrap_by_pixels(draw: ImageDraw.ImageDraw, text: str, bold: bool, size: int, max_width: int) -> List[str]:
    words = text.split()
    if not words:
        return [""]
    lines: List[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if draw.textlength(candidate, font=_font(size, bold)) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def render_receipt(
    *,
    amount: int,
    date: str,
    recipient_name: str,
    recipient_bank: str,
    recipient_account: str,
    sender_name: str,
    sender_bank: str,
    sender_account: str,
) -> bytes:
    """Draw a completed receipt onto empty.png and return PNG bytes."""
    base = Image.open(TEMPLATE_PATH).convert("RGB")
    w, h = base.size
    canvas = base.resize((w * SCALE, h * SCALE), Image.LANCZOS)
    draw = ImageDraw.Draw(canvas)
    sx = w / REFERENCE_SIZE[0]
    sy = h / REFERENCE_SIZE[1]
    font_scale = (sx + sy) / 2

    def scaled_font_size(size: int) -> int:
        return max(1, round(size * font_scale * SCALE))

    def put_text(xy, text, size, color, bold=False, max_w=None, anchor="mm"):
        if not text:
            return
        font_size = scaled_font_size(size)
        if max_w is not None:
            font_size = _fit_size(
                draw, text, bold, font_size, round(max_w * sx * SCALE)
            )
        font = _font(font_size, bold)
        draw.text((round(xy[0] * sx * SCALE), round(xy[1] * sy * SCALE)),
                  text, font=font, fill=color, anchor=anchor)

    GREEN = (27, 166, 137)
    GRAY = (145, 145, 145)
    DARK = (51, 51, 51)
    NOTICE = (174, 54, 54)

    # Coordinates and font sizes are in the 540 x 794 reference-image space.
    # 1) Amount — centered in the open space above the success line.
    put_text((270, 151), f"₦{amount:,}.00", 32, GREEN, bold=True, max_w=240)

    # 2) The template contains a baked-in example date; clear that strip first
    # so a user-provided date does not print on top of it.
    draw.rectangle((round(176 * sx * SCALE), round(212 * sy * SCALE),
                    round(364 * sx * SCALE), round(240 * sy * SCALE)),
                   fill=(255, 255, 255))
    put_text((270, 226), date, 13, GRAY, max_w=340)

    # 3) Recipient name starts beside the pre-printed "Recipient Details" label.
    name_font_size = scaled_font_size(18)
    name_width = round(278 * sx * SCALE)
    name_lines = _wrap_by_pixels(
        draw, recipient_name.upper(), True, name_font_size, name_width
    )
    line_size = min(
        (_fit_size(draw, line, True, name_font_size, name_width) for line in name_lines),
        default=name_font_size,
    )
    line_h = round(21 * sy * SCALE)
    # The printed "Recipient Details" label is centered at about y=309 in
    # reference coordinates. Pin the first line there for both one- and
    # multi-line names; wrapping must not move a single-line name down.
    y = round(309 * sy * SCALE)
    for line in name_lines:
        draw.text((round(202 * sx * SCALE), y), line, font=_font(line_size, True),
                  fill=DARK, anchor="lm")
        y += line_h

    # 4) Right-align bank/account and sender values in their printed rows.
    put_text((484, 350), f"{recipient_bank} |", 16, DARK,
             max_w=290, anchor="rm")
    put_text((484, 374), recipient_account, 16, DARK,
             max_w=290, anchor="rm")
    put_text((484, 424), sender_name.upper(), 17, DARK, bold=True,
             max_w=290, anchor="rm")
    put_text((484, 447), f"{sender_bank} | {_mask_sender_account(sender_account)}",
             16, GRAY, max_w=290, anchor="rm")

    # 5) Values sit to the right of the template's existing labels.
    put_text((484, 495), _gen_transaction_no(), 15, GRAY,
             max_w=244, anchor="rm")

    put_text((484, 556), _gen_session_id(), 15, GRAY,
             max_w=290, anchor="rm")

    # Keep generated examples unmistakably labeled as non-transaction samples.
    put_text((270, 270), "SAMPLE — NOT A REAL TRANSACTION", 12, NOTICE,
             bold=True, max_w=360)

    out = canvas.resize((w, h), Image.LANCZOS)
    buf = BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Conversation flow — all steps edit ONE bot message (no message spam).
# ---------------------------------------------------------------------------

STEPS = (
    "amount",
    "date",
    "recipient_name",
    "recipient_bank",
    "recipient_account",
    "sender_name",
    "sender_bank",
    "sender_account",
)

PROMPTS = {
    "amount":           "💰 Send the <b>amount</b> — numbers only.\nExample: <code>50000</code>",
    "date":             "📅 Send the <b>date &amp; time</b> exactly as it should appear.\nSend <code>auto</code> to use the current time.",
    "recipient_name":   "👤 Send the <b>recipient account name</b>",
    "recipient_bank":   "🏦 Send the <b>recipient bank</b>",
    "recipient_account":"🔢 Send the <b>recipient account number</b>",
    "sender_name":      "👤 Send the <b>sender account name</b>",
    "sender_bank":      "🏦 Send the <b>sender bank</b>",
    "sender_account":   "🔢 Send the <b>sender account number</b>",
}

# user_id -> {"step": ..., "data": {...}, "chat_id": ..., "flow_message_id": ...}
sessions: Dict[int, dict] = {}


def is_active(user_id: int) -> bool:
    return user_id in sessions


def cancel(user_id: int) -> None:
    sessions.pop(user_id, None)


def _flow_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Cancel", callback_data="menu")],
    ])


def _done_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🆕 New receipt", callback_data="receipt:new")],
        [InlineKeyboardButton(text="⬅ Back to menu", callback_data="menu")],
    ])


async def _edit_flow(bot, chat_id: int, message_id: int, text: str, reply_markup: InlineKeyboardMarkup) -> None:
    """Edit the one stored flow message. Falls back to a new message only
    if editing is impossible (e.g. flow message deleted by the user)."""
    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=reply_markup,
        )
        return
    except Exception:
        pass
    try:
        await bot.send_message(chat_id, text, reply_markup=reply_markup)
    except Exception:
        log.exception("Could not update flow message")


def _prompt_text(step: str, error: Optional[str] = None) -> str:
    idx = STEPS.index(step) + 1
    body = (
        "<b>🧾 OPay Receipt</b>\n\n"
        f"<b>Step {idx}/{len(STEPS)}</b>\n\n"
        f"{PROMPTS[step]}"
    )
    if error:
        body += f"\n\n⚠️ {error}"
    return body


async def start_flow(message: Message) -> None:
    """message here is the bot's own menu message (button press) — editable."""
    if not message.from_user:  # pragma: no cover — bot messages always have this
        pass
    user_id: int
    # start_flow is called from a callback on a bot message; resolve the user
    # from the callback context is handled in bot.py, so here we use chat-based
    # bookkeeping: the session key is set by the caller via query.from_user.id.
    raise NotImplementedError


async def start_flow_for_user(user_id: int, message: Message) -> None:
    """Create the session and show step 1 on the given (bot-owned) message."""
    sessions[user_id] = {
        "step": "amount",
        "data": {},
        "chat_id": message.chat.id,
        "flow_message_id": message.message_id,
    }
    await _edit_flow(
        message.bot,
        message.chat.id,
        message.message_id,
        _prompt_text("amount"),
        _flow_keyboard(),
    )


def _validate(step: str, raw: str) -> Any:
    raw = (raw or "").strip()

    if step == "amount":
        digits = re.sub(r"[^\d]", "", raw)
        if not digits:
            return None, "Amount must be numbers only."
        value = int(digits)
        if not (1 <= value <= 99_999_999_999):
            return None, "Amount looks invalid."
        return value, None

    if step == "date":
        if raw.lower() in ("auto", "now"):
            return _auto_date(), None
        if not (4 <= len(raw) <= 40):
            return None, "Date text should be 4–40 characters."
        return raw, None

    if step in ("recipient_name", "sender_name"):
        if not re.fullmatch(r"[A-Za-z .,'\-]{2,40}", raw):
            return None, "Use 2–40 letters (spaces, . ' - allowed)."
        return raw.upper(), None

    if step in ("recipient_bank", "sender_bank"):
        if not re.fullmatch(r"[A-Za-z0-9 .,&'\-]{2,40}", raw):
            return None, "Use 2–40 characters."
        return raw, None

    if step in ("recipient_account", "sender_account"):
        digits = re.sub(r"[^\d]", "", raw)
        if not (6 <= len(digits) <= 15):
            return None, "Account numbers are 6–15 digits."
        return digits, None

    return raw, None


async def handle_message(message: Message) -> None:
    """Process one user reply. Edits the stored flow message — never spams."""
    user = message.from_user
    if not user:
        return

    state = sessions.get(user.id)
    if not state:
        return

    bot = message.bot
    chat_id = state["chat_id"]
    flow_message_id = state["flow_message_id"]

    step = state["step"]
    raw = (message.text or "").strip()

    if raw.lower() in ("/cancel", "cancel"):
        cancel(user.id)
        await _edit_flow(bot, chat_id, flow_message_id, "🧾 Receipt flow cancelled.", _done_keyboard())
        return

    if not raw:
        await _edit_flow(bot, chat_id, flow_message_id, _prompt_text(step, "Send it as text, please."), _flow_keyboard())
        return

    value, error = _validate(step, raw)
    if error:
        await _edit_flow(bot, chat_id, flow_message_id, _prompt_text(step, error), _flow_keyboard())
        return

    state["data"][step] = value

    next_index = STEPS.index(step) + 1
    if next_index < len(STEPS):
        state["step"] = STEPS[next_index]
        await _edit_flow(
            bot,
            chat_id,
            flow_message_id,
            f"✅ Saved: <b>{escape(str(value))}</b>\n\n" + _prompt_text(state["step"]),
            _flow_keyboard(),
        )
        return

    # All steps collected — render and deliver.
    data = state["data"]
    cancel(user.id)
    await _edit_flow(bot, chat_id, flow_message_id, "⏳ Generating your receipt…", _flow_keyboard())

    try:
        png = render_receipt(
            amount=data["amount"],
            date=data["date"],
            recipient_name=data["recipient_name"],
            recipient_bank=data["recipient_bank"],
            recipient_account=data["recipient_account"],
            sender_name=data["sender_name"],
            sender_bank=data["sender_bank"],
            sender_account=data["sender_account"],
        )
    except Exception:
        log.exception("Receipt rendering failed")
        await _edit_flow(
            bot,
            chat_id,
            flow_message_id,
            "❌ Could not generate the receipt. Make sure <code>empty.png</code> and the two "
            "Roboto .ttf files are uploaded to the repository root, then try again.",
            _done_keyboard(),
        )
        return

    photo = BufferedInputFile(png, filename="receipt.png")
    try:
        await bot.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption="🧾 <b>Receipt ready</b>",
            reply_markup=_done_keyboard(),
        )
        try:
            await _edit_flow(bot, chat_id, flow_message_id, "✅ Receipt delivered above.", _flow_keyboard())
        except Exception:
            pass
    except Exception:
        log.exception("Failed to send receipt image")
        await _edit_flow(bot, chat_id, flow_message_id, "❌ Failed to send the image. Try again.", _done_keyboard())
