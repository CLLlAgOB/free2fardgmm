#!/bin/bash

# start.sh
# Copyright (C) 2025 Voloskov Aleksandr Nikolaevich

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

#Applying customizations to the config.
set -Eeuo pipefail
CONFIG_FILE_RADIUS="/etc/freeradius/radiusd.conf"
CONFIG_FILE_CLIENT="/etc/freeradius/clients.conf"
CONFIG_FILE_REST="/etc/freeradius/mods-enabled/rest"

# Default values
CLIENT_SECRET=${RADIUS_CLIENT_SECRET:?RADIUS_CLIENT_SECRET must be configured}
FREE2FA_API_KEY=${FREE2FA_API_KEY:?FREE2FA_API_KEY must be configured}
REQUIRE_MESSAGE_AUTHENTICATOR=${REQUIRE_MESSAGE_AUTHENTICATOR:-"true"}
RADIUS_CLIENT_TIMEOUT=${RADIUS_CLIENT_TIMEOUT:-20}
RADIUS_START_SERVERS=${RADIUS_START_SERVERS:-5}
RADIUS_MAX_SERVERS=${RADIUS_MAX_SERVERS:-32}
RADIUS_MAX_SPARE_SERVERS=${RADIUS_MAX_SPARE_SERVERS:-10}
RADIUS_MIN_SPARE_SERVERS=${RADIUS_MIN_SPARE_SERVERS:-3}

if (( ${#CLIENT_SECRET} < 16 )); then
    if [[ "${ALLOW_LEGACY_RADIUS_SECRET:-false}" != "true" ]]; then
        echo "RADIUS_CLIENT_SECRET must contain at least 16 characters" >&2
        echo "Set ALLOW_LEGACY_RADIUS_SECRET=true only for a temporary upgrade window." >&2
        exit 1
    fi
    echo "WARNING: using a legacy RADIUS secret shorter than 16 characters." >&2
fi
if (( ${#FREE2FA_API_KEY} < 32 )); then
    echo "FREE2FA_API_KEY must contain at least 32 characters" >&2
    exit 1
fi

escape_sed_replacement() {
    printf '%s' "$1" | sed 's/[\/&]/\\&/g'
}

client_secret_escaped=$(escape_sed_replacement "$CLIENT_SECRET")
api_key_escaped=$(escape_sed_replacement "$FREE2FA_API_KEY")

# Updating configuration files
sed -i "s/secret = .*/secret = $client_secret_escaped/" "$CONFIG_FILE_CLIENT"
sed -i "s/require_message_authenticator = .*/require_message_authenticator = $REQUIRE_MESSAGE_AUTHENTICATOR/" "$CONFIG_FILE_CLIENT"
sed -i "s/limit_proxy_state = .*/limit_proxy_state = $REQUIRE_MESSAGE_AUTHENTICATOR/" "$CONFIG_FILE_CLIENT"
sed -i "/^rest {/,/^}/ s/connect_timeout = .*/connect_timeout = $((RADIUS_CLIENT_TIMEOUT + 3))/" "$CONFIG_FILE_REST"
sed -i "/^rest {/,/^}/ { /    authenticate {/,/    }/ s/timeout = .*/timeout = $((RADIUS_CLIENT_TIMEOUT + 3))/ }" "$CONFIG_FILE_REST"
sed -i "s/\"client_key\": \".*\"/\"client_key\": \"$api_key_escaped\"/" "$CONFIG_FILE_REST"
sed -i "s/start_servers = .*/start_servers = $RADIUS_START_SERVERS/" "$CONFIG_FILE_RADIUS"
sed -i "s/max_servers = .*/max_servers = $RADIUS_MAX_SERVERS/" "$CONFIG_FILE_RADIUS"
sed -i "s/max_spare_servers = .*/max_spare_servers = $RADIUS_MAX_SPARE_SERVERS/" "$CONFIG_FILE_RADIUS"
sed -i "s/min_spare_servers = .*/min_spare_servers = $RADIUS_MIN_SPARE_SERVERS/" "$CONFIG_FILE_RADIUS"
sed -i "s/destination = .*/destination = stdout/" "$CONFIG_FILE_RADIUS"

echo "Configuration updated."

# Setting access rights to configuration files
FILES=(
  /etc/freeradius/clients.conf
  /etc/freeradius/sites-enabled/default
  /etc/freeradius/mods-enabled/rest
  /etc/freeradius/mods-available/cache_2fa
  /etc/freeradius/mods-available/linelog-cache2fa
)

chown root:freerad "${FILES[@]}"
chmod 0440       "${FILES[@]}"

# Updating certificates
update-ca-certificates

if [[ "${FREE2FA_CACHE_ENABLED,,}" = "true" ]]; then
    echo "[start] Enabling 2FA cache with TTL=${FREE2FA_CACHE_TTL:-32400}"
    # Turn on the module cache_2fa
    ln -sf /etc/freeradius/mods-available/cache_2fa /etc/freeradius/mods-enabled/cache_2fa

    #Turn on logs
    ln -sf /etc/freeradius/mods-available/linelog-cache2fa /etc/freeradius/mods-enabled/linelog-cache2fa

    # We correct the TTL in the module.
    sed -i "s/^\(\s*ttl\s*=\s*\).*$/\1${FREE2FA_CACHE_TTL:-32400}/" /etc/freeradius/mods-available/cache_2fa

    # Enable authorize/post-auth blocks for cache_2fa
    sed -i 's/#CACHE2FA_ENABLED//g' /etc/freeradius/sites-enabled/default
else
    echo "[start] Disabling 2FA cache"
    rm -f /etc/freeradius/mods-enabled/cache_2fa
    rm -f /etc/freeradius/mods-enabled/linelog-cache2fa

    # Comment out the authorize/post-auth blocks for cache_2fa
    sed -i 's/^\(.*cache_2fa.*\)$/#CACHE2FA_DISABLED \1/' /etc/freeradius/sites-enabled/default
fi

if [[ "${FREE2FA_CONFIG_CHECK_ONLY:-false}" = "true" ]]; then
    exec /usr/sbin/freeradius -XC
fi

echo "Waiting for free2fa api availability"
until curl -s --cacert /usr/local/share/ca-certificates/ca.crt -o /dev/null -w '%{http_code}' https://free2fa4rdg_api:5000/health | grep -q "200"; do
    sleep 5
done

# Starting the FreeRADIUS
if [[ "${FREE2FA_DEBUG_ENABLED,,}" = "true" ]]; then
    su -s /bin/bash freerad -c "/usr/sbin/freeradius -X"
else
    su -s /bin/bash freerad -c "/usr/sbin/freeradius -f"
fi
