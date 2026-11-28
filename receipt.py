"""OPay receipt filler.

Collects details step-by-step in chat, then renders them onto the blank
`empty.png` template with Pillow. Text is drawn directly onto the image
(no background boxes), antialiased, and supersampled 2x then downscaled
with Lanczos so it blends smoothly with the original receipt graphics.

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
from typing import Dict, List, Optional

from PIL import Image, ImageDraw, ImageFont
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

log = logging.getLogger("receipt")

# All assets live in the repo root, right beside this file.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_PATH = os.getenv("RECEIPT_TEMPLATE", os.path.join(BASE_DIR, "empty.png"))

if not os.path.exists(TEMPLATE_PATH):
    log.warning("Receipt template not found at %s — uploads will fail until empty.png is present.", TEMPLATE_PATH)


# ---------------------------------------------------------------------------
# Fonts — looked up in:
#   1. RECEIPT_FONT_DIR env var (optional override)
#   2. the repo root, next to this file (Roboto-Regular.ttf / Roboto-Bold.ttf)
#   3. common system font locations (fallback if user forgets to upload)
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
    # 1+2: repo root first
    root_candidates: List[str] = []
    if os.path.isdir(_FONT_DIR):
        preferred = (
            "Roboto-Bold.ttf" if bold else "Roboto-Regular.ttf"
        )
        preferred_path = os.path.join(_FONT_DIR, preferred)
        if os.path.exists(preferred_path):
            root_candidates.append(preferred_path)
        # Any sane fallback ttf in the root, matching weight if possible.
        for name in sorted(os.listdir(_FONT_DIR)):
            low = name.lower()
            if not low.endswith((".ttf", ".otf")):
                continue
            if "italic" in low or "oblique" in low or "light" in low or "thin" in low:
                continue
            is_bold = "bold" in low or "black" in low or "semib" in low
            if is_bold == bold:
                root_candidates.append(os.path.join(_FONT_DIR, name))

    # 3: system fonts last
    root_candidates.extend(_SYSTEM_BOLD if bold else _SYSTEM_REG)

    for path in root_candidates:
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

# Placements come from the pixel analysis of the 540x794 template.
# xy = center of each highlighted region. Colors/sizes matched to samples:
# green amount, gray metadata, dark-gray names.

SCALE = 2  # supersample for smooth, realistic glyph edges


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

    def put_text(xy, text, size, color, bold=False, max_w=None):
        if not text:
            return
        if max_w is not None:
            size = _fit_size(draw, text, bold, size, max_w)
        font = _font(size, bold)
        # No background, no fill box — antialiased glyphs only.
        draw.text((xy[0] * SCALE, xy[1] * SCALE), text, font=font, fill=color, anchor="mm")

    GREEN = (76, 175, 80)          # ≈ #4CAF50
    GRAY = (158, 158, 158)         # ≈ #9E9E9E
    DARK = (51, 51, 51)            # ≈ #333333

    # 1) Amount — big green, centered at (279, 152)
    put_text((279, 152), f"₦{amount:,}.00", 32, GREEN, bold=True, max_w=180)

    # 2) Date — small gray, centered at (287, 232)
    put_text((287, 232), date, 13, GRAY, max_w=172)

    # 3) Recipient name — dark gray, wrapped, centered block at (303, 307)
    name_lines = _wrap_by_pixels(draw, recipient_name.upper(), True, 30, 168)
    line_size = 30
    for line in name_lines:
        line_size = min(line_size, _fit_size(draw, line, True, 30, 168))
    line_h = int(line_size * 1.15)
    block_h = line_h * len(name_lines)
    y = 307 - (block_h - line_h) / 2
    for line in name_lines:
        put_text((303, int(y)), line, line_size, DARK, bold=True, max_w=168)
        y += line_h

    # 4) Three info lines inside region (275,337)-(495,468):
    #    line 1: recipient bank | recipient account   (dark, not starred)
    #    line 2: sender name                             (dark)
    #    line 3: sender bank | sender account           (gray, starred)
    line1 = f"{recipient_bank} | {recipient_account}"
    line2 = f"Sender: {sender_name}"
    line3 = f"{sender_bank} | {_mask_sender_account(sender_account)}"
    ys = (357, 402, 447)
    put_text((383, ys[0]), line1, 19, DARK,  max_w=214)
    put_text((383, ys[1]), line2, 19, DARK,  max_w=214)
    put_text((383, ys[2]), line3, 19, GRAY,  max_w=214)

    # 5) Transaction No. — auto-generated, gray, centered at (370, 496)
    put_text((370, 496), f"Transaction No. {_gen_transaction_no()}", 16, GRAY, max_w=215)

    # 6) Session ID — auto-generated, gray, centered at (354, 544)
    put_text((354, 544), f"Session ID {_gen_session_id()}", 16, GRAY, max_w=280)

    out = canvas.resize((w, h), Image.LANCZOS)
    buf = BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Conversation flow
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


async def _edit(target: Message, text: str, reply_markup: InlineKeyboardMarkup) -> None:
    try:
        await target.edit_text(text, reply_markup=reply_markup)
    except Exception:
        try:
            await target.answer(text, reply_markup=reply_markup)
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
    if not message.from_user:
        return
    sessions[message.from_user.id] = {"step": "amount", "data": {}}
    await _edit(message, _prompt_text("amount"), _flow_keyboard())


def _validate(step: str, raw: str):
    """Return (value, error)."""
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
    """Process one user reply inside the flow. Membership gate runs before this."""
    user = message.from_user
    if not user:
        return

    state = sessions.get(user.id)
    if not state:
        await start_flow(message)
        return

    step = state["step"]
    raw = (message.text or "").strip()

    if raw.lower() in ("/cancel", "cancel", "❌ cancel"):
        cancel(user.id)
        await _edit(
            message,
            "🧾 Receipt flow cancelled.",
            InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🆕 New receipt", callback_data="receipt:new")],
                [InlineKeyboardButton(text="⬅ Back to menu", callback_data="menu")],
            ]),
        )
        return

    if not raw:
        await _edit(message, _prompt_text(step, "Send it as text, please."), _flow_keyboard())
        return

    value, error = _validate(step, raw)
    if error:
        await _edit(message, _prompt_text(step, error), _flow_keyboard())
        return

    state["data"][step] = value

    next_index = STEPS.index(step) + 1
    if next_index < len(STEPS):
        state["step"] = STEPS[next_index]
        await _edit(
            message,
            f"✅ Saved: <b>{escape(str(value))}</b>\n\n" + _prompt_text(state["step"]),
            _flow_keyboard(),
        )
        return

    # All steps collected — render and deliver.
    data = state["data"]
    cancel(user.id)
    await _edit(message, "⏳ Generating your receipt…", _flow_keyboard())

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
        await _edit(
            message,
            "❌ Could not generate the receipt. Make sure <code>empty.png</code> and the two "
            "Roboto .ttf files are uploaded to the repository root, then try again.",
            _done_keyboard(),
        )
        return

    photo = BufferedInputFile(png, filename="receipt.png")
    try:
        await message.answer_photo(
            photo=photo,
            caption="🧾 <b>Receipt ready</b>",
            reply_markup=_done_keyboard(),
        )
        try:
            await message.edit_text("✅ Receipt delivered above.")
        except Exception:
            pass
    except Exception:
        log.exception("Failed to send receipt image")
        await _edit(message, "❌ Failed to send the image. Try again.", _done_keyboard())
