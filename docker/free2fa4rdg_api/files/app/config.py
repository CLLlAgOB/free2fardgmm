# config.py
# Copyright (C) 2026 Voloskov Aleksandr Nikolaevich

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Configuration parameters.

This build supports **both** Telegram and MAX bots inside one API container.
The database schema keeps the original `telegram_id` column and adds `max_id`.
"""

import os


class Config:  # pylint: disable=too-few-public-methods
    # Shared only by FreeRADIUS and this API. It must be provisioned before
    # startup; accepting the first key seen on the network creates a TOFU race.
    API_KEY = os.getenv("FREE2FA_API_KEY", "")

    # =========================
    # i18n
    # =========================
    # Preferred: FREE2FA_LANG (ru/en). Fallbacks for backward compatibility.
    LANGUAGE = os.getenv(
        "FREE2FA_LANG",
        os.getenv("FREE2FA_TELEGRAM_BOT_LANGUAGE", "ru"),
    ).lower()

    # =========================
    # Telegram
    # =========================
    # Keep old name TOKEN for backward compatibility with telegram-only build.
    TOKEN = os.environ.get("FREE2FA_TELEGRAM_BOT_TOKEN", "none")
    # Kept for upgrades from the Telegram-only release. Empty disables proxy.
    # Supported examples: socks5://host:1080 and http://host:3128.
    TELEGRAM_BOT_PROXY = (
        os.environ.get("FREE2FA_TELEGRAM_BOT_PROXY", "").strip() or None
    )

    # =========================
    # MAX
    # =========================
    MAX_BOT_TOKEN = os.getenv("FREE2FA_MAX_BOT_TOKEN", "")
    MAX_API_BASE = os.getenv(
        "FREE2FA_MAX_API", "https://platform-api2.max.ru"
    ).rstrip("/")
    MAX_WEBHOOK_PATH = os.getenv("FREE2FA_MAX_WEBHOOK_PATH", "/max/webhook")
    MAX_WEBHOOK_SECRET = os.getenv("FREE2FA_MAX_WEBHOOK_SECRET", "")
    HTTP_TIMEOUT = float(os.getenv("FREE2FA_HTTP_TIMEOUT", "10"))

    # =========================
    # Bot / API behavior
    # =========================
    MAX_MESSAGE_LENGTH = int(os.environ.get("FREE2FA_MAX_MESSAGE_LENGTH", 100))

    # Staged onboarding: create unknown users as 0/0 and temporarily allow a
    # user who has no ID in any currently enabled messenger.
    AUTO_REG_ENABLED = os.environ.get(
        "FREE2FA_AUTO_REG_ENABLED", "false").lower() == "true"

    # Without confirmation to log in to the server:
    # allow access for users with ids 0/0 (no messenger configured).
    BYPASS_ENABLED = os.environ.get(
        "FREE2FA_BYPASS_ENABLED", "false").lower() == "true"

    # How many seconds are given to respond (RADIUS side should be FREE2FA_TIMEOUT + 1)
    FREE2FA_TIMEOUT = int(os.environ.get("FREE2FA_TIMEOUT", 20))

    # Allow all users without a push request if API is unavailable
    ALLOW_API_FAILURE_PASS = os.environ.get(
        "ALLOW_API_FAILURE_PASS", "false").lower() == "true"

    # Unsafe switches are useful during staged onboarding and tests, but their
    # combined effect must be explicitly acknowledged.
    UNSAFE_MODE_ACK = os.environ.get(
        "FREE2FA_UNSAFE_MODE_ACK", "false").lower() == "true"
