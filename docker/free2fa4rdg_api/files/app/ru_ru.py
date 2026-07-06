# ru_ru.py
# Copyright (C) 2026 Voloskov Aleksandr Nikolaevich

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Модуль, содержащий сообщения на русском языке для приложения."""

# MAX callback notifications (used by MAX bot handlers)
M_MSG_ALLOW = "✅ Разрешено"
M_MSG_DENY = "❌ Отклонено"
M_MSG_TIMEOUT = "⏱️ Время ожидания истекло"

MESSAGES = {
    "start": "Привет! Ваш ID для регистрации: {}.",
    "register_with_admin": (
        "📱 Для регистрации свяжитесь с админом и предоставьте этот ID."
    ),
    "auth_request": (
        "🔐 Запрос на авторизацию. Если вы не пытались войти в систему, "
        "отклоните запрос и свяжитесь с администратором."
    ),
    "was_auth_request": (
        "⏱️ Запрос на авторизацию истёк по таймауту. "
        "Если вы не пытались войти в систему, свяжитесь с администратором."
    ),
    "action_accept": "🟢 Подтвердить",
    "action_reject": "🔴 Отклонить",
}
