# Banera Join-Gated Telegram Bot

A fresh Python Telegram bot starter built with **aiogram 3.34.0**. It checks channel membership live before handling every button press and every incoming message.

## What is included

- `/start` shows the channel-join screen to users who are not members.
- The join screen has a channel link and an **I've joined — verify** button.
- Successful verification edits that same bot message into the four-choice menu.
- Each of the four button labels is configured in Render environment variables.
- One button is open; the other three return a locked alert.
- `OPEN_BUTTON_INDEX` selects the open button (1–4, default 1).
- `features.py` contains the placeholder entry point for the first feature.
- `/health` and `/` HTTP endpoints are provided for Render.
- No positive membership cache is used, so leaving the channel is detected on the next bot interaction.

## Important: make the bot an admin in the channel

Telegram only guarantees `getChatMember` checks for other users when the bot is an administrator in the channel. Add the bot to **@banera_exe** as a channel administrator before starting the service. It does not need posting or deletion permissions; administrator status is needed for reliable membership checks.

The bot cannot promote itself. A channel owner/admin must add it manually:

1. Open the `banera_exe` channel.
2. Open channel settings / Administrators.
3. Add your bot by its `@username` as an administrator.
4. Save the change.

If the bot is not an admin, startup deliberately fails with a clear message in the Render logs.

## Render environment variables

Set these in **Render → your Web Service → Environment**:

| Variable | Value |
|---|---|
| `BOT_TOKEN` | Token from BotFather |
| `CHANNEL_ID` | `@banera_exe` |
| `CHANNEL_URL` | `https://t.me/banera_exe` |
| `BOT_NAME` | Your preferred bot heading |
| `BUTTON_1_NAME` | Your first button label |
| `BUTTON_2_NAME` | Your second button label |
| `BUTTON_3_NAME` | Your third button label |
| `BUTTON_4_NAME` | Your fourth button label |
| `OPEN_BUTTON_INDEX` | `1`, `2`, `3`, or `4`; default is `1` |
| `PORT` | Render provides this automatically; local default is `10000` |

All four button-name variables are read from the environment. You may choose any one of them as the open button by setting `OPEN_BUTTON_INDEX`. The other three show a lock icon and are locked.

## Deploy on Render Free

### Option A — Blueprint

1. Upload this project to a new GitHub repository.
2. In Render, select **New → Blueprint** and connect that repository.
3. Render reads `render.yaml` and creates the Python Web Service.
4. Add the `BOT_TOKEN` and the four button-name values when prompted (or in the service Environment page).
5. Confirm that the bot is already an administrator in `@banera_exe`.
6. Deploy. Check the logs for `Channel admin check passed`.

### Option B — Create the Web Service manually

- **Runtime:** Python 3
- **Build command:** `pip install -r requirements.txt`
- **Start command:** `python bot.py`
- **Health check path:** `/health`
- **Plan:** Free

Then add the environment variables from the table above.

## Run locally

Python 3.11 or newer is required.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
export BOT_TOKEN="YOUR_BOT_TOKEN"
python bot.py
```

On Windows PowerShell, use `$env:BOT_TOKEN="YOUR_BOT_TOKEN"` instead of `export`.

## Add the first feature

Open `features.py` and replace the body of `show_first_feature()` with the feature logic. The menu, live join check, and back-to-menu button are already wired. The handler is called only after a fresh membership check succeeds.

## Render Free plan note

Render Free Web Services spin down after 15 minutes without inbound HTTP requests. A sleeping service cannot process Telegram polling updates until the service wakes again, and the first request can take about a minute to wake it. The `/health` endpoint is available for monitoring, but it does not make the service permanently awake by itself. For a bot that must process updates continuously, use a hosting plan that does not spin down.
