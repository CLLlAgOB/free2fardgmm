#!/bin/bash

# generate-certs.sh
# Copyright (C) 2025 Voloskov Aleksandr Nikolaevich

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

set -Eeuo pipefail

# Create directories for CA root certificate
mkdir -p /certs/rootca /certs/rootpca

# CA root certificate parameters
CA_KEY="/certs/rootpca/ca.key" # Path for the private key
CA_CERT="/certs/rootca/ca.crt" # Path for the public key (certificate)
CA_SUBJECT="/CN=free2fa4rdg"
CA_EXPIRY_DAYS=${CA_EXPIRY_DAYS:-5475} # Default to 15 years if not set
# 365 keeps the image compatible with legacy Compose files whose root CA was
# configured for one year and which do not pass this newer variable.
SERVICE_CERT_EXPIRY_DAYS=${SERVICE_CERT_EXPIRY_DAYS:-365}
CA_REGENERATED=false

if ! [[ "$CA_EXPIRY_DAYS" =~ ^[0-9]+$ ]] || (( CA_EXPIRY_DAYS < 365 )); then
    echo "CA_EXPIRY_DAYS must be an integer of at least 365" >&2
    exit 1
fi
if ! [[ "$SERVICE_CERT_EXPIRY_DAYS" =~ ^[0-9]+$ ]] \
    || (( SERVICE_CERT_EXPIRY_DAYS < 1 || SERVICE_CERT_EXPIRY_DAYS > CA_EXPIRY_DAYS )); then
    echo "SERVICE_CERT_EXPIRY_DAYS must be between 1 and CA_EXPIRY_DAYS" >&2
    exit 1
fi
if [[ -n ${ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML:-} ]] \
    && ! [[ "$ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]$|^[A-Za-z0-9]$ ]]; then
    echo "ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML is not a valid DNS name" >&2
    exit 1
fi

# Function for logging
log() {
    # Date and time format: YYYY-MM-DD HH:MM:SS
    local level=${1:-INFO}
    local message=${2:-}
    local timestamp
    timestamp=$(date +"%Y-%m-%d %H:%M:%S")
    echo "$timestamp - free2fa4rdg_setup - $level - $message"
    return 0
}

# Check certificate expiry (returns 0 if the certificate is valid for more than 30 days)
check_cert_expiry() {
    local cert=$1
    log "INFO" "Checking expiry for certificate: $cert"

    if [[ -f "$cert" ]]; then
        local expiry_date
        expiry_date=$(openssl x509 -enddate -noout -in "$cert" | cut -d= -f2)
        # Convert the expiry date to a format acceptable by the date command
        local formatted_expiry_date
        if ! formatted_expiry_date=$(date -d "${expiry_date// GMT/}" +%s 2>/dev/null); then
            log "INFO" "Error processing expiry date: $expiry_date"
            return 1
        fi

        local current_seconds diff_seconds days_left
        current_seconds=$(date +%s)
        diff_seconds=$((formatted_expiry_date - current_seconds))
        days_left=$((diff_seconds / 86400))
        log "INFO" "Days until expiry: $days_left"

        if (( days_left > 30 )); then
            log "INFO" "Certificate is valid for more than 30 days."
            return 0
        else
            log "INFO" "Certificate is valid for less than 30 days."
            return 1
        fi
    else
        log "INFO" "Certificate not found: $cert"
        return 1
    fi
}

# Function to generate certificates for microservices
generate_service_cert() {
    local service=$1
    local service_expiry_days=${2:-365} # Default to 1 year if not set
    local additional_dns_name=${3:-}
    SERVICE_DIR="/certs/${service}"
    mkdir -p "$SERVICE_DIR"
    SERVICE_KEY="${SERVICE_DIR}/${service}.key"
    SERVICE_CSR="${SERVICE_DIR}/${service}.csr"
    SERVICE_CERT="${SERVICE_DIR}/${service}.crt"
    SERVICE_CONFIG="${SERVICE_DIR}/${service}.cnf"
    SERVICE_PROFILE="${SERVICE_DIR}/.certificate-profile"
    EXPECTED_PROFILE="v2|days=${service_expiry_days}|dns=${additional_dns_name}"

    # Create a config for the certificate with SAN (Subject Alternative Name)
    {
        echo "[req]"
        echo "distinguished_name = req_distinguished_name"
        echo "req_extensions = v3_req"
        echo "prompt = no"
        echo ""
        echo "[req_distinguished_name]"
        echo "CN = $service"
        echo ""
        echo "[v3_req]"
        echo "basicConstraints = critical, CA:FALSE"
        echo "keyUsage = critical, digitalSignature, keyEncipherment"
        echo "extendedKeyUsage = serverAuth"
        echo "subjectAltName = @alt_names"
        echo ""
        echo "[alt_names]"
        echo "DNS.1 = $service"
        if [[ -n "$additional_dns_name" ]]; then
            echo "DNS.2 = $additional_dns_name"
        fi
    } >"$SERVICE_CONFIG"

    local expected_sans="DNS:${service}"
    if [[ -n "$additional_dns_name" ]]; then
        expected_sans+=",DNS:${additional_dns_name}"
    fi
    local actual_sans=""
    if [[ -f "$SERVICE_CERT" ]]; then
        actual_sans=$(
            openssl x509 -in "$SERVICE_CERT" -noout -ext subjectAltName 2>/dev/null \
                | tail -n +2 | tr -d '[:space:]'
        )
    fi

    local cert_is_current=true
    if [[ "$CA_REGENERATED" = true ]] \
        || ! check_cert_expiry "$SERVICE_CERT" \
        || ! openssl verify -CAfile "$CA_CERT" "$SERVICE_CERT" >/dev/null 2>&1 \
        || [[ "$actual_sans" != "$expected_sans" ]] \
        || [[ ! -f "$SERVICE_PROFILE" ]] \
        || [[ "$(<"$SERVICE_PROFILE")" != "$EXPECTED_PROFILE" ]] \
        || [[ ! -f "$SERVICE_KEY" ]] \
        || [[ "$(openssl x509 -noout -modulus -in "$SERVICE_CERT" 2>/dev/null)" \
             != "$(openssl rsa -noout -modulus -in "$SERVICE_KEY" 2>/dev/null)" ]]; then
        cert_is_current=false
    fi

    if [[ "$cert_is_current" = true ]]; then
        log "INFO" "Certificate for $service is valid for more than 30 days and does not require renewal."
    else
        log "INFO" "Generating/updating certificate for $service."
        # Generate a key
        openssl genrsa -out "$SERVICE_KEY" 2048
        chmod 0600 "$SERVICE_KEY"
        # Generate a CSR using the configuration
        openssl req -new -key "$SERVICE_KEY" -out "$SERVICE_CSR" -config "$SERVICE_CONFIG"
        # Sign the certificate using the CA root
        openssl x509 -req -in "$SERVICE_CSR" -CA "$CA_CERT" -CAkey "$CA_KEY" -CAcreateserial -out "$SERVICE_CERT" -days "$service_expiry_days" -sha256 -extfile "$SERVICE_CONFIG" -extensions v3_req
        printf '%s\n' "$EXPECTED_PROFILE" >"$SERVICE_PROFILE"
    fi
    return 0
}

# Generate/update the CA root certificate if it does not exist or is expired
if ! check_cert_expiry "$CA_CERT" \
    || [[ ! -f "$CA_KEY" ]] \
    || [[ "$(openssl x509 -noout -modulus -in "$CA_CERT" 2>/dev/null)" \
         != "$(openssl rsa -noout -modulus -in "$CA_KEY" 2>/dev/null)" ]]; then
    log "INFO" "Generating/updating the CA root certificate."
    openssl genrsa -out "$CA_KEY" 4096
    chmod 0600 "$CA_KEY"
    openssl req -x509 -new -key "$CA_KEY" -sha256 -days "$CA_EXPIRY_DAYS" \
        -out "$CA_CERT" -subj "$CA_SUBJECT" \
        -addext "basicConstraints=critical,CA:TRUE" \
        -addext "keyUsage=critical,keyCertSign,cRLSign"
    # Convert the CA root public certificate to DER format for Windows
    openssl x509 -inform PEM -in "$CA_CERT" -outform DER -out /certs/rootca/ca.der
    CA_REGENERATED=true
fi
chmod 0600 "$CA_KEY"

# Generate/update certificates for each microservice
for service in free2fa4rdg_admin_api free2fa4rdg_api; do
    generate_service_cert "$service" "$SERVICE_CERT_EXPIRY_DAYS"
done
generate_service_cert \
    "free2fa4rdg_admin_html" \
    "$SERVICE_CERT_EXPIRY_DAYS" \
    "${ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML:-}"

if [[ "${CERT_GENERATION_ONLY:-false}" = "true" ]]; then
    log "INFO" "Certificate generation check completed."
    exit 0
fi

log "INFO" "Waiting for admin api availability"
until curl -s --cacert /certs/rootca/ca.crt -o /dev/null -w '%{http_code}' https://free2fa4rdg_admin_api:8000/health | grep -q "200"; do
    sleep 5
done

log "INFO" "All done! Quit."
