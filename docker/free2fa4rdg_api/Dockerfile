FROM python:3.13-slim@sha256:27f90d79cc85e9b7b2560063ef44fa0e9eaae7a7c3f5a9f74563065c5477cc24

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/venv \
    PATH="/venv/bin:${PATH}" \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt

WORKDIR /app

COPY requirements.txt ./requirements.txt
COPY --chmod=0755 entrypoint.sh ./entrypoint.sh

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        gosu \
    ; \
    rm -rf /var/lib/apt/lists/*; \
    python -m venv "${VIRTUAL_ENV}"; \
    pip install --no-cache-dir --upgrade \
        pip \
        setuptools \
        wheel \
    ; \
    pip install --no-cache-dir -r /app/requirements.txt

# MAX API uses the Russian Trusted CA chain. Store it under /usr/share:
# compose mounts the internal project CA over /usr/local/share/ca-certificates.
COPY ./certs/ /usr/share/ca-certificates/free2fa4rdg/
RUN set -eux; \
    printf '%s\n' \
      free2fa4rdg/russian_trusted_root_ca.crt \
      free2fa4rdg/russian_trusted_sub_ca_rsa2024.crt \
      >> /etc/ca-certificates.conf; \
    update-ca-certificates

COPY ./files/app/ /app/

RUN set -eux; \
    mkdir -p /app/db /app/certs /var/log /opt/db; \
    groupadd -r apiuser || true; \
    useradd  -r -g apiuser apiuser || true; \
    chown -R apiuser:apiuser /app /var/log /venv /opt/db

EXPOSE 5000

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python", "main.py"]
