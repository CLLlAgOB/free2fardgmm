# main.py
# Copyright (C) 2026 Voloskov Aleksandr Nikolaevich

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Single API service that supports Telegram and MAX bots simultaneously.

Key points:
- DB schema keeps `telegram_id` and adds `max_id`.
- `telegram_id == 0` and `max_id == 0` means "registered but no messenger".
- Any negative id (e.g. -1) is treated as a hard block (403) and is NOT bypassed.
- `/authorize` returns 200 only for bypass, a positive ID in an enabled
  messenger, or the explicitly acknowledged AUTO_REG transition.

Both bots share the same in-memory `auth_requests` so the user may approve in either app.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional, Tuple

import aiosqlite
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from aiogram import Bot as TgBot, types as tg_types, Dispatcher as TgDispatcher
from aiogram.dispatcher.router import Router
from aiogram.filters import Command
from aiogram import exceptions as aiogram_exceptions
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.client.session.aiohttp import AiohttpSession

from maxapi import Bot as MaxBot, Dispatcher as MaxDispatcher, F as MaxF
from maxapi.types import MessageCreated

from config import Config


# =========================
# i18n
# =========================
if Config.LANGUAGE == "ru":
    import ru_ru as loc
elif Config.LANGUAGE == "en":
    import en_en as loc
else:
    import en_en as loc


# =========================
# FastAPI init
# =========================
app = FastAPI()

DATABASE_PATH = "/opt/db/users.db"

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("free2fa4rdg")

logging_config = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {
            "()": "uvicorn.logging.DefaultFormatter",
            "fmt": LOG_FORMAT,
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
    },
}


# =========================
# Common in-memory state
# =========================
# username -> allow/deny
auth_requests: dict[str, bool] = {}
# A consumed marker prevents the other messenger from resolving the same
# challenge again after /authenticate has already returned.
consumed_auth_requests: set[str] = set()
# A generation prevents an old expiry task from deleting a newer decision.
auth_request_generations: dict[str, int] = {}

# Keep strong references to detached delivery tasks and always retrieve their
# exceptions.  /authorize must return promptly even when one messenger API is
# waiting for its own network timeout.
background_tasks: set[asyncio.Task] = set()
auth_dispatch_tasks: dict[str, asyncio.Task] = {}


def response_200():
    return JSONResponse(status_code=200, content={"Reply-Message": "OK"})


def response_403():
    return JSONResponse(status_code=403, content={"Reply-Message": "Forbidden"})


def response_404():
    return JSONResponse(status_code=404, content={"Reply-Message": "Not Found"})


def response_408():
    return JSONResponse(status_code=408, content={"Reply-Message": "Timeout"})


# =========================
# Message limiters (one per messenger)
# =========================
class MessageLimiter:
    """Simple per-second limiter that cannot block another messenger."""

    def __init__(self, max_messages_per_second: int = 30):
        self.max_messages_per_second = max_messages_per_second
        self.message_count = 0
        self.message_count_lock = asyncio.Lock()

    async def reset_message_count(self):
        while True:
            await asyncio.sleep(1)
            self.message_count = 0

    async def wait_for_message_slot(self):
        while True:
            async with self.message_count_lock:
                if self.message_count < self.max_messages_per_second:
                    self.message_count += 1
                    return
            await asyncio.sleep(0.05)


telegram_message_limiter = MessageLimiter()
max_message_limiter = MessageLimiter()


# =========================
# API key verification
# =========================
class ClientKeyVerifier:
    @classmethod
    def verify_key(cls, key: str):
        if Config.API_KEY and hmac.compare_digest(Config.API_KEY, key):
            return "valid"
        logger.warning("Invalid API KEY")
        return "invalid"


class AuthorizeRequest(BaseModel):
    user_name: str = Field(min_length=1, max_length=255)
    client_key: str = Field(min_length=32, max_length=256)


class AuthenticateRequest(BaseModel):
    user_name: str = Field(min_length=1, max_length=255)
    client_key: str = Field(min_length=32, max_length=256)


# =========================
# DB helpers
# =========================
async def ensure_users_schema() -> None:
    """Create users table and add missing columns (safe migration).

    Safe for an existing DB that had only (domain_and_username, telegram_id, is_bypass).
    """
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                domain_and_username TEXT PRIMARY KEY UNIQUE,
                telegram_id INTEGER,
                max_id INTEGER,
                is_bypass BOOLEAN NOT NULL DEFAULT FALSE
            )
            """
        )
        # Backward-compatible migration: add max_id if missing
        cols: set[str] = set()
        async with db.execute("PRAGMA table_info(users)") as cur:
            async for row in cur:
                # row[1] is column name
                cols.add(str(row[1]))

        if "max_id" not in cols:
            logger.info("DB migration: add column max_id")
            await db.execute("ALTER TABLE users ADD COLUMN max_id INTEGER")

        # Normalize NULL -> 0 to simplify logic
        await db.execute("UPDATE users SET telegram_id = 0 WHERE telegram_id IS NULL")
        await db.execute("UPDATE users SET max_id = 0 WHERE max_id IS NULL")
        await db.commit()


async def find_user_by_domain(domain_and_username: str) -> Tuple[Optional[int], Optional[int], Optional[bool]]:
    """Returns (telegram_id, max_id, is_bypass) or (None, None, None) if not found."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        query = (
            "SELECT telegram_id, max_id, is_bypass "
            "FROM users "
            "WHERE domain_and_username = ?"
        )
        async with db.execute(query, (domain_and_username,)) as cur:
            row = await cur.fetchone()
            if not row:
                return None, None, None
            return int(row[0] or 0), int(row[1] or 0), bool(row[2])


async def create_new_user(domain_and_username: str, telegram_id: int = 0, max_id: int = 0, is_bypass: bool = False) -> bool:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        query = (
            "INSERT INTO users (domain_and_username, telegram_id, max_id, is_bypass) "
            "VALUES (?, ?, ?, ?)"
        )
        try:
            await db.execute(query, (domain_and_username, int(telegram_id), int(max_id), bool(is_bypass)))
            await db.commit()
            return True
        except aiosqlite.IntegrityError:
            return False


def _is_hard_block(tg_id: Optional[int], max_id: Optional[int]) -> bool:
    """Negative ids mean "deny always" (e.g. -1)."""
    return (tg_id is not None and tg_id < 0) or (max_id is not None and max_id < 0)


def telegram_enabled() -> bool:
    return bool(Config.TOKEN) and str(Config.TOKEN).lower() != "none"


def max_enabled() -> bool:
    return bool(Config.MAX_BOT_TOKEN)


def has_enabled_messenger(
    telegram_id: Optional[int],
    max_id: Optional[int],
) -> bool:
    """Return whether this user can receive a request in an enabled channel."""
    has_tg = telegram_enabled() and bool(telegram_id and telegram_id > 0)
    has_max = max_enabled() and bool(max_id and max_id > 0)
    return has_tg or has_max


def is_auto_reg_transition(
    telegram_id: Optional[int],
    max_id: Optional[int],
) -> bool:
    """Allow staged onboarding while AUTO_REG is explicitly enabled.

    This also covers a legacy Telegram-only user when Telegram is disabled and
    no MAX ID has been assigned yet. Once AUTO_REG is disabled, such a user
    fails closed until an ID for an enabled messenger is configured.
    """
    return Config.AUTO_REG_ENABLED and not has_enabled_messenger(
        telegram_id,
        max_id,
    )


# =========================
# Authenticate flow
# =========================
async def clear_auth_request(
    domain_and_username: str,
    delay: float,
    generation: Optional[int] = None,
):
    await asyncio.sleep(delay)
    if (
        generation is not None
        and auth_request_generations.get(domain_and_username) != generation
    ):
        return
    auth_requests.pop(domain_and_username, None)
    consumed_auth_requests.discard(domain_and_username)


def record_auth_decision(
    normalized_username: str,
    allowed: bool,
    *,
    ttl: Optional[float] = None,
) -> bool:
    """Store the first decision until /authenticate consumes it.

    A one-second lifetime is too short: the messenger callback can arrive
    while FreeRADIUS is still completing /authorize. Keep the result for a
    whole authentication window, but expire it so an abandoned attempt cannot
    authorize a later login.
    """
    if (
        normalized_username in auth_requests
        or normalized_username in consumed_auth_requests
    ):
        return False

    generation = auth_request_generations.get(normalized_username, 0) + 1
    auth_request_generations[normalized_username] = generation
    auth_requests[normalized_username] = allowed

    lifetime = (
        float(ttl)
        if ttl is not None
        else float(Config.FREE2FA_TIMEOUT) + 2.0
    )
    start_background_task(
        clear_auth_request(
            normalized_username,
            delay=lifetime,
            generation=generation,
        ),
        name=f"expire-auth-decision:{normalized_username}",
    )
    return True


def consume_auth_decision(normalized_username: str) -> Optional[bool]:
    if normalized_username not in auth_requests:
        return None
    allowed = auth_requests.pop(normalized_username)
    consumed_auth_requests.add(normalized_username)
    return allowed


def begin_new_auth_challenge(normalized_username: str) -> None:
    """Invalidate a completed challenge before dispatching the next one."""
    if normalized_username not in consumed_auth_requests:
        return

    # Detach the old buttons before accepting decisions for the new attempt.
    # The dictionaries are defined later in the module but always exist by the
    # time an HTTP request can call this function.
    old_telegram = last_message_info.pop(normalized_username, None)
    if old_telegram and old_telegram[2]:
        old_telegram[2].cancel()

    old_max = pending_by_username_max.pop(normalized_username, None)
    if old_max and old_max.timeout_task:
        old_max.timeout_task.cancel()
    for user_id, username in list(pending_by_user_max.items()):
        if username == normalized_username:
            pending_by_user_max.pop(user_id, None)

    old_dispatch = auth_dispatch_tasks.pop(normalized_username, None)
    if old_dispatch:
        old_dispatch.cancel()

    consumed_auth_requests.discard(normalized_username)
    auth_request_generations[normalized_username] = (
        auth_request_generations.get(normalized_username, 0) + 1
    )


async def handle_auth_with_wait(normalized_username: str):
    deadline = time.monotonic() + float(Config.FREE2FA_TIMEOUT)

    while normalized_username not in auth_requests:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return response_408()
        await asyncio.sleep(min(0.25, remaining))

    allowed = consume_auth_decision(normalized_username)

    if allowed is True:
        return response_200()
    if allowed is False:
        return response_403()
    return response_408()


async def handle_auto_reg_or_bypass(normalized_username: str, telegram_id: Optional[int], max_id: Optional[int], is_bypass: Optional[bool]):
    unknown_user = (
        telegram_id is None
        and max_id is None
        and is_bypass is None
    )

    # Important: -1 (and any negative) is a hard block, even if BYPASS enabled
    if _is_hard_block(telegram_id, max_id):
        return response_403()

    zero_id_transition = (
        Config.BYPASS_ENABLED
        and telegram_id == 0
        and max_id == 0
    )
    transition_condition = is_auto_reg_transition(telegram_id, max_id)
    bypass_condition = (
        bool(is_bypass)
        or zero_id_transition
        or transition_condition
    )

    if bypass_condition:
        if Config.AUTO_REG_ENABLED and unknown_user:
            logger.debug("Auto registration user: %s", normalized_username)
            await create_new_user(normalized_username, 0, 0)

        logger.info("Authentication request bypassed for user %s", normalized_username)
        return response_200()

    logger.warning("User not found")
    return response_404()


@app.post("/authenticate")
async def authenticate_user(request: AuthenticateRequest):
    key_status = ClientKeyVerifier.verify_key(request.client_key)

    if key_status == "invalid":
        return response_403()

    normalized_username = request.user_name.lower()
    telegram_id, max_id, is_bypass = await find_user_by_domain(normalized_username)

    if _is_hard_block(telegram_id, max_id):
        return response_403()

    # We wait only if this user can receive a request in an enabled messenger.
    if not is_bypass and has_enabled_messenger(telegram_id, max_id):
        return await handle_auth_with_wait(normalized_username)

    return await handle_auto_reg_or_bypass(normalized_username, telegram_id, max_id, is_bypass)


# =========================
# Authorize flow
# =========================
def start_background_task(coro: Any, *, name: str) -> asyncio.Task:
    """Start isolated work without losing failures from the task."""
    task = asyncio.create_task(coro, name=name)
    background_tasks.add(task)

    def task_done(completed: asyncio.Task) -> None:
        background_tasks.discard(completed)
        if completed.cancelled():
            return
        error = completed.exception()
        if error is not None:
            logger.error(
                "Background task %s failed: %r",
                completed.get_name(),
                error,
            )

    task.add_done_callback(task_done)
    return task


def messenger_delivery_timeout() -> float:
    """Network timeout that leaves room to publish total delivery failure."""
    configured = max(0.1, float(Config.HTTP_TIMEOUT))
    authentication_budget = max(
        0.1,
        float(Config.FREE2FA_TIMEOUT) - 2.0,
    )
    return min(configured, authentication_budget)


def messenger_task_timeout() -> float:
    """Allow cleanup after the network timeout, still inside the auth window."""
    configured = max(0.1, float(Config.HTTP_TIMEOUT) + 1.0)
    authentication_budget = max(
        0.1,
        float(Config.FREE2FA_TIMEOUT) - 1.0,
    )
    return min(configured, authentication_budget)


def schedule_auth_dispatch(
    normalized_username: str,
    telegram_id: Optional[int],
    max_id: Optional[int],
) -> asyncio.Task:
    existing = auth_dispatch_tasks.get(normalized_username)
    if existing and not existing.done():
        return existing

    task = start_background_task(
        dispatch_auth_requests(
            normalized_username,
            telegram_id,
            max_id,
        ),
        name=f"dispatch-auth:{normalized_username}",
    )
    auth_dispatch_tasks[normalized_username] = task

    def dispatch_done(completed: asyncio.Task) -> None:
        if auth_dispatch_tasks.get(normalized_username) is completed:
            auth_dispatch_tasks.pop(normalized_username, None)

    task.add_done_callback(dispatch_done)
    return task


async def dispatch_auth_requests(
    normalized_username: str,
    telegram_id: Optional[int],
    max_id: Optional[int],
) -> bool:
    """Send a 2FA request to every configured messenger independently.

    A blocked/unavailable bot in one messenger must not prevent delivery to
    another messenger. Fail-open is applied only when every attempted
    delivery failed.
    """
    deliveries: list[tuple[str, Any]] = []

    if telegram_enabled() and telegram_id:
        deliveries.append(
            ("Telegram", send_auth_request_tg(int(telegram_id), normalized_username))
        )
    if max_enabled() and max_id:
        deliveries.append(
            ("MAX", send_auth_request_max(int(max_id), normalized_username))
        )

    if not deliveries:
        logger.warning("No enabled messenger for user %s", normalized_username)
        return False

    results = await asyncio.gather(
        *(
            asyncio.wait_for(
                delivery,
                timeout=messenger_task_timeout(),
            )
            for _, delivery in deliveries
        ),
        return_exceptions=True,
    )

    delivered = False
    for (messenger, _), result in zip(deliveries, results):
        if isinstance(result, BaseException):
            logger.warning(
                "%s delivery failed for %s: %r",
                messenger,
                normalized_username,
                result,
            )
        elif result:
            delivered = True

    if not delivered:
        logger.warning(
            "2FA request could not be delivered to any messenger for %s",
            normalized_username,
        )
        if Config.ALLOW_API_FAILURE_PASS:
            if record_auth_decision(normalized_username, True):
                logger.warning(
                    "ALLOW_API_FAILURE_PASS: permit %s because all deliveries failed",
                    normalized_username,
                )

    return delivered


@app.post("/authorize")
async def authorize_user(request: AuthorizeRequest):
    """Authorization, database search and request sending."""
    key_status = ClientKeyVerifier.verify_key(request.client_key)

    if key_status == "invalid":
        return response_403()
    if request.user_name == "":
        return response_404()

    normalized_username = request.user_name.lower()
    telegram_id, max_id, is_bypass = await find_user_by_domain(normalized_username)

    if _is_hard_block(telegram_id, max_id):
        return response_403()

    unknown_user = (
        telegram_id is None
        and max_id is None
        and is_bypass is None
    )
    allow_zero_ids = (
        Config.BYPASS_ENABLED
        and telegram_id == 0
        and max_id == 0
        and is_bypass is not None
    )
    if is_bypass or allow_zero_ids:
        return response_200()

    if is_auto_reg_transition(telegram_id, max_id):
        if unknown_user:
            logger.debug("Auto registration user: %s", normalized_username)
            await create_new_user(normalized_username, 0, 0)
        logger.info(
            "Authorization bypassed by AUTO_REG transition for user %s",
            normalized_username,
        )
        return response_200()

    if has_enabled_messenger(telegram_id, max_id):
        begin_new_auth_challenge(normalized_username)
        # A previous callback may belong to the same FreeRADIUS attempt (for
        # example after an /authorize retry). Preserve it for /authenticate.
        # Otherwise dispatch both channels in detached tasks: a MAX timeout
        # must never delay Telegram or the RADIUS request itself.
        if normalized_username not in auth_requests:
            schedule_auth_dispatch(
                normalized_username,
                telegram_id,
                max_id,
            )
        return response_200()

    logger.warning("User not found")
    return response_404()


@app.get("/health")
async def health_check():
    return response_200()


# =========================================================
# Telegram bot
# =========================================================
router = Router()

# Telegram bot objects are created only if token is provided.
_tg_bot: Optional[TgBot] = None
_tg_dp: Optional[TgDispatcher] = None

# Other dictionaries (telegram-only)
last_message_info: dict[str, tuple[float, int, Optional[asyncio.Task]]] = {}


@router.message(Command(commands=["start"]))
async def tg_cmd_start(message: tg_types.Message):
    user_telegram_id = message.from_user.id
    logger.info("%s request /start", user_telegram_id)
    start_message = (loc.MESSAGES["start"].format(user_telegram_id) + " " + loc.MESSAGES["register_with_admin"])
    await tg_answer_limited_message(message, start_message)


async def tg_send_limited_message(chat_id: int, text: str, reply_markup=None):
    if _tg_bot is None:
        return None
    await telegram_message_limiter.wait_for_message_slot()
    return await _tg_bot.send_message(chat_id, text, reply_markup=reply_markup)


async def tg_answer_limited_message(message: tg_types.Message, text: str):
    await telegram_message_limiter.wait_for_message_slot()
    return await message.answer(text)


async def tg_send_limited_edit_message(chat_id: int, message_id: int, reply_markup=None):
    if _tg_bot is None:
        return None
    await telegram_message_limiter.wait_for_message_slot()
    return await _tg_bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=reply_markup)


async def tg_delete_limited_message(chat_id: int, message_id: int):
    if _tg_bot is None:
        return None
    await telegram_message_limiter.wait_for_message_slot()
    return await _tg_bot.delete_message(chat_id, message_id)


async def tg_delete_message(chat_id: int, message_id: int):
    try:
        await tg_delete_limited_message(chat_id, message_id)
    except aiogram_exceptions.TelegramBadRequest as req_err:
        logger.exception("TelegramBadRequest: %s", req_err)
    except aiogram_exceptions.AiogramError as other_err:
        logger.exception("Error in tg_delete_message: %s", other_err)


async def tg_send_message_after_delay(chat_id: int, delay: float, message_text: str, normalized_username: str, message_id: int):
    await asyncio.sleep(delay)
    try:
        if (
            normalized_username in auth_requests
            or normalized_username in consumed_auth_requests
        ):
            await tg_delete_message(chat_id, message_id)
            current = last_message_info.get(normalized_username)
            if current and current[1] == message_id:
                last_message_info.pop(normalized_username, None)
            return

        await tg_send_limited_message(chat_id, message_text)
        await tg_delete_message(chat_id, message_id)
        current = last_message_info.get(normalized_username)
        if current and current[1] == message_id:
            last_message_info.pop(normalized_username, None)
        # Timeout must not override a user decision already made in another channel.
        record_auth_decision(normalized_username, False)
    except aiogram_exceptions.AiogramError as error:
        logger.exception("Error when sending message after delay: %s", error)


async def send_auth_request_tg(
    telegram_id: int,
    domain_and_username: str,
) -> bool:
    if _tg_bot is None:
        return False

    normalized_username = domain_and_username.lower()
    current_time = time.time()

    if normalized_username in last_message_info:
        last_time, _, message_task = last_message_info[normalized_username]
        result = int(current_time - last_time)
        if result < Config.FREE2FA_TIMEOUT:
            logger.info("%s %d Block new msg", normalized_username, result)
            # There is already an active request for this user.
            return True

    logger.info("Sending an authorization request for %s telegram id %s", normalized_username, telegram_id)

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=loc.MESSAGES["action_accept"], callback_data=f"permit:{normalized_username}"),
                InlineKeyboardButton(text=loc.MESSAGES["action_reject"], callback_data=f"reject:{normalized_username}"),
            ]
        ]
    )

    try:
        sent_message = await tg_send_limited_message(telegram_id, loc.MESSAGES["auth_request"], markup)
        if sent_message is None:
            return False

        message_task = asyncio.create_task(
            tg_send_message_after_delay(
                telegram_id,
                Config.FREE2FA_TIMEOUT + 1,
                loc.MESSAGES["was_auth_request"].format(domain_and_username),
                normalized_username,
                sent_message.message_id,
            )
        )
        last_message_info[normalized_username] = (current_time, sent_message.message_id, message_task)
        return True

    except (asyncio.TimeoutError, aiogram_exceptions.AiogramError) as tg_err:
        # TelegramForbiddenError (the user blocked the bot) is an AiogramError.
        # Report the failed channel and let MAX continue independently.
        logger.warning(
            "Telegram delivery failed for %s id=%s (%s): %s",
            normalized_username,
            telegram_id,
            type(tg_err).__name__,
            tg_err,
        )
        return False


@router.callback_query(lambda c: c.data.startswith("permit:") or c.data.startswith("reject:"))
async def tg_process_auth_response(callback_query: tg_types.CallbackQuery):
    try:
        action, domain_and_username = callback_query.data.split(":", 1)
        normalized_username = domain_and_username.lower()
        message = callback_query.message
        pending = last_message_info.get(normalized_username)

        # Only the current private-chat message may resolve the current
        # challenge. This rejects forwarded/stale callback buttons.
        if (
            message is None
            or callback_query.from_user.id != message.chat.id
            or pending is None
            or pending[1] != message.message_id
        ):
            await callback_query.answer(loc.MESSAGES["was_auth_request"])
            return

        # First decision wins.
        record_auth_decision(
            normalized_username,
            action == "permit",
        )

        chat_id = callback_query.from_user.id
        message_id = message.message_id

        await tg_send_limited_edit_message(chat_id, message_id, None)

        if normalized_username in last_message_info:
            last_time, last_mid, message_task = last_message_info[normalized_username]
            if message_task:
                message_task.cancel()
            if action == "permit":
                await tg_delete_message(chat_id, message_id)
            # Allow immediate re-send if needed
            last_message_info[normalized_username] = (time.time() - Config.FREE2FA_TIMEOUT, last_mid, None)
        await callback_query.answer()

    except aiogram_exceptions.AiogramError as error:
        logger.exception("Error in tg_process_auth_response: %s", error)


async def start_telegram_polling():
    if not telegram_enabled():
        logger.info("Telegram bot disabled (FREE2FA_TELEGRAM_BOT_TOKEN=none)")
        return

    global _tg_bot, _tg_dp  # pylint: disable=global-statement
    session_options: dict[str, Any] = {"timeout": Config.HTTP_TIMEOUT}
    if Config.TELEGRAM_BOT_PROXY:
        session_options["proxy"] = Config.TELEGRAM_BOT_PROXY
        logger.info("Telegram proxy enabled")
    _tg_bot = TgBot(
        token=Config.TOKEN,
        session=AiohttpSession(**session_options),
    )
    _tg_dp = TgDispatcher()
    _tg_dp.include_router(router)

    while True:
        try:
            logger.info("Telegram bot start polling...")
            await _tg_dp.start_polling(_tg_bot)
            logger.info("Telegram bot started.")
            break
        except aiogram_exceptions.TelegramNetworkError as network_err:
            logger.warning("Telegram network error: %s", network_err)
        except aiogram_exceptions.AiogramError as other_err:
            logger.error("Telegram unhandled exception: %s", other_err)
        except asyncio.CancelledError:
            raise
        except Exception as unexpected_err:
            # Keep the supervisor alive across library/protocol failures too.
            # The next iteration reconnects as soon as the API is available.
            logger.exception(
                "Telegram polling failed unexpectedly: %s",
                unexpected_err,
            )
        logger.warning("Telegram retry in 5 seconds...")
        await asyncio.sleep(5)


# =========================================================
# MAX bot
# =========================================================
max_dp = MaxDispatcher()
max_bot: Optional[MaxBot] = None


@dataclass
class PendingMax:
    ts: float
    mid: Optional[str]
    timeout_task: Optional[asyncio.Task]


pending_by_user_max: dict[int, str] = {}
pending_by_username_max: dict[str, PendingMax] = {}


def _max_http_sync(method: str, path: str, *, params: Optional[dict[str, Any]] = None, body: Optional[dict[str, Any]] = None) -> tuple[int, str]:
    base = str(Config.MAX_API_BASE).rstrip("/")
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)

    data = None
    headers = {
        "Authorization": str(Config.MAX_BOT_TOKEN),
    }

    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=messenger_delivery_timeout()) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return int(resp.getcode()), raw


async def max_http(method: str, path: str, *, params: Optional[dict[str, Any]] = None, body: Optional[dict[str, Any]] = None) -> tuple[int, str]:
    return await asyncio.to_thread(_max_http_sync, method, path, params=params, body=body)


async def max_send_message_to_user(user_id: int, text: str, *, attachments: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    body: dict[str, Any] = {"text": text}
    if attachments is not None:
        body["attachments"] = attachments

    code, raw = await max_http("POST", "/messages", params={"user_id": int(user_id)}, body=body)
    if code >= 400:
        raise RuntimeError(f"MAX HTTP POST /messages failed: {code} {raw}")
    return json.loads(raw) if raw else {}


async def max_delete_message(message_id: str) -> None:
    code, raw = await max_http("DELETE", "/messages", params={"message_id": message_id})
    if code >= 400:
        raise RuntimeError(f"MAX HTTP DELETE /messages failed: {code} {raw}")


async def max_answer_callback(callback_id: str, *, notification: Optional[str] = None, message: Optional[dict[str, Any]] = None) -> None:
    body: dict[str, Any] = {}
    if notification is not None:
        body["notification"] = notification
    if message is not None:
        body["message"] = message

    code, raw = await max_http("POST", "/answers", params={"callback_id": callback_id}, body=body if body else {})
    if code >= 400:
        raise RuntimeError(f"MAX HTTP POST /answers failed: {code} {raw}")


def _dump_event(event: Any) -> dict[str, Any]:
    if hasattr(event, "model_dump"):
        try:
            return event.model_dump()
        except Exception:
            pass
    if isinstance(event, dict):
        return event
    return {"raw": str(event)}


def _extract_mid(obj: Any) -> Optional[str]:
    try:
        if hasattr(obj, "body") and hasattr(obj.body, "mid") and obj.body.mid:
            return str(obj.body.mid)
    except Exception:
        pass

    if isinstance(obj, dict):
        mid = obj.get("mid")
        if mid:
            return str(mid)
        body = obj.get("body") or {}
        if isinstance(body, dict) and body.get("mid"):
            return str(body["mid"])
        msg = obj.get("message") or {}
        if isinstance(msg, dict):
            body2 = msg.get("body") or {}
            if isinstance(body2, dict) and body2.get("mid"):
                return str(body2["mid"])
    return None


def build_max_inline_keyboard() -> list[dict[str, Any]]:
    # payload is short: permit/reject; username is resolved via pending_by_user_max
    return [
        {
            "type": "inline_keyboard",
            "payload": {
                "buttons": [
                    [
                        {"type": "callback", "text": loc.MESSAGES["action_accept"], "payload": "permit"},
                        {"type": "callback", "text": loc.MESSAGES["action_reject"], "payload": "reject"},
                    ]
                ]
            },
        }
    ]


@max_dp.message_created(MaxF.message.body.text == "/start")
async def max_cmd_start(event: MessageCreated):
    dumped = _dump_event(event)
    msg = getattr(event, "message", None)

    sender_user_id = None
    if msg is not None and getattr(msg, "sender", None) is not None:
        sender_user_id = getattr(msg.sender, "user_id", None)

    if sender_user_id is None:
        sender_user_id = (
            (dumped.get("message") or {}).get("sender", {}).get("user_id")
            or dumped.get("sender", {}).get("user_id")
        )

    if sender_user_id is None:
        logger.warning("No sender_user_id in MAX /start event: %s", dumped)
        return

    text = loc.MESSAGES["start"].format(sender_user_id) + " " + loc.MESSAGES["register_with_admin"]
    await max_send_text_to_user(int(sender_user_id), text)


async def max_send_text_to_user(user_id: int, text: str, *, attachments: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    await max_message_limiter.wait_for_message_slot()
    return await max_send_message_to_user(user_id=user_id, text=text, attachments=attachments)


async def on_max_timeout(*, user_id: int, username: str, mid: Optional[str]):
    await asyncio.sleep(float(Config.FREE2FA_TIMEOUT))

    if username in auth_requests or username in consumed_auth_requests:
        if mid:
            try:
                await max_delete_message(mid)
            except Exception as e:
                logger.warning(
                    "Failed to delete resolved MAX message mid=%s: %s",
                    mid,
                    e,
                )
        pending_by_user_max.pop(user_id, None)
        pending_by_username_max.pop(username, None)
        return

    record_auth_decision(username, False)

    try:
        await max_send_text_to_user(user_id, loc.MESSAGES["was_auth_request"])
    except Exception as e:
        logger.warning("Failed to send MAX timeout message: %s", e)

    if mid:
        try:
            await max_delete_message(mid)
        except Exception as e:
            logger.warning("Failed to delete MAX timeout message mid=%s: %s", mid, e)

    pending_by_user_max.pop(user_id, None)
    pending_by_username_max.pop(username, None)


async def send_auth_request_max(user_id: int, username: str) -> bool:
    now = time.time()

    prev = pending_by_username_max.get(username)
    if prev and int(now - prev.ts) < int(Config.FREE2FA_TIMEOUT):
        logger.info("%s Block new MAX msg (cooldown)", username)
        # There is already an active request for this user.
        return True

    pending_by_user_max[user_id] = username

    text = loc.MESSAGES["auth_request"]
    attachments = build_max_inline_keyboard()

    logger.info("Sending auth request for %s to MAX user_id=%s", username, user_id)

    try:
        sent = await max_send_text_to_user(user_id, text, attachments=attachments)
        mid = _extract_mid(sent)
        task = asyncio.create_task(on_max_timeout(user_id=user_id, username=username, mid=mid))
        pending_by_username_max[username] = PendingMax(ts=now, mid=mid, timeout_task=task)
        return True

    except asyncio.CancelledError:
        if pending_by_user_max.get(user_id) == username:
            pending_by_user_max.pop(user_id, None)
        raise
    except Exception as e:
        logger.warning("Error sending MAX message: %s", e)
        if pending_by_user_max.get(user_id) == username:
            pending_by_user_max.pop(user_id, None)
        return False


# Callback handler (if supported by this maxapi build)
if hasattr(max_dp, "message_callback"):

    @max_dp.message_callback()
    async def max_on_callback(event: Any):
        dumped = _dump_event(event)

        callback_id = (
            dumped.get("callback", {}).get("callback_id")
            or dumped.get("callback_id")
            or dumped.get("data", {}).get("callback_id")
        )

        payload = (
            dumped.get("callback", {}).get("payload")
            or dumped.get("payload")
            or dumped.get("data", {}).get("payload")
        )

        user_id = (
            dumped.get("callback", {}).get("user", {}).get("user_id")
            or dumped.get("user", {}).get("user_id")
            or (dumped.get("message") or {}).get("sender", {}).get("user_id")
        )

        mid = (
            (dumped.get("callback", {}).get("message") or {}).get("body", {}).get("mid")
            or (dumped.get("message") or {}).get("body", {}).get("mid")
        )

        if not callback_id or not payload or not user_id:
            logger.warning("Bad MAX callback event: %s", dumped)
            return

        user_id_int = int(user_id)
        action = str(payload)

        username = pending_by_user_max.get(user_id_int)

        if username is None:
            # answer anyway
            try:
                await max_answer_callback(str(callback_id), notification=loc.M_MSG_TIMEOUT)
            except Exception:
                pass
            return

        allowed = (action == "permit")
        pending = pending_by_username_max.get(username)

        # Ignore a callback from an old MAX message. The user id is already
        # bound through pending_by_user_max; the message id completes binding
        # to the current challenge when MAX provides it.
        if pending and pending.mid and mid and str(mid) != pending.mid:
            try:
                await max_answer_callback(
                    str(callback_id), notification=loc.M_MSG_TIMEOUT
                )
            except Exception:
                pass
            return

        # First decision wins.
        record_auth_decision(username, allowed)

        if pending and pending.timeout_task:
            pending.timeout_task.cancel()

        try:
            await max_answer_callback(
                str(callback_id),
                notification=(loc.M_MSG_ALLOW if allowed else loc.M_MSG_DENY),
            )
        except Exception as e:
            logger.warning("Failed to answer MAX callback: %s", e)

        mid_to_delete = pending.mid if pending else None
        mid_to_delete = mid_to_delete or (str(mid) if mid else None)
        if mid_to_delete:
            try:
                await max_delete_message(mid_to_delete)
            except Exception as e:
                logger.warning("Failed to delete MAX message mid=%s: %s", mid_to_delete, e)

        pending_by_user_max.pop(user_id_int, None)
        pending_by_username_max.pop(username, None)

else:
    logger.warning("MAX dispatcher has no message_callback()")


async def start_max_polling():
    if not max_enabled():
        logger.info("MAX bot disabled (FREE2FA_MAX_BOT_TOKEN is empty)")
        return

    global max_bot  # pylint: disable=global-statement
    max_bot = MaxBot(Config.MAX_BOT_TOKEN)
    # maxapi has its own legacy default (platform-api.max.ru), so configuring
    # only our direct HTTP calls is not enough: polling must be switched too.
    max_bot.set_api_url(Config.MAX_API_BASE)

    while True:
        try:
            logger.info("MAX bot start polling via %s...", Config.MAX_API_BASE)
            await max_dp.start_polling(max_bot)
            break
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("MAX polling error: %s", e)
            await asyncio.sleep(5)


# =========================
# Runner
# =========================
def validate_runtime_config() -> None:
    """Reject missing secrets and unacknowledged fail-open behavior."""
    if len(Config.API_KEY) < 32:
        raise RuntimeError(
            "FREE2FA_API_KEY must be configured with at least 32 characters"
        )
    unsafe_options = (
        Config.AUTO_REG_ENABLED,
        Config.BYPASS_ENABLED,
        Config.ALLOW_API_FAILURE_PASS,
    )
    if any(unsafe_options) and not Config.UNSAFE_MODE_ACK:
        raise RuntimeError(
            "Unsafe authentication mode requested. Set "
            "FREE2FA_UNSAFE_MODE_ACK=true only after reviewing AUTO_REG, "
            "BYPASS and ALLOW_API_FAILURE_PASS."
        )
    max_api = urllib.parse.urlsplit(Config.MAX_API_BASE)
    if max_api.scheme != "https" or not max_api.hostname:
        raise RuntimeError("FREE2FA_MAX_API must be an absolute HTTPS URL")


async def main():
    validate_runtime_config()
    await ensure_users_schema()

    start_background_task(
        telegram_message_limiter.reset_message_count(),
        name="reset-telegram-message-limiter",
    )
    start_background_task(
        max_message_limiter.reset_message_count(),
        name="reset-max-message-limiter",
    )

    loop = asyncio.get_event_loop()
    loop.create_task(start_telegram_polling())
    loop.create_task(start_max_polling())

    config = uvicorn.Config(
        app=app,
        host="0.0.0.0",
        port=5000,
        loop=loop,
        log_config=logging_config,
        ssl_keyfile="/app/certs/free2fa4rdg_api.key",
        ssl_certfile="/app/certs/free2fa4rdg_api.crt",
    )
    server = uvicorn.Server(config)
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
