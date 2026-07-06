#!/usr/bin/env bash

# TUI installer/upgrader for the combined Telegram + MAX build.
# Copyright (C) 2024-2026 Voloskov Aleksandr Nikolaevich

set -Eeuo pipefail
umask 077

COMPOSE_URL="${COMPOSE_URL:-https://raw.githubusercontent.com/CLLlAgOB/free2fardgmm/main/docker-compose/docker-compose.yml}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_SOURCE_FILE="${COMPOSE_SOURCE_FILE:-}"
BUNDLED_COMPOSE="${SCRIPT_DIR}/docker-compose/docker-compose.yml"
UI_TITLE="Free2FA4RDG — Telegram + MAX"
UI=""
ENV_REPAIR_MODE="all"
COMPOSE_ACTION="replace"
UPGRADE_REPORT=""
ENV_ISSUES=0
COMPOSE_ISSUES=0
MIGRATION_PROJECT_NAME=""
INSTALL_LOG="${INSTALL_LOG:-/tmp/free2fa4rdg-install-$(date +%Y%m%d-%H%M%S).log}"

if [[ "${INSTALL_SH_LIB_ONLY:-false}" != "true" && "$(id -u)" != "0" ]]; then
    echo "This installer must be run as root (sudo ./install.sh)." >&2
    exit 1
fi

ensure_tui() {
    if command -v whiptail >/dev/null 2>&1; then
        UI=whiptail
        return
    fi
    if command -v dialog >/dev/null 2>&1; then
        UI=dialog
        return
    fi

    echo "Installing the graphical terminal UI..."
    if command -v apt-get >/dev/null 2>&1; then
        DEBIAN_FRONTEND=noninteractive apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get install -y whiptail
    elif command -v dnf >/dev/null 2>&1; then
        dnf install -y newt
    elif command -v yum >/dev/null 2>&1; then
        yum install -y newt
    else
        echo "Install 'whiptail' or 'dialog' and run the installer again." >&2
        exit 1
    fi

    UI=whiptail
}

ui_capture() {
    local output
    local status
    if output=$("$UI" --title "$UI_TITLE" "$@" 3>&1 1>&2 2>&3); then
        printf '%s' "$output"
        return 0
    else
        status=$?
    fi
    clear >&2 || true
    echo "Installation cancelled (dialog status: $status)." >&2
    exit 1
}

ui_message() {
    "$UI" --title "$UI_TITLE" --msgbox "$1" 16 78 \
        3>&1 1>&2 2>&3
}

ui_textbox() {
    "$UI" --title "$UI_TITLE" --textbox "$1" 24 100 \
        3>&1 1>&2 2>&3
}

ui_progress() {
    # Do not draw anything between whiptail dialogs. Both --infobox and manual
    # ANSI output can leave some terminals in the alternate screen buffer,
    # making the next dialog invisible until Enter is pressed.
    log_step "$1"
}

log_step() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" \
        >>"$INSTALL_LOG"
}

run_with_timeout() {
    local seconds=$1
    shift
    if command -v timeout >/dev/null 2>&1; then
        timeout "$seconds" "$@"
    else
        "$@"
    fi
}

ui_input() {
    ui_capture --inputbox "$1" 14 78 "$2"
}

ui_password() {
    ui_capture --passwordbox "$1" 14 78
}

ui_optional_password() {
    local output
    local status
    if output=$("$UI" --title "$UI_TITLE" --passwordbox "$1" 14 78 \
        3>&1 1>&2 2>&3); then
        printf '%s' "$output"
        return 0
    else
        status=$?
    fi
    clear >&2 || true
    echo "Installation cancelled (dialog status: $status)." >&2
    exit 1
}

ui_boolean() {
    if ui_confirm "$1"; then
        printf 'true'
    else
        printf 'false'
    fi
}

ui_confirm() {
    local status
    if "$UI" --title "$UI_TITLE" --yesno "$1" 16 78 \
        3>&1 1>&2 2>&3; then
        return 0
    else
        status=$?
    fi
    case "$status" in
        1) return 1 ;;
        *)
            clear >&2 || true
            echo "Installation cancelled (dialog status: $status)." >&2
            exit 1
            ;;
    esac
}

generate_random_key() {
    od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]'
}

require_integer() {
    local name=$1
    local value=$2
    if ! [[ "$value" =~ ^[0-9]+$ ]]; then
        ui_message "$name must be a non-negative integer."
        exit 1
    fi
}

is_true() {
    case "${1,,}" in
        true|yes|y|1) return 0 ;;
        *) return 1 ;;
    esac
}

env_get() {
    local key=$1
    awk -F= -v key="$key" '
        $1 == key {
            value = substr($0, index($0, "=") + 1)
            sub(/\r$/, "", value)
            print value
            exit
        }
    ' .env
}

env_has() {
    grep -q "^$1=" .env
}

env_set() {
    local key=$1
    local value=$2
    local temporary
    temporary=$(mktemp)
    awk -v key="$key" -v value="$value" '
        BEGIN { found = 0 }
        index($0, key "=") == 1 {
            print key "=" value
            found = 1
            next
        }
        { print }
        END {
            if (!found) {
                print key "=" value
            }
        }
    ' .env >"$temporary"
    chmod 0600 "$temporary"
    mv "$temporary" .env
}

env_ensure() {
    local key=$1
    local value=$2
    if ! env_has "$key"; then
        printf '%s=%s\n' "$key" "$value" >>.env
    fi
}

report_line() {
    if [[ -n "$UPGRADE_REPORT" ]]; then
        printf '%s\n' "$1" >>"$UPGRADE_REPORT"
    fi
}

value_is_valid() {
    local type=$1
    local value=$2
    case "$type" in
        any) return 0 ;;
        nonempty) [[ -n "$value" ]] ;;
        boolean) [[ "${value,,}" =~ ^(true|false)$ ]] ;;
        integer) [[ "$value" =~ ^[0-9]+$ ]] ;;
        lang) [[ "${value,,}" =~ ^(ru|en)$ ]] ;;
        https) [[ "$value" == https://* && "$value" != "https://" ]] ;;
        secret32) (( ${#value} >= 32 )) ;;
        *) return 1 ;;
    esac
}

should_repair_issue() {
    local prompt=$1
    case "$ENV_REPAIR_MODE" in
        all) return 0 ;;
        review) ui_confirm "$prompt" ;;
        report) return 1 ;;
        *) return 1 ;;
    esac
}

ensure_env_setting() {
    local key=$1
    local fallback=$2
    local validator=$3
    local description=$4
    local value=""
    local issue=""
    local replacement=$fallback
    local replacement_description=$fallback

    if env_has "$key"; then
        value=$(env_get "$key" || true)
        if ! value_is_valid "$validator" "$value"; then
            issue="invalid"
        fi
    else
        issue="missing"
    fi

    if [[ -z "$issue" ]]; then
        return
    fi

    ENV_ISSUES=$((ENV_ISSUES + 1))
    report_line "ENV ${issue^^}: $key — $description"

    if [[ "$fallback" = "__GENERATE__" ]]; then
        replacement_description="a new random 64-character value"
    elif [[ -z "$fallback" ]]; then
        replacement_description="an empty value (feature disabled)"
    else
        replacement_description="$fallback"
    fi

    if should_repair_issue \
        "$key is $issue.\n\n$description\n\nSet it to $replacement_description?"; then
        if [[ "$fallback" = "__GENERATE__" ]]; then
            replacement=$(generate_random_key)
        fi
        env_set "$key" "$replacement"
        report_line "  FIXED: $key was added or replaced (value is not written to this report)"
    else
        report_line "  SKIPPED: $key was left unchanged"
    fi
}

reconcile_certificate_lifetimes() {
    local ca_days
    local service_days

    ca_days=$(env_get CA_EXPIRY_DAYS || true)
    service_days=$(env_get SERVICE_CERT_EXPIRY_DAYS || true)
    [[ "$ca_days" =~ ^[0-9]+$ && "$service_days" =~ ^[0-9]+$ ]] || return 0
    (( service_days > ca_days )) || return 0

    ENV_ISSUES=$((ENV_ISSUES + 1))
    report_line \
        "ENV INVALID RELATION: SERVICE_CERT_EXPIRY_DAYS=$service_days exceeds CA_EXPIRY_DAYS=$ca_days"
    if should_repair_issue \
        "SERVICE_CERT_EXPIRY_DAYS ($service_days) exceeds CA_EXPIRY_DAYS ($ca_days).\n\n\
Set SERVICE_CERT_EXPIRY_DAYS to $ca_days for compatibility with the existing CA?"; then
        env_set SERVICE_CERT_EXPIRY_DAYS "$ca_days"
        report_line \
            "  FIXED: SERVICE_CERT_EXPIRY_DAYS was limited to CA_EXPIRY_DAYS ($ca_days)"
    else
        report_line \
            "  SKIPPED: setup will refuse to start until SERVICE_CERT_EXPIRY_DAYS is between 1 and CA_EXPIRY_DAYS"
    fi
}

choose_env_repair_mode() {
    ui_capture --menu \
        "How should compatibility problems in .env be handled?\n\n\
No secret values are written to the report." \
        20 86 5 \
        all "Repair all safe items automatically (recommended)" \
        review "Ask before every missing or invalid setting" \
        report "Report only; do not repair .env"
}

install_docker() {
    local installer
    installer=$(mktemp)
    if ! curl --proto '=https' --tlsv1.2 --connect-timeout 10 \
        --max-time 120 -fsSL \
        https://get.docker.com -o "$installer"; then
        rm -f "$installer"
        return 1
    fi
    if ! sh "$installer"; then
        rm -f "$installer"
        return 1
    fi
    rm -f "$installer"
    systemctl enable --now docker
}

ensure_docker() {
    if ! command -v docker >/dev/null 2>&1; then
        if ui_confirm "Docker is not installed. Install Docker now?"; then
            clear
            install_docker
        else
            ui_message "Docker is required."
            exit 1
        fi
    fi
    ui_progress "Checking Docker Compose..."
    log_step "Checking Docker Compose"
    if ! run_with_timeout 15 docker compose version >/dev/null 2>&1; then
        ui_message "Docker Compose v2 plugin is required."
        exit 1
    fi
}

acknowledge_unsafe_modes() {
    local auto_reg=$1
    local bypass=$2
    local failure_pass=$3
    if is_true "$auto_reg" || is_true "$bypass" || is_true "$failure_pass"; then
        if ! ui_confirm \
            "One or more controlled-risk modes are enabled:\n\n\
AUTO_REG allows unknown users and users without an ID in an enabled messenger while migration is active.\n\
BYPASS always allows 0/0 users.\n\
ALLOW_API_FAILURE_PASS permits access when all push deliveries fail.\n\n\
Keep these settings and acknowledge the risk?"; then
            ui_message "Unsafe modes were not acknowledged. Configuration was not changed."
            exit 1
        fi
        printf 'true'
    else
        printf 'false'
    fi
}

require_messenger_token() {
    local messenger=$1
    local current_value=$2
    local value=$current_value

    if [[ -z "$value" || "${value,,}" = "none" ]]; then
        value=$(ui_password "$messenger bot token (required for the selected mode).")
    fi
    if [[ -z "$value" || "${value,,}" = "none" ]]; then
        ui_message "$messenger cannot be enabled without a bot token."
        exit 1
    fi
    printf '%s' "$value"
}

configure_new_messengers() {
    local mode
    mode=$(ui_capture --menu \
        "Choose which messenger will be used for 2FA." \
        18 78 4 \
        telegram "Telegram only" \
        max "MAX only" \
        both "Telegram and MAX")

    FREE2FA_TELEGRAM_BOT_TOKEN=none
    FREE2FA_TELEGRAM_BOT_PROXY=""
    FREE2FA_MAX_BOT_TOKEN=""

    if [[ "$mode" = "telegram" || "$mode" = "both" ]]; then
        FREE2FA_TELEGRAM_BOT_TOKEN=$(require_messenger_token "Telegram" "")
        FREE2FA_TELEGRAM_BOT_PROXY=$(ui_optional_password \
            "Optional Telegram proxy URL.\n\
Examples: socks5://host:1080 or http://host:3128.\n\
Leave empty for a direct connection.")
    fi
    if [[ "$mode" = "max" || "$mode" = "both" ]]; then
        FREE2FA_MAX_BOT_TOKEN=$(require_messenger_token "MAX" "")
    fi
}

configure_upgrade_messengers() {
    local mode
    local telegram_token
    local telegram_proxy
    local max_token

    telegram_token=$(env_get FREE2FA_TELEGRAM_BOT_TOKEN || true)
    telegram_proxy=$(env_get FREE2FA_TELEGRAM_BOT_PROXY || true)
    max_token=$(env_get FREE2FA_MAX_BOT_TOKEN || true)

    mode=$(ui_capture --menu \
        "Messenger mode after upgrade.\n\n\
Preserve keeps the old Telegram-only configuration exactly as it is." \
        20 78 5 \
        preserve "Preserve current messenger settings (recommended)" \
        telegram "Use Telegram only" \
        max "Use MAX only" \
        both "Use Telegram and MAX")

    case "$mode" in
        preserve)
            return
            ;;
        telegram)
            telegram_token=$(require_messenger_token "Telegram" "$telegram_token")
            max_token=""
            ;;
        max)
            max_token=$(require_messenger_token "MAX" "$max_token")
            telegram_token=none
            telegram_proxy=""
            ;;
        both)
            telegram_token=$(require_messenger_token "Telegram" "$telegram_token")
            max_token=$(require_messenger_token "MAX" "$max_token")
            ;;
    esac

    env_set FREE2FA_TELEGRAM_BOT_TOKEN "$telegram_token"
    env_set FREE2FA_TELEGRAM_BOT_PROXY "$telegram_proxy"
    env_set FREE2FA_MAX_BOT_TOKEN "$max_token"
}

normalize_compose_project_name() {
    local name=$1
    name=${name,,}
    name=${name//[^a-z0-9_-]/}
    name=${name#"${name%%[a-z0-9]*}"}
    printf '%s' "${name:-free2fa4rdg}"
}

detect_compose_project_name() {
    local configured
    local container_id
    local detected
    local volume
    local candidate=""
    local matches=0

    configured=$(env_get COMPOSE_PROJECT_NAME || true)
    if [[ -n "$configured" ]]; then
        printf '%s' "$configured"
        return
    fi

    if [[ -f docker-compose.yml ]]; then
        container_id=$(run_with_timeout 15 docker compose \
            --env-file .env -f docker-compose.yml \
            ps -aq 2>/dev/null | head -n 1 || true)
        if [[ -n "$container_id" ]]; then
            detected=$(run_with_timeout 10 docker inspect --format \
                '{{ index .Config.Labels "com.docker.compose.project" }}' \
                "$container_id" 2>/dev/null || true)
            if [[ -n "$detected" ]]; then
                printf '%s' "$detected"
                return
            fi
        fi
    fi

    while IFS= read -r volume; do
        if [[ "$volume" = *_free2fa4rdg_db ]]; then
            candidate=${volume%_free2fa4rdg_db}
            matches=$((matches + 1))
        fi
    done < <(
        run_with_timeout 15 docker volume ls \
            --format '{{.Name}}' 2>/dev/null || true
    )
    if (( matches == 1 )); then
        printf '%s' "$candidate"
        return
    fi

    normalize_compose_project_name "$(basename "$PWD")"
}

select_migration_project_name() {
    local detected
    local selected
    local database_volume

    ui_progress "Detecting the old Docker Compose project and volumes...\n\nTimeout: 15 seconds."
    log_step "Detecting Compose project name"
    detected=$(detect_compose_project_name)
    selected=$(ui_input \
        "Compose project name of the OLD installation.\n\n\
It determines which Docker volumes contain the existing users database and CA.\n\
Keep the detected value when upgrading in the old installation directory." \
        "$detected")
    selected=$(normalize_compose_project_name "$selected")
    database_volume="${selected}_free2fa4rdg_db"

    ui_progress "Checking the old users database volume...\n\n$database_volume"
    log_step "Checking database volume $database_volume"
    if ! run_with_timeout 15 docker volume inspect \
        "$database_volume" >/dev/null 2>&1; then
        if ! ui_confirm \
            "The old users database volume was not found:\n\
$database_volume\n\n\
Continuing may start with an empty database. Continue only if the old stack has never been started or the project name above is correct."; then
            ui_message "Upgrade cancelled before any configuration was changed."
            exit 1
        fi
    fi

    MIGRATION_PROJECT_NAME="$selected"
}

compose_service_exists() {
    local service=$1
    awk -v service="$service" '
        $0 ~ /^  [^[:space:]][^:]*:[[:space:]]*$/ {
            name = $0
            sub(/^  /, "", name)
            sub(/:[[:space:]]*$/, "", name)
            if (name == service) {
                found = 1
            }
        }
        END { exit(found ? 0 : 1) }
    ' docker-compose.yml
}

compose_service_has_env_reference() {
    local service=$1
    local variable=$2
    awk -v service="$service" -v variable="$variable" '
        $0 ~ /^  [^[:space:]][^:]*:[[:space:]]*$/ {
            name = $0
            sub(/^  /, "", name)
            sub(/:[[:space:]]*$/, "", name)
            in_service = (name == service)
        }
        in_service && index($0, "${" variable) {
            found = 1
        }
        END { exit(found ? 0 : 1) }
    ' docker-compose.yml
}

compose_volume_exists() {
    local volume=$1
    grep -Eq "^  ${volume}:[[:space:]]*$" docker-compose.yml
}

audit_existing_compose() {
    local service
    local variable
    local purpose
    local volume

    report_line ""
    report_line "Docker Compose compatibility"
    report_line "----------------------------"

    if [[ ! -f docker-compose.yml ]]; then
        COMPOSE_ISSUES=$((COMPOSE_ISSUES + 1))
        report_line "COMPOSE MISSING: docker-compose.yml was not found"
        return
    fi

    for service in \
        free2fa4rdg_setup \
        free2fa4rdg_admin_html \
        free2fa4rdg_admin_api \
        free2fa4rdg_api \
        free2fa4rdg_freeradius; do
        if ! compose_service_exists "$service"; then
            COMPOSE_ISSUES=$((COMPOSE_ISSUES + 1))
            report_line "COMPOSE SERVICE MISSING: $service"
        fi
    done

    for volume in \
        free2fa4rdg_db \
        free2fa4rdg_admin_api_certs \
        free2fa4rdg_admin_html_certs \
        free2fa4rdg_ca_certs \
        free2fa4rdg_ca_private \
        free2fa4rdg_api_certs; do
        if ! compose_volume_exists "$volume"; then
            COMPOSE_ISSUES=$((COMPOSE_ISSUES + 1))
            report_line "COMPOSE VOLUME MISSING: $volume"
        fi
    done

    while IFS='|' read -r service variable purpose; do
        [[ -n "$service" ]] || continue
        if compose_service_exists "$service" \
            && ! compose_service_has_env_reference "$service" "$variable"; then
            COMPOSE_ISSUES=$((COMPOSE_ISSUES + 1))
            report_line \
                "COMPOSE VARIABLE NOT PASSED: $service <- $variable ($purpose)"
        fi
    done <<'EOF'
free2fa4rdg_setup|CA_EXPIRY_DAYS|root CA lifetime
free2fa4rdg_setup|SERVICE_CERT_EXPIRY_DAYS|service certificate lifetime
free2fa4rdg_setup|ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML|admin certificate DNS SAN
free2fa4rdg_admin_api|ADMIN_SECRET_KEY|JWT signing
free2fa4rdg_admin_api|ADMIN_RESET_SECRET|independent password reset
free2fa4rdg_admin_api|RESET_PASSWORD|password reset switch
free2fa4rdg_api|FREE2FA_LANG|interface language
free2fa4rdg_api|FREE2FA_API_KEY|pre-provisioned internal authentication
free2fa4rdg_api|FREE2FA_TELEGRAM_BOT_TOKEN|Telegram enablement
free2fa4rdg_api|FREE2FA_TELEGRAM_BOT_PROXY|legacy Telegram proxy
free2fa4rdg_api|FREE2FA_MAX_BOT_TOKEN|MAX enablement
free2fa4rdg_api|FREE2FA_MAX_API|MAX API URL
free2fa4rdg_api|FREE2FA_HTTP_TIMEOUT|messenger HTTP timeout
free2fa4rdg_api|FREE2FA_AUTO_REG_ENABLED|onboarding mode
free2fa4rdg_api|FREE2FA_BYPASS_ENABLED|zero-ID bypass mode
free2fa4rdg_api|FREE2FA_TIMEOUT|2FA decision timeout
free2fa4rdg_api|ALLOW_API_FAILURE_PASS|messenger fail-open mode
free2fa4rdg_api|FREE2FA_UNSAFE_MODE_ACK|risk acknowledgement
free2fa4rdg_api|FREE2FA_CACHE_ENABLED|cache behavior
free2fa4rdg_api|FREE2FA_CACHE_TTL|cache lifetime
free2fa4rdg_freeradius|RADIUS_CLIENT_SECRET|RADIUS shared secret
free2fa4rdg_freeradius|ALLOW_LEGACY_RADIUS_SECRET|legacy short-secret acknowledgement
free2fa4rdg_freeradius|FREE2FA_API_KEY|pre-provisioned internal authentication
free2fa4rdg_freeradius|FREE2FA_TIMEOUT|REST request timeout
free2fa4rdg_freeradius|RADIUS_START_SERVERS|initial workers
free2fa4rdg_freeradius|RADIUS_MAX_SERVERS|maximum workers
free2fa4rdg_freeradius|RADIUS_MAX_SPARE_SERVERS|maximum spare workers
free2fa4rdg_freeradius|RADIUS_MIN_SPARE_SERVERS|minimum spare workers
free2fa4rdg_freeradius|REQUIRE_MESSAGE_AUTHENTICATOR|RADIUS packet protection
free2fa4rdg_freeradius|FREE2FA_CACHE_ENABLED|cache behavior
free2fa4rdg_freeradius|FREE2FA_CACHE_TTL|cache lifetime
free2fa4rdg_freeradius|FREE2FA_DEBUG_ENABLED|debug mode
EOF

    if (( COMPOSE_ISSUES == 0 )); then
        report_line "OK: all required services, volumes and variable mappings were found"
    fi
}

choose_compose_action() {
    if [[ ! -f docker-compose.yml ]]; then
        report_line "ACTION: install the supported docker-compose.yml (no existing file)"
        printf 'replace'
        return
    fi

    ui_capture --menu \
        "Compose audit found $COMPOSE_ISSUES compatibility issue(s).\n\n\
Replacing updates services and images; the old file is backed up.\n\
Keeping preserves custom changes and leaves every reported issue for you to fix manually." \
        21 90 5 \
        replace "Back up and install the supported Compose (recommended)" \
        keep "Keep the existing Compose and report problems only"
}

validate_kept_compose() {
    ui_progress "Validating the existing docker-compose.yml...\n\nTimeout: 30 seconds."
    log_step "Validating kept Compose"
    if run_with_timeout 30 docker compose \
        --env-file .env -f docker-compose.yml config --quiet; then
        report_line "COMPOSE KEPT: Docker Compose syntax validation passed"
    else
        report_line "COMPOSE KEPT WITH ERROR: Docker Compose syntax validation failed"
        ui_message \
            "The existing docker-compose.yml was kept as requested, but Docker Compose validation failed.\n\n\
See $UPGRADE_REPORT. Services were not started."
    fi
}

create_new_env() {
    local generated
    local value

    FREE2FA_LANG=$(ui_input "Interface and bot language: ru or en" "ru")
    if [[ "$FREE2FA_LANG" != "ru" && "$FREE2FA_LANG" != "en" ]]; then
        ui_message "Language must be 'ru' or 'en'."
        exit 1
    fi

    configure_new_messengers
    FREE2FA_MAX_API=$(ui_input \
        "MAX API base URL" \
        "https://platform-api2.max.ru")
    if [[ "$FREE2FA_MAX_API" != https://* ]]; then
        ui_message "FREE2FA_MAX_API must use HTTPS."
        exit 1
    fi

    FREE2FA_HTTP_TIMEOUT=$(ui_input "Messenger HTTP timeout, seconds" "10")
    FREE2FA_TIMEOUT=$(ui_input "2FA confirmation timeout, seconds" "20")
    require_integer FREE2FA_HTTP_TIMEOUT "$FREE2FA_HTTP_TIMEOUT"
    require_integer FREE2FA_TIMEOUT "$FREE2FA_TIMEOUT"

    FREE2FA_AUTO_REG_ENABLED=$(ui_boolean \
        "Enable migration mode?\n\nUnknown users and users without an ID in an enabled messenger will be allowed while AUTO_REG remains enabled.")
    FREE2FA_BYPASS_ENABLED=$(ui_boolean \
        "Always allow users whose Telegram and MAX IDs are both 0?")
    ALLOW_API_FAILURE_PASS=$(ui_boolean \
        "Allow access when every configured messenger delivery fails?")
    FREE2FA_UNSAFE_MODE_ACK=$(acknowledge_unsafe_modes \
        "$FREE2FA_AUTO_REG_ENABLED" \
        "$FREE2FA_BYPASS_ENABLED" \
        "$ALLOW_API_FAILURE_PASS")

    generated=$(generate_random_key)
    value=$(ui_password \
        "RADIUS shared secret.\nLeave empty to generate a random 64-character value.")
    RADIUS_CLIENT_SECRET=${value:-$generated}
    if (( ${#RADIUS_CLIENT_SECRET} < 16 )); then
        ui_message "RADIUS_CLIENT_SECRET must contain at least 16 characters."
        exit 1
    fi

    REQUIRE_MESSAGE_AUTHENTICATOR=$(ui_boolean \
        "Require the RADIUS Message-Authenticator attribute?\n\nRecommended: Yes.")
    RADIUS_START_SERVERS=$(ui_input "Initial RADIUS workers" "5")
    RADIUS_MAX_SERVERS=$(ui_input "Maximum RADIUS workers" "32")
    RADIUS_MAX_SPARE_SERVERS=$(ui_input "Maximum spare RADIUS workers" "10")
    RADIUS_MIN_SPARE_SERVERS=$(ui_input "Minimum spare RADIUS workers" "3")
    for variable in \
        RADIUS_START_SERVERS RADIUS_MAX_SERVERS \
        RADIUS_MAX_SPARE_SERVERS RADIUS_MIN_SPARE_SERVERS; do
        require_integer "$variable" "${!variable}"
    done

    FREE2FA_CACHE_ENABLED=$(ui_boolean \
        "Enable trusted-computer cache by User-Name and MS-Machine-Name?")
    FREE2FA_CACHE_TTL=$(ui_input \
        "Trusted-computer cache lifetime, seconds" \
        "32400")
    require_integer FREE2FA_CACHE_TTL "$FREE2FA_CACHE_TTL"
    FREE2FA_DEBUG_ENABLED=$(ui_boolean "Enable FreeRADIUS debug logging?")

    generated=$(generate_random_key)
    value=$(ui_password \
        "JWT signing key.\nLeave empty to generate a random 64-character value.")
    ADMIN_SECRET_KEY=${value:-$generated}
    generated=$(generate_random_key)
    value=$(ui_password \
        "Independent password-reset key.\nLeave empty to generate one.")
    ADMIN_RESET_SECRET=${value:-$generated}
    generated=$(generate_random_key)
    value=$(ui_password \
        "Internal FreeRADIUS-to-API key.\nLeave empty to generate one.")
    FREE2FA_API_KEY=${value:-$generated}

    for secret_name in ADMIN_SECRET_KEY ADMIN_RESET_SECRET FREE2FA_API_KEY; do
        value=${!secret_name}
        if (( ${#value} < 32 )); then
            ui_message "$secret_name must contain at least 32 characters."
            exit 1
        fi
    done
    if [[ "$ADMIN_SECRET_KEY" = "$ADMIN_RESET_SECRET" ]]; then
        ui_message "JWT and password-reset keys must be different."
        exit 1
    fi

    RESET_PASSWORD=$(ui_boolean "Enable the administrator password-reset endpoint?")
    ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML=$(ui_input \
        "Additional DNS name for the admin portal certificate" \
        "free2fa4rdg")
    CA_EXPIRY_DAYS=$(ui_input "Root CA validity, days" "3650")
    SERVICE_CERT_EXPIRY_DAYS=$(ui_input \
        "Service certificate validity, days" \
        "397")
    require_integer CA_EXPIRY_DAYS "$CA_EXPIRY_DAYS"
    require_integer SERVICE_CERT_EXPIRY_DAYS "$SERVICE_CERT_EXPIRY_DAYS"

    cat >.env <<EOF
FREE2FA_IMAGE_VERSION=latest
CA_EXPIRY_DAYS=$CA_EXPIRY_DAYS
SERVICE_CERT_EXPIRY_DAYS=$SERVICE_CERT_EXPIRY_DAYS
ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML=$ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML
FREE2FA_LANG=$FREE2FA_LANG
FREE2FA_TELEGRAM_BOT_TOKEN=$FREE2FA_TELEGRAM_BOT_TOKEN
FREE2FA_TELEGRAM_BOT_PROXY=$FREE2FA_TELEGRAM_BOT_PROXY
FREE2FA_MAX_BOT_TOKEN=$FREE2FA_MAX_BOT_TOKEN
FREE2FA_MAX_API=$FREE2FA_MAX_API
FREE2FA_HTTP_TIMEOUT=$FREE2FA_HTTP_TIMEOUT
FREE2FA_AUTO_REG_ENABLED=$FREE2FA_AUTO_REG_ENABLED
FREE2FA_BYPASS_ENABLED=$FREE2FA_BYPASS_ENABLED
FREE2FA_TIMEOUT=$FREE2FA_TIMEOUT
ALLOW_API_FAILURE_PASS=$ALLOW_API_FAILURE_PASS
FREE2FA_UNSAFE_MODE_ACK=$FREE2FA_UNSAFE_MODE_ACK
FREE2FA_API_KEY=$FREE2FA_API_KEY
RADIUS_CLIENT_SECRET=$RADIUS_CLIENT_SECRET
ALLOW_LEGACY_RADIUS_SECRET=false
RADIUS_START_SERVERS=$RADIUS_START_SERVERS
RADIUS_MAX_SERVERS=$RADIUS_MAX_SERVERS
RADIUS_MAX_SPARE_SERVERS=$RADIUS_MAX_SPARE_SERVERS
RADIUS_MIN_SPARE_SERVERS=$RADIUS_MIN_SPARE_SERVERS
REQUIRE_MESSAGE_AUTHENTICATOR=$REQUIRE_MESSAGE_AUTHENTICATOR
FREE2FA_CACHE_ENABLED=$FREE2FA_CACHE_ENABLED
FREE2FA_CACHE_TTL=$FREE2FA_CACHE_TTL
FREE2FA_DEBUG_ENABLED=$FREE2FA_DEBUG_ENABLED
ADMIN_SECRET_KEY=$ADMIN_SECRET_KEY
ADMIN_RESET_SECRET=$ADMIN_RESET_SECRET
RESET_PASSWORD=$RESET_PASSWORD
EOF
    chmod 0600 .env
}

upgrade_existing_env() {
    local backup
    local legacy_language
    local unsafe_ack
    local auto_reg
    local bypass
    local failure_pass
    local compose_project
    local radius_secret
    local replacement_secret

    log_step "Starting in-place upgrade"
    select_migration_project_name
    compose_project="$MIGRATION_PROJECT_NAME"
    backup=".env.backup-$(date +%Y%m%d-%H%M%S)"
    UPGRADE_REPORT="upgrade-report-$(date +%Y%m%d-%H%M%S).txt"
    cp -p .env "$backup"
    sed -i 's/\r$//' .env
    chmod 0600 .env "$backup"
    : >"$UPGRADE_REPORT"
    chmod 0600 "$UPGRADE_REPORT"

    report_line "Free2FA4RDG compatibility audit"
    report_line "Generated: $(date --iso-8601=seconds 2>/dev/null || date)"
    report_line "Environment backup: $backup"
    report_line "Compose project: $compose_project"
    report_line "Expected users DB volume: ${compose_project}_free2fa4rdg_db"
    report_line ""
    report_line ".env compatibility"
    report_line "------------------"

    ENV_REPAIR_MODE=$(choose_env_repair_mode)
    report_line "Selected .env policy: $ENV_REPAIR_MODE"
    ui_progress "Checking and extending .env...\n\nExisting values are preserved unless the selected policy allows repair."
    log_step "Auditing .env with policy $ENV_REPAIR_MODE"

    legacy_language=$(env_get FREE2FA_TELEGRAM_BOT_LANGUAGE || true)
    env_set COMPOSE_PROJECT_NAME "$compose_project"
    ensure_env_setting FREE2FA_IMAGE_VERSION "latest" nonempty \
        "Docker image release suffix; latest or an archived version such as 0.2."
    ensure_env_setting FREE2FA_LANG "${legacy_language:-ru}" lang \
        "Preferred interface language; ru or en."
    ensure_env_setting FREE2FA_TELEGRAM_BOT_TOKEN "none" any \
        "Telegram token; none disables Telegram."
    ensure_env_setting FREE2FA_TELEGRAM_BOT_PROXY "" any \
        "Optional legacy HTTP/SOCKS proxy for Telegram."
    ensure_env_setting FREE2FA_MAX_BOT_TOKEN "" any \
        "MAX token; an empty value disables MAX."
    ensure_env_setting FREE2FA_MAX_API "https://platform-api2.max.ru" https \
        "MAX API must be an absolute HTTPS URL."
    ensure_env_setting FREE2FA_HTTP_TIMEOUT "10" integer \
        "Messenger HTTP timeout in seconds."
    ensure_env_setting FREE2FA_AUTO_REG_ENABLED "false" boolean \
        "Controlled onboarding mode."
    ensure_env_setting FREE2FA_BYPASS_ENABLED "false" boolean \
        "Global bypass for users with zero messenger IDs."
    ensure_env_setting FREE2FA_TIMEOUT "20" integer \
        "2FA confirmation timeout in seconds."
    ensure_env_setting ALLOW_API_FAILURE_PASS "false" boolean \
        "Fail-open behavior when every messenger delivery fails."
    ensure_env_setting FREE2FA_UNSAFE_MODE_ACK "false" boolean \
        "Explicit acknowledgement for controlled-risk modes."
    ensure_env_setting FREE2FA_API_KEY "__GENERATE__" secret32 \
        "Shared internal API key; at least 32 characters."
    ensure_env_setting ADMIN_RESET_SECRET "__GENERATE__" secret32 \
        "Independent password-reset key; at least 32 characters."
    ensure_env_setting ADMIN_SECRET_KEY "__GENERATE__" secret32 \
        "JWT signing key; at least 32 characters."
    ensure_env_setting CA_EXPIRY_DAYS "3650" integer \
        "Root CA lifetime in days."
    local ca_expiry
    local service_cert_default="397"
    ca_expiry=$(env_get CA_EXPIRY_DAYS || true)
    if [[ "$ca_expiry" =~ ^[0-9]+$ ]] && (( ca_expiry < service_cert_default )); then
        service_cert_default="$ca_expiry"
    fi
    ensure_env_setting SERVICE_CERT_EXPIRY_DAYS \
        "$service_cert_default" integer \
        "Service certificate lifetime in days; it cannot exceed CA_EXPIRY_DAYS."
    reconcile_certificate_lifetimes
    ensure_env_setting ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML "free2fa4rdg" nonempty \
        "Additional DNS SAN for the administrator portal."
    ensure_env_setting REQUIRE_MESSAGE_AUTHENTICATOR "true" boolean \
        "RADIUS Message-Authenticator protection."
    ensure_env_setting RADIUS_CLIENT_SECRET "__GENERATE__" nonempty \
        "RADIUS shared secret; changing it also requires updating Windows NPS."
    ensure_env_setting ALLOW_LEGACY_RADIUS_SECRET "false" boolean \
        "Explicit temporary allowance for a short legacy RADIUS secret."
    ensure_env_setting RADIUS_START_SERVERS "5" integer \
        "Initial RADIUS worker count."
    ensure_env_setting RADIUS_MAX_SERVERS "32" integer \
        "Maximum RADIUS worker count."
    ensure_env_setting RADIUS_MAX_SPARE_SERVERS "10" integer \
        "Maximum spare RADIUS worker count."
    ensure_env_setting RADIUS_MIN_SPARE_SERVERS "3" integer \
        "Minimum spare RADIUS worker count."
    ensure_env_setting FREE2FA_CACHE_ENABLED "true" boolean \
        "Trusted-computer cache switch."
    ensure_env_setting FREE2FA_CACHE_TTL "32400" integer \
        "Trusted-computer cache lifetime."
    ensure_env_setting FREE2FA_DEBUG_ENABLED "false" boolean \
        "FreeRADIUS debug logging switch."
    ensure_env_setting RESET_PASSWORD "false" boolean \
        "Administrator password-reset endpoint switch."

    configure_upgrade_messengers
    ui_progress "Checking RADIUS and controlled-risk settings..."

    if env_has RADIUS_CLIENT_SECRET; then
        radius_secret=$(env_get RADIUS_CLIENT_SECRET || true)
    else
        radius_secret=""
    fi
    if [[ -n "$radius_secret" ]] && (( ${#radius_secret} < 16 )); then
        report_line \
            "ENV SECURITY WARNING: RADIUS_CLIENT_SECRET is shorter than 16 characters"
        if [[ "$ENV_REPAIR_MODE" = "report" ]]; then
            report_line \
                "  SKIPPED: set ALLOW_LEGACY_RADIUS_SECRET=true temporarily or coordinate a new secret with NPS"
        elif ui_confirm \
            "The existing RADIUS secret is shorter than 16 characters.\n\n\
Keep it temporarily so NPS continues working?\n\
Choose No to enter a new secret now (the NPS configuration must then be updated)."; then
            env_set ALLOW_LEGACY_RADIUS_SECRET "true"
            report_line \
                "  FIXED: short secret preserved with ALLOW_LEGACY_RADIUS_SECRET=true"
        else
            replacement_secret=$(ui_password \
                "Enter a new RADIUS secret (minimum 16 characters).\n\
Remember to configure the same value in Windows NPS.")
            if (( ${#replacement_secret} < 16 )); then
                ui_message "RADIUS secret was not changed: minimum length is 16."
                exit 1
            fi
            env_set RADIUS_CLIENT_SECRET "$replacement_secret"
            env_set ALLOW_LEGACY_RADIUS_SECRET "false"
            report_line \
                "  FIXED: RADIUS secret replaced; Windows NPS must be updated"
        fi
    elif [[ -n "$radius_secret" && "$ENV_REPAIR_MODE" != "report" ]]; then
        env_set ALLOW_LEGACY_RADIUS_SECRET "false"
    fi

    auto_reg=$(env_get FREE2FA_AUTO_REG_ENABLED || true)
    bypass=$(env_get FREE2FA_BYPASS_ENABLED || true)
    failure_pass=$(env_get ALLOW_API_FAILURE_PASS || true)
    if is_true "${auto_reg:-false}" \
        || is_true "${bypass:-false}" \
        || is_true "${failure_pass:-false}"; then
        if [[ "$ENV_REPAIR_MODE" = "report" ]]; then
            unsafe_ack=$(env_get FREE2FA_UNSAFE_MODE_ACK || true)
            if ! is_true "$unsafe_ack"; then
                report_line \
                    "ENV RUNTIME ERROR: a controlled-risk mode is enabled but FREE2FA_UNSAFE_MODE_ACK is not true"
            fi
        else
            unsafe_ack=$(acknowledge_unsafe_modes \
                "${auto_reg:-false}" \
                "${bypass:-false}" \
                "${failure_pass:-false}")
            env_set FREE2FA_UNSAFE_MODE_ACK "$unsafe_ack"
            report_line \
                "ENV REVIEWED: controlled-risk modes were explicitly acknowledged"
        fi
    fi

    ui_progress "Auditing the existing docker-compose.yml..."
    log_step "Auditing existing Compose"
    audit_existing_compose
    COMPOSE_ACTION=$(choose_compose_action)
    if [[ "$COMPOSE_ACTION" = "replace" ]]; then
        report_line \
            "COMPOSE ACTION: back up and replace with the supported Compose"
    else
        report_line \
            "COMPOSE ACTION: keep existing file; reported mappings remain the operator's responsibility"
    fi

    report_line ""
    report_line "Summary"
    report_line "-------"
    report_line ".env issues detected: $ENV_ISSUES"
    report_line "Compose issues detected: $COMPOSE_ISSUES"
    report_line "No secret values are included in this report."
    if ui_confirm \
        "Compatibility audit completed.\n\n\
Report: $UPGRADE_REPORT\n\
.env issues: $ENV_ISSUES\n\
Compose issues: $COMPOSE_ISSUES\n\n\
View the detailed report now?\n\
In the report use arrows/PageUp/PageDown, then Tab and Enter to close."; then
        ui_textbox "$UPGRADE_REPORT"
    fi

    ui_message \
        "Compatibility audit completed.\n\n\
Backup: $backup\n\n\
Compose project: $compose_project\n\
Users database volume: ${compose_project}_free2fa4rdg_db\n\n\
Report: $UPGRADE_REPORT\n\
.env issues: $ENV_ISSUES\n\
Compose issues: $COMPOSE_ISSUES\n\n\
Skipped findings were not silently changed; review the report before starting services."
}

compact_curl_error() {
    local error_file=$1
    tr '\n' ' ' <"$error_file" | tr -s '[:space:]' ' ' | cut -c1-500
}

download_remote_compose() {
    local destination=$1
    local default_error
    local ipv4_error
    local default_text
    local ipv4_text
    local curl_args=(
        --proto '=https'
        --tlsv1.2
        --connect-timeout 10
        --max-time 30
        --silent
        --show-error
        --fail
        --location
    )

    default_error=$(mktemp)
    ipv4_error=$(mktemp)

    if curl "${curl_args[@]}" "$COMPOSE_URL" \
        -o "$destination" 2>"$default_error"; then
        rm -f "$default_error" "$ipv4_error"
        return 0
    fi
    default_text=$(compact_curl_error "$default_error")
    log_step "Compose download failed on default route: ${default_text:-unknown curl error}"

    # A broken IPv6 route is common on otherwise connected servers. Retry
    # explicitly over IPv4 before falling back to the existing Compose.
    if curl -4 "${curl_args[@]}" "$COMPOSE_URL" \
        -o "$destination" 2>"$ipv4_error"; then
        log_step "Compose download succeeded through IPv4 fallback"
        rm -f "$default_error" "$ipv4_error"
        return 0
    fi
    ipv4_text=$(compact_curl_error "$ipv4_error")
    log_step "Compose download failed through IPv4: ${ipv4_text:-unknown curl error}"

    COMPOSE_DOWNLOAD_ERROR="Default route: ${default_text:-unknown curl error}
IPv4 fallback: ${ipv4_text:-unknown curl error}"
    rm -f "$default_error" "$ipv4_error"
    return 1
}

download_compose() {
    local compose_tmp
    local compose_backup
    local source_file=""
    local source_description=""
    local COMPOSE_DOWNLOAD_ERROR=""
    compose_tmp=$(mktemp)

    if [[ -n "$COMPOSE_SOURCE_FILE" ]]; then
        source_file="$COMPOSE_SOURCE_FILE"
        source_description="explicit local file: $COMPOSE_SOURCE_FILE"
    elif [[ -f "$BUNDLED_COMPOSE" ]]; then
        source_file="$BUNDLED_COMPOSE"
        source_description="bundled repository file: $BUNDLED_COMPOSE"
    fi

    if [[ -n "$source_file" ]]; then
        ui_progress "Using the local supported Compose...\n\n$source_file"
        log_step "Using $source_description"
        if ! cp -p "$source_file" "$compose_tmp"; then
            rm -f "$compose_tmp"
            ui_message "Could not read the local Compose source:\n$source_file"
            exit 1
        fi
    else
        ui_progress "Downloading the supported docker-compose.yml...\n\n\
Connection timeout: 10 seconds\n\
Overall timeout: 60 seconds"
        log_step "Downloading Compose from $COMPOSE_URL"
        if ! download_remote_compose "$compose_tmp"; then
            rm -f "$compose_tmp"
            if [[ -f docker-compose.yml ]]; then
                COMPOSE_ACTION="keep"
                report_line \
                    "COMPOSE DOWNLOAD FAILED: existing file was kept ($COMPOSE_URL)"
                ui_message \
                    "The supported Compose could not be downloaded from this server.\n\n\
URL: $COMPOSE_URL\n\n\
$COMPOSE_DOWNLOAD_ERROR\n\n\
The existing docker-compose.yml was kept.\n\
Full details: $INSTALL_LOG\n\n\
Test on this server with:\n\
curl -4 -fI '$COMPOSE_URL'"
                return 0
            fi
            ui_message \
                "The supported Compose could not be downloaded and no existing docker-compose.yml is available.\n\n\
URL: $COMPOSE_URL\n\n\
$COMPOSE_DOWNLOAD_ERROR\n\n\
Full details: $INSTALL_LOG"
            exit 1
        fi
        source_description="$COMPOSE_URL"
    fi

    ui_progress "Validating the supported Compose...\n\nTimeout: 30 seconds."
    log_step "Validating Compose from $source_description"
    if ! run_with_timeout 30 docker compose \
        --env-file .env -f "$compose_tmp" config --quiet; then
        rm -f "$compose_tmp"
        log_step "Supported Compose validation failed"
        if [[ -f docker-compose.yml ]]; then
            COMPOSE_ACTION="keep"
            report_line \
                "COMPOSE VALIDATION FAILED: existing file was kept ($source_description)"
            ui_message \
                "The candidate Compose did not pass validation.\n\n\
The existing docker-compose.yml was kept. See $INSTALL_LOG."
            return 0
        fi
        ui_message "The candidate Compose did not pass validation."
        exit 1
    fi

    if [[ -f docker-compose.yml ]]; then
        compose_backup="docker-compose.yml.backup-$(date +%Y%m%d-%H%M%S)"
        cp -p docker-compose.yml "$compose_backup"
        log_step "Compose backup: $compose_backup"
    fi
    install -m 0644 "$compose_tmp" docker-compose.yml
    rm -f "$compose_tmp"
    report_line "COMPOSE INSTALLED FROM: $source_description"
    log_step "Compose installed successfully"
}

if [[ "${INSTALL_SH_LIB_ONLY:-false}" = "true" ]]; then
    return 0
fi

ensure_tui
log_step "Installer started in $PWD"
ensure_docker

mode="new"
if [[ -f .env ]]; then
    mode=$(ui_capture --menu \
        "An existing .env file was found. Choose an operation." \
        18 78 4 \
        upgrade "Upgrade in place and preserve current settings" \
        new "Create a new configuration (the old file will be backed up)")
fi

if [[ "$mode" = "upgrade" ]]; then
    upgrade_existing_env
else
    if [[ -f .env ]]; then
        if ! ui_confirm \
            "Create a new configuration?\n\nThe current .env will be backed up before it is replaced."; then
            ui_message "Configuration was not changed."
            exit 1
        fi
        cp -p .env ".env.backup-$(date +%Y%m%d-%H%M%S)"
    fi
    create_new_env
    COMPOSE_ACTION="replace"
fi

if [[ "$COMPOSE_ACTION" = "replace" ]]; then
    download_compose
else
    validate_kept_compose
fi

ui_message \
    "Configuration completed successfully.\n\n\
The .env file has mode 0600.\n\
Compatibility report: ${UPGRADE_REPORT:-not applicable for a new installation}.\n\
Installer log: $INSTALL_LOG\n\
Initial portal credentials: admin / admin.\n\
This account can only change its password.\n\n\
Start or update services with:\n\
docker compose pull\n\
docker compose up -d --force-recreate"

clear
echo "Configuration completed."
echo "Installer log: $INSTALL_LOG"
if [[ -n "$UPGRADE_REPORT" ]]; then
    echo "Compatibility report: $UPGRADE_REPORT"
fi
echo "Run: docker compose pull"
echo "Run: docker compose up -d --force-recreate"
