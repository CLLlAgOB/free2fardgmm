FROM python:3.13-slim@sha256:27f90d79cc85e9b7b2560063ef44fa0e9eaae7a7c3f5a9f74563065c5477cc24

WORKDIR /app

# Setup dependencies
COPY requirements.txt .
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends gosu; \
    rm -rf /var/lib/apt/lists/*; \
    pip install --no-cache-dir -r requirements.txt

# Copy the code and entry point
COPY adminapi.py ./adminapi.py
COPY --chmod=0755 entrypoint.sh ./entrypoint.sh

# Creating a user
RUN groupadd -r apiuser && useradd -r -g apiuser apiuser

EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]
