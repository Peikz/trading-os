"""Sends one Telegram test message (Emil, 14 Dec 2026): checks the bot token and chat id.

uv run python scripts/telegram_test.py

Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in the environment (GitHub: the "Telegram test"
workflow). Prints one status line only: sent (N chars), failed (HTTP code) or not set up.
Exits 1 unless the message was sent.
"""

from __future__ import annotations

import datetime as dt

from trading_os import notify


def main() -> int:
    now = dt.datetime.now(dt.UTC)
    message = notify.Message(
        "Trading OS · Telegram test",
        "Telegram is working. The scheduled pushes come here and to ntfy.\n"
        f"Sent {now:%d %b %H:%M} UTC.",
    )
    return 0 if notify.push_telegram(message) else 1


if __name__ == "__main__":
    raise SystemExit(main())
