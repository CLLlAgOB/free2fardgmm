FROM nginx:1-alpine@sha256:61e01287e546aac28a3f56839c136b31f590273f3b41187a36f46f6a03bbfe22

RUN set -eux; \
    apk add --no-cache apache2-utils ca-certificates; \
    update-ca-certificates

COPY ./nginx/nginx.conf /etc/nginx/nginx.conf
COPY ./files/ /usr/share/nginx/html/

# Every image gets a content-derived asset version. A new CSS/JS payload
# therefore has a new URL and cannot be confused with a browser-cached one.
RUN set -eux; \
    asset_version="$(sha256sum /usr/share/nginx/html/static/* | sha256sum | cut -c 1-16)"; \
    sed -i "s/__FREE2FA_ASSET_VERSION__/${asset_version}/g" \
        /usr/share/nginx/html/index.html \
        /usr/share/nginx/html/static/loader.js; \
    ! grep -R "__FREE2FA_ASSET_VERSION__" /usr/share/nginx/html

COPY --chmod=0755 entrypoint.sh /usr/local/bin/custom-entrypoint.sh

ENV SRC_CA=/usr/local/share/ca-certificates/ca.crt \
    NGINX_CERT_DIR=/usr/share/nginx/html/certs

EXPOSE 80 443

HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD wget --no-check-certificate -qO- https://localhost/ >/dev/null 2>&1 || exit 1

ENTRYPOINT ["/usr/local/bin/custom-entrypoint.sh"]
