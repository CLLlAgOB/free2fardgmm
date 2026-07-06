# Free2FA4RDG MM: Telegram + MAX two-factor authentication for RD Gateway

**English** | [**Русский**](READMERU.md)

[![Docker Pulls](https://img.shields.io/docker/pulls/clllagob/free2fa4rdgmm.svg?style=flat-square)](https://hub.docker.com/r/clllagob/free2fa4rdgmm)
[![GitHub](https://img.shields.io/badge/GitHub-CLLlAgOB%2Ffree2fardgmm-181717?style=flat-square&logo=github)](https://github.com/CLLlAgOB/free2fardgmm)
[![License: GPL v3+](https://img.shields.io/badge/License-GPLv3%2B-blue.svg?style=flat-square)](LICENSE)

![Free2FA4RDG administration portal](img/1-0en.png)

Free2FA4RDG MM is a free two-factor authentication gateway for RDP
connections through Windows RD Gateway. FreeRADIUS receives authentication
requests from NPS, while users approve sign-ins in Telegram, MAX, or whichever
of the two configured messengers is currently available. A separate HTTPS
portal manages users, messenger IDs, and bypass settings.

`MM` means **multi-messenger**. Internal service and Docker volume names retain
the `free2fa4rdg_*` prefix intentionally. This allows the combined release to
reuse the database, internal CA, and certificates from an existing
Telegram-only deployment.

Key features:

- Telegram and MAX can operate together or independently;
- an outage in one messenger does not block the other one;
- polling reconnects automatically after a temporary API failure;
- the first valid decision from either messenger resolves the request;
- in-place migration from `free2fa4rdg` preserves users and admin credentials;
- HTTPS administration portal, internal TLS, optional RADIUS cache, and
  controlled migration modes;
- production Compose with published images and a development Compose for
  local builds.

## How it works

1. A user connects to RDP through RD Gateway.
2. RD Gateway delegates authentication to Windows NPS.
3. NPS sends a RADIUS request to Free2FA4RDG MM.
4. The user receives approval buttons in the configured Telegram/MAX apps.
5. After approval, FreeRADIUS returns `Access-Accept`.

## Requirements

- Windows Server with RD Gateway and Network Policy Server;
- an x86_64 Linux server with Docker Engine and Docker Compose v2;
- connectivity from NPS to the Linux server on `1812/udp`;
- administrator access to the portal on `443/tcp`;
- outbound API access to Telegram and/or MAX;
- access to Docker Hub during installation and upgrades.

## Architecture

```text
RDP/RDG/NAS
    │ RADIUS, UDP 1812
    ▼
FreeRADIUS ── HTTPS /authorize, /authenticate ──► 2FA API
                                                      │
                                      Telegram polling│MAX polling
                                                      ▼
                                                    user

browser ── HTTPS 443 ──► nginx/static UI ── HTTPS /api/* ──► Admin API
                                                                  │
                              2FA API ───── /opt/db/users.db ──────┘

Setup container ──► internal CA and TLS certificates in Docker volumes
```

The Compose stack contains five services:

| Service | Purpose | Exposure |
| --- | --- | --- |
| `free2fa4rdg_setup` | Creates the internal root CA and service certificates, then exits | Internal volumes/network only |
| `free2fa4rdg_admin_html` | Static administration portal and nginx reverse proxy | Host `443/tcp` |
| `free2fa4rdg_admin_api` | Admin authentication and user CRUD | Internal HTTPS `8000` |
| `free2fa4rdg_api` | RADIUS REST API plus Telegram/MAX bots | Internal HTTPS `5000` |
| `free2fa4rdg_freeradius` | RADIUS server and optional successful-2FA cache | Host `1812/udp` |

The two API services share the `free2fa4rdg_db` volume containing
`/opt/db/users.db`. Running multiple replicas of the 2FA API is currently not
supported because pending challenges and part of the bot state are stored in
the process memory.

## Repository layout

```text
docker-compose/                 production Compose and safe .env.example
docker/dev/                     local-build development Compose
docker/free2fa4rdg_setup/       internal CA and certificate generation
docker/free2fa4rdg_freeradius/  FreeRADIUS, REST, and cache configuration
docker/free2fa4rdg_api/         main FastAPI service and Telegram/MAX bots
  certs/                        trusted Russian CA chain for the MAX API
docker/free2fa4rdg_admin_api/   administration API
docker/free2fa4rdg_admin_html/  nginx and static JavaScript portal
docker/build*.sh                Docker Hub build and publishing scripts
img/                            portal and NPS screenshots
tests/                          installer and migration shell regressions
```

Important implementation locations:

- 2FA flow: `docker/free2fa4rdg_api/files/app/main.py`;
- 2FA configuration: `docker/free2fa4rdg_api/files/app/config.py`;
- bot messages: `ru_ru.py` and `en_en.py` next to `main.py`;
- users and admin authentication: `docker/free2fa4rdg_admin_api/adminapi.py`;
- browser UI: `docker/free2fa4rdg_admin_html/files/`;
- RADIUS flow: `docker/free2fa4rdg_freeradius/default`, `rest`, and `start.sh`;
- certificates: `docker/free2fa4rdg_setup/generate-certs.sh`.

## Installation

The interactive installer is the recommended method. It installs missing
Docker/Compose packages, creates a mode-`0600` `.env`, generates independent
random secrets, and lets you enable Telegram, MAX, or both:

```bash
sudo mkdir -p /opt/2fa
cd /opt/2fa
sudo curl -fsSLo install.sh \
  https://raw.githubusercontent.com/CLLlAgOB/free2fardgmm/main/install.sh
sudo chmod 700 install.sh
sudo ./install.sh
```

Real `.env` files are deliberately excluded from the repository. The
[`docker-compose/.env.example`](docker-compose/.env.example) and
[`docker/dev/.env.example`](docker/dev/.env.example) files contain placeholders
only.

For local development:

```bash
cp docker/dev/.env.example docker/dev/.env
# Configure bot tokens and replace every generate-... placeholder.
docker compose --env-file docker/dev/.env -f docker/dev/docker-compose.yml \
  up -d --build
```

## Upgrading an existing installation

Run the new installer from the existing deployment directory containing its
`.env` and `docker-compose.yml`:

```bash
cd /opt/2fa
sudo curl -fsSLo install.sh \
  https://raw.githubusercontent.com/CLLlAgOB/free2fardgmm/main/install.sh
sudo chmod 700 install.sh
sudo ./install.sh
```

Select **Upgrade in place** in the terminal UI. The installer will:

- back up `.env` and the existing Compose file;
- create an `upgrade-report-*.txt` without secret values;
- audit missing or invalid settings and offer automatic, per-item, or
  report-only repair;
- verify all required services, volumes, and per-service environment mappings;
- detect and preserve the old Compose project name so the existing database
  volume remains attached;
- retain the Telegram token, proxy, RADIUS secret, admin signing key, cache,
  and access-mode settings;
- add missing internal API keys, reset secrets, MAX settings, and safe defaults;
- preserve the current messenger selection or let you choose Telegram, MAX,
  or both;
- warn before keeping a short legacy RADIUS secret, because replacing it also
  requires an update in Windows NPS;
- install the supported Compose file or keep the customized file and report
  every compatibility problem.

For an offline upgrade, provide a local Compose file:

```bash
sudo COMPOSE_SOURCE_FILE=/absolute/path/docker-compose.yml ./install.sh
```

The detailed migration procedure, backup commands, and Telegram-only/MAX-only
transition scenarios are documented in
[MIGRATION_FROM_2FARDG.md](MIGRATION_FROM_2FARDG.md) (Russian).

After the upgrade:

```bash
docker compose pull
docker compose up -d --force-recreate
docker compose ps
```

Never use `docker compose down -v` during a normal update. User records, the
admin password, internal CA, and service certificates live in Docker volumes.
The ordinary `down` command preserves them; `down -v` deletes them.

Useful commands:

```bash
docker compose ps
docker compose logs -f
docker compose down
docker compose config --quiet
```

## First start

1. Open `https://<ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML>/`.
2. For a new database, sign in as `admin` / `admin`.
3. Change the default password before managing users.
4. Download `/certs/ca.crt` and trust it on the administrator workstation.
5. Configure the RADIUS client with the server address and
   `RADIUS_CLIENT_SECRET`.
6. Ask each user to send `/start` to the required bot and bind the returned
   numeric ID to `domain\username` in the portal.

The portal hostname must be present in its certificate SAN. Configure it with
`ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML`. When that value changes, the setup
service reissues the portal certificate.

## Windows NPS configuration

![RADIUS server group](img/1-1.png)

1. Create a group under `Remote RADIUS Server Groups`, for example
   `free2fa4rdg`.
2. Add the Linux server IP address.
3. Use the same shared secret stored as `RADIUS_CLIENT_SECRET` in `.env`.
4. Set the response timeout to at least `FREE2FA_TIMEOUT + 5` seconds.

![RADIUS server settings](img/1-23.png)

In `Connection Request Policies`, open the RD Gateway policy and forward its
requests to the newly created group:

![RD Gateway policy](img/1-4.png)

At the firewall, allow `1812/udp` only from trusted NPS/RADIUS clients. Change
`RADIUS_CLIENT_SECRET` on the Linux host and in NPS at the same time.

## User model and authentication flow

The `users` table contains:

```sql
domain_and_username TEXT PRIMARY KEY,
telegram_id         INTEGER,
max_id              INTEGER,
is_bypass           BOOLEAN NOT NULL DEFAULT FALSE
```

Usernames are normalized to lowercase by both the Admin API and the RADIUS
authentication API.

| Value | Behavior |
| --- | --- |
| Positive `telegram_id` or `max_id` | Send a request to that messenger |
| Both IDs are `0` | Registered user without a messenger binding |
| Any negative ID | Hard deny, including when bypass modes are enabled |
| `is_bypass = true` | Allow the user without a push request |

A normal request has two stages:

1. FreeRADIUS calls `POST /authorize`. The API validates the user, starts
   independent messenger deliveries, and immediately responds to FreeRADIUS.
   A network timeout in one messenger cannot delay the other messenger or the
   `/authorize` response.
2. FreeRADIUS calls `POST /authenticate`. The API waits up to
   `FREE2FA_TIMEOUT`; the first Telegram or MAX decision wins. A decision made
   before `/authenticate` starts remains available for the whole challenge.
3. On approval, FreeRADIUS returns `Access-Accept`. When
   `FREE2FA_CACHE_ENABLED` is enabled, successful 2FA can be cached for
   `FREE2FA_CACHE_TTL`.

The installer generates `FREE2FA_API_KEY` in advance and passes the same value
to FreeRADIUS and the 2FA API. The service never accepts a first key observed
over the network.

## HTTP API

Main internal API on HTTPS `5000`:

- `POST /authorize` — user validation and push dispatch;
- `POST /authenticate` — wait for the user's decision;
- `GET /health` — health check.

Admin API on internal HTTPS `8000`, exposed through nginx as `/api/*`:

- `POST /auth/admin` — obtain a 30-minute JWT;
- `GET|POST /users/` — list or create users;
- `GET|PUT|DELETE /users/{username}` — read, update, or delete a user;
- `GET /verify-token` — validate a JWT;
- `POST /change-password` — change the admin password;
- `POST /reset-password` — reset the password using the independent
  `ADMIN_RESET_SECRET` when enabled;
- `GET /reset-password-enabled` and `GET /health` — service checks.

New admin passwords must contain at least eight characters and characters from
at least three of these groups: lowercase, uppercase, digits, and special
characters.

## Environment variables

### Certificates and administration

| Variable | Purpose |
| --- | --- |
| `CA_EXPIRY_DAYS` | Internal root CA lifetime |
| `SERVICE_CERT_EXPIRY_DAYS` | Service certificate lifetime; recommended `397` |
| `ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML` | Additional DNS SAN for the portal certificate |
| `ADMIN_SECRET_KEY` | Required JWT signing secret |
| `ADMIN_RESET_SECRET` | Independent password-reset secret, at least 32 characters |
| `RESET_PASSWORD` | Enable password reset by reset secret |

### 2FA API and bots

| Variable | Purpose/default |
| --- | --- |
| `FREE2FA_LANG` | Bot language: `ru` or `en` |
| `FREE2FA_TELEGRAM_BOT_TOKEN` | Telegram token; `none` disables Telegram |
| `FREE2FA_TELEGRAM_BOT_PROXY` | Optional HTTP/SOCKS proxy for Telegram |
| `FREE2FA_MAX_BOT_TOKEN` | MAX token; an empty value disables MAX |
| `FREE2FA_MAX_API` | MAX base URL, default `https://platform-api2.max.ru` |
| `FREE2FA_HTTP_TIMEOUT` | Messenger HTTP timeout, default `10` seconds |
| `FREE2FA_API_KEY` | Shared internal API key, at least 32 characters |
| `FREE2FA_TIMEOUT` | Time allowed for a 2FA decision, default `20` seconds |
| `FREE2FA_AUTO_REG_ENABLED` | Temporary migration/onboarding mode |
| `FREE2FA_BYPASS_ENABLED` | Allow zero-ID users without a push |
| `ALLOW_API_FAILURE_PASS` | Allow only when every attempted messenger delivery fails |
| `FREE2FA_UNSAFE_MODE_ACK` | Required acknowledgement for fail-open modes |

### FreeRADIUS

| Variable | Purpose/default |
| --- | --- |
| `RADIUS_CLIENT_SECRET` | RADIUS shared secret, at least 16 characters |
| `REQUIRE_MESSAGE_AUTHENTICATOR` | Require Message-Authenticator, default `true` |
| `RADIUS_START_SERVERS` | Initial worker count, default `5` |
| `RADIUS_MAX_SERVERS` | Maximum worker count, default `32` |
| `RADIUS_MIN_SPARE_SERVERS` | Minimum spare workers, default `3` |
| `RADIUS_MAX_SPARE_SERVERS` | Maximum spare workers, default `10` |
| `FREE2FA_CACHE_ENABLED` | Enable successful-2FA cache, default `true` |
| `FREE2FA_CACHE_TTL` | Cache lifetime, default `32400` seconds |
| `FREE2FA_DEBUG_ENABLED` | Run FreeRADIUS in debug mode |

Enabling `AUTO_REG`, `BYPASS`, or `ALLOW_API_FAILURE_PASS` weakens fail-closed
behavior. The service refuses to start with these options unless
`FREE2FA_UNSAFE_MODE_ACK=true` explicitly acknowledges the risk.

## MAX API trust chain

MAX uses `https://platform-api2.max.ru`. The `free2fa4rdg_api` image includes
the required Russian root and issuing CA certificates under
`/usr/share/ca-certificates`. The container updates its system CA bundle
without changing the host trust store.

The published `clllagob/free2fa4rdgmm:api_latest` image contains this chain.
For a local source build:

```bash
docker compose --env-file docker/dev/.env -f docker/dev/docker-compose.yml \
  up -d --build --force-recreate free2fa4rdg_api
```

## Security notes and limitations

- Keep MAX disabled by leaving `FREE2FA_MAX_BOT_TOKEN` empty when it is not
  required.
- Restrict `1812/udp` with a firewall. The bundled FreeRADIUS client definition
  accepts a broad address range and relies on the shared secret and network
  boundary.
- `ALLOW_API_FAILURE_PASS` applies only when delivery failed in every
  messenger available to that user. It is not a general bypass for an
  unavailable 2FA service.
- Telegram and MAX polling run under independent reconnect loops.
- Pending decisions live in one API process. Do not scale the API horizontally
  without implementing shared challenge state.
- The initial and reset admin credentials are `admin` / `admin`, but that
  session can only change the password until the default is replaced.
- Base images are pinned by digest and should be updated deliberately after
  vulnerability review and regression testing.

Review the security notes above before production deployment.

## Validation

Run at least these checks before publishing images:

```bash
python3 -c 'import ast, pathlib; [ast.parse(p.read_text(), filename=str(p)) for p in pathlib.Path("docker").rglob("*.py")]'

for file in docker/*.sh docker/*/*.sh tests/*.sh; do
  bash -n "$file" || exit 1
done

for test_file in tests/test_*.sh; do
  bash "$test_file" || exit 1
done

docker compose --env-file docker/dev/.env \
  -f docker/dev/docker-compose.yml config --quiet
docker compose --env-file docker-compose/.env \
  -f docker-compose/docker-compose.yml config --quiet
```

API regression tests with the image dependencies:

```bash
docker build -t free2fa4rdg-api:test docker/free2fa4rdg_api
docker run --rm --entrypoint python \
  -v "$PWD/docker/free2fa4rdg_api/files/app:/app:ro" \
  -v "$PWD/docker/free2fa4rdg_api/tests:/tests:ro" \
  -w /app free2fa4rdg-api:test \
  -m unittest discover -s /tests -v
```

After automated checks, validate portal login, user CRUD, and a complete
RADIUS challenge with the real configured bots.

## Rollback to a previous version

If you need to temporarily return to a previously published version after an
upgrade, set the required archive tag in `.env`:

```dotenv
FREE2FA_IMAGE_VERSION=0.2
```

Then apply the change:

```bash
docker compose pull
docker compose up -d --force-recreate
```

To return to the current release, set:

```dotenv
FREE2FA_IMAGE_VERSION=latest
```

and run the same commands again:

```bash
docker compose pull
docker compose up -d --force-recreate
```

Docker volumes are not removed during this rollback. User records, the admin
password, the internal CA, and service certificates are preserved unless you
run `docker compose down -v`.

## License

Free2FA4RDG MM is distributed under the
[GNU General Public License version 3 or later](LICENSE).
