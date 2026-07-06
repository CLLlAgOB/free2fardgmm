# en_en.py
# Copyright (C) 2026 Voloskov Aleksandr Nikolaevich

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""English messages for the application."""

# MAX callback notifications (used by MAX bot handlers)
M_MSG_ALLOW = "✅ Allowed"
M_MSG_DENY = "❌ Denied"
M_MSG_TIMEOUT = "⏱️ Timeout"

MESSAGES = {
    "start": "Hello! Your ID for registration: {}.",
    "register_with_admin": "📱 To register, contact the admin and provide this ID.",
    "auth_request": (
        "🔐 Authorization request. If you did not attempt to log in, "
        "reject the request and contact the administrator."
    ),
    "was_auth_request": (
        "⏱️ Authorization request timed out. "
        "If you did not attempt to log in, contact the administrator."
    ),
    "action_accept": "🟢 Approve",
    "action_reject": "🔴 Reject",
}
