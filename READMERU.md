# Free2FA4RDG MM: двухфакторная аутентификация Telegram + MAX для RD Gateway

[**English**](README.md) | **Русский**

[![Docker Pulls](https://img.shields.io/docker/pulls/clllagob/free2fa4rdgmm.svg?style=flat-square)](https://hub.docker.com/r/clllagob/free2fa4rdgmm)
[![GitHub](https://img.shields.io/badge/GitHub-CLLlAgOB%2Ffree2fardgmm-181717?style=flat-square&logo=github)](https://github.com/CLLlAgOB/free2fardgmm)
[![License: GPL v3+](https://img.shields.io/badge/License-GPLv3%2B-blue.svg?style=flat-square)](LICENSE)

![Панель Free2FA4RDG](img/1-0.png)

Free2FA4RDG MM — бесплатный 2FA-шлюз для подключений RDP через Windows RD
Gateway. FreeRADIUS принимает запрос от NPS, а пользователь подтверждает вход
в Telegram, MAX или любом из двух работающих мессенджеров. Пользователями,
привязками и bypass управляет отдельная HTTPS-панель.

`MM` означает **multi-messenger**. Внутренние имена сервисов и Docker volumes
`free2fa4rdg_*` сохранены намеренно: благодаря этому новая версия может
подключить базу, CA и сертификаты существующей Telegram-only установки.

Основные возможности:

- Telegram и MAX могут работать одновременно или по отдельности;
- отказ одного API не блокирует второй канал, polling восстанавливается
  автоматически;
- первое подтверждение из доступных каналов завершает запрос;
- безопасное обновление с `free2fa4rdg` без потери пользователей и пароля;
- веб-панель, внутренний TLS, RADIUS cache и управляемые режимы миграции;
- Docker Compose для готовых образов и отдельный dev Compose для сборки исходников.

## Как это работает

1. Пользователь подключается к RDP через RD Gateway.
2. RD Gateway передаёт проверку в Windows NPS.
3. NPS отправляет RADIUS-запрос на Free2FA4RDG MM.
4. Пользователь получает кнопки подтверждения в настроенных Telegram/MAX.
5. После подтверждения FreeRADIUS возвращает `Access-Accept`.

## Требования

- Windows Server с RD Gateway и Network Policy Server;
- Linux x86_64 с Docker Engine и Docker Compose v2;
- доступ с NPS к Linux-серверу по `1812/udp`;
- доступ администратора к панели по `443/tcp`;
- исходящий доступ контейнера API к Telegram и/или MAX, а также к Docker Hub
  при установке и обновлении.

## Архитектура

```text
RDP/RDG/NAS
    │ RADIUS, UDP 1812
    ▼
FreeRADIUS ── HTTPS /authorize, /authenticate ──► 2FA API
                                                      │
                                      Telegram polling│MAX polling
                                                      ▼
                                               пользователь

браузер ── HTTPS 443 ──► nginx/static UI ── HTTPS /api/* ──► Admin API
                                                                  │
                              2FA API ───── /opt/db/users.db ──────┘

Setup container ──► внутренняя CA и TLS-сертификаты в Docker volumes
```

В compose определены пять сервисов:

| Сервис | Роль | Доступ |
| --- | --- | --- |
| `free2fa4rdg_setup` | Создаёт корневую CA и сертификаты сервисов, затем завершается | Только внутренние volumes/network |
| `free2fa4rdg_admin_html` | Статическая админка и nginx reverse proxy | `443/tcp` хоста |
| `free2fa4rdg_admin_api` | JWT-аутентификация администратора и CRUD пользователей | Внутренний HTTPS `8000` |
| `free2fa4rdg_api` | RADIUS REST API и Telegram/MAX-боты | Внутренний HTTPS `5000` |
| `free2fa4rdg_freeradius` | RADIUS-сервер и опциональный кэш успешной 2FA | `1812/udp` хоста |

`free2fa4rdg_api` и `free2fa4rdg_admin_api` совместно используют volume
`free2fa4rdg_db` с файлом `/opt/db/users.db`. Масштабирование API на несколько
реплик сейчас небезопасно: ожидающие подтверждения и часть состояния ботов
хранятся в памяти процесса.

## Структура репозитория

```text
docker-compose/                 production Compose и безопасный .env.example
docker/dev/                     Compose со сборкой локальных Dockerfile
docker/free2fa4rdg_setup/       генерация внутренней CA и сертификатов
docker/free2fa4rdg_freeradius/  конфигурация FreeRADIUS, REST и 2FA cache
docker/free2fa4rdg_api/         основной FastAPI + Telegram/MAX
  certs/                        доверенная цепочка Минцифры для MAX API
docker/free2fa4rdg_admin_api/   административный FastAPI
docker/free2fa4rdg_admin_html/  nginx и статический JavaScript UI
docker/build*.sh                сборка/публикация образов в Docker Hub
img/                            скриншоты интерфейса и настройки NPS
tests/                          shell-регрессии установки и обновления
```

Основные точки изменения:

- логика 2FA: `docker/free2fa4rdg_api/files/app/main.py`;
- переменные основного API: `docker/free2fa4rdg_api/files/app/config.py`;
- тексты ботов: `ru_ru.py` и `en_en.py` рядом с `main.py`;
- пользователи и вход администратора: `docker/free2fa4rdg_admin_api/adminapi.py`;
- браузерный UI: `docker/free2fa4rdg_admin_html/files/`;
- RADIUS flow: `docker/free2fa4rdg_freeradius/default`, `rest` и `start.sh`;
- сертификаты: `docker/free2fa4rdg_setup/generate-certs.sh`.

## Установка

Рекомендуемый способ — интерактивный установщик. Он устанавливает недостающие
Docker/Compose, создаёт `.env` с правами `0600`, генерирует независимые ключи и
предлагает выбрать Telegram, MAX либо оба канала:

```bash
sudo mkdir -p /opt/2fa
cd /opt/2fa
sudo curl -fsSLo install.sh \
  https://raw.githubusercontent.com/CLLlAgOB/free2fardgmm/main/install.sh
sudo chmod 700 install.sh
sudo ./install.sh
```

Реальные `.env` намеренно не публикуются. Файлы
[`docker-compose/.env.example`](docker-compose/.env.example) и
[`docker/dev/.env.example`](docker/dev/.env.example) содержат только шаблонные
значения.

Для локальной разработки:

```bash
cp docker/dev/.env.example docker/dev/.env
# заполнить токены и заменить все значения generate-...
docker compose --env-file docker/dev/.env -f docker/dev/docker-compose.yml \
  up -d --build
```

## Обновление предыдущей версии

Запускать новый `install.sh` нужно из существующего каталога установки, где
уже лежат `.env` и `docker-compose.yml`:

```bash
cd /opt/2fa
sudo curl -fsSLo install.sh \
  https://raw.githubusercontent.com/CLLlAgOB/free2fardgmm/main/install.sh
sudo chmod 700 install.sh
sudo ./install.sh
```

В графическом терминальном меню выбрать **Upgrade in place**. Установщик:

- создаст резервные копии `.env.backup-YYYYMMDD-HHMMSS` и существующего
  `docker-compose.yml`;
- создаст `upgrade-report-YYYYMMDD-HHMMSS.txt` без значений секретов;
- проверит отсутствующие и некорректные настройки `.env` и предложит
  исправить все, спрашивать по одному либо ничего не менять;
- проверит наличие обязательных сервисов/volumes и проброс каждой переменной
  в правильный Compose-сервис;
- определит прежнее имя Compose-проекта, запишет его в
  `COMPOSE_PROJECT_NAME` и проверит наличие volume с БД;
- сохранит Telegram token, RADIUS secret, `ADMIN_SECRET_KEY`, настройки кэша
  и режимов доступа;
- сохранит `FREE2FA_TELEGRAM_BOT_PROXY`, поддерживавшийся старой версией;
- добавит отсутствующие `FREE2FA_API_KEY`, `ADMIN_RESET_SECRET`, MAX-настройки
  и остальные новые параметры;
- предложит оставить текущий набор мессенджеров либо выбрать Telegram, MAX
  или оба;
- предложит временно сохранить короткий legacy RADIUS secret либо заменить
  его (при замене тот же secret нужно указать в Windows NPS);
- предложит заменить Compose поддерживаемым файлом с резервной копией либо
  сохранить старый и оставить точный список проблем в отчёте.

Для офлайн-обновления можно передать локальный Compose:

```bash
sudo COMPOSE_SOURCE_FILE=/полный/путь/docker-compose.yml ./install.sh
```

Операции Docker имеют таймаут 15–30 секунд, загрузка — 60 секунд. Текущий шаг
показывается в TUI, а журнал без значений секретов записывается в
`/tmp/free2fa4rdg-install-*.log`. Подробный compatibility report открывается
только после отдельного подтверждения; в нём для выхода нужно нажать
`Tab`, затем `Enter`.

Режим **Report only** действительно ничего не добавляет и не исправляет в
`.env`, кроме фиксации выбранного `COMPOSE_PROJECT_NAME`, необходимого для
повторного подключения старых volumes. Пропущенная обязательная настройка
может не позволить сервису запуститься; это осознанный режим диагностики, а не
подтверждение совместимости.

Подробная процедура, резервное копирование и варианты Telegram-only/MAX-only
описаны в [MIGRATION_FROM_2FARDG.md](MIGRATION_FROM_2FARDG.md).

После завершения:

```bash
docker compose pull
docker compose up -d --force-recreate
```

Не использовать `down -v`: БД пользователей, пароль администратора и CA
находятся в Docker volumes и сохраняются при обычном обновлении. Существующая
учётная запись администратора и изменённый пароль также сохраняются.

Полезные команды:

```bash
# Состояние и логи
docker compose ps
docker compose logs -f

# Остановить, сохранив БД, CA и сертификаты
docker compose down

# Проверить итоговую конфигурацию compose
docker compose config --quiet
```

Не добавлять `down -v`, если не требуется намеренно удалить пользователей, пароль администратора, CA и все сертификаты.

После запуска:

1. Открыть `https://<ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML>/`.
2. Для новой БД войти как `admin` / `admin`. Сервер выдаст ограниченный
   токен: до смены пароля операции с пользователями недоступны.
3. Скачать корневой сертификат по `/certs/ca.crt` и установить его в доверенные на администраторской машине.
4. Настроить RADIUS-клиента на `<host>:1812/udp` с секретом `RADIUS_CLIENT_SECRET`.
5. Пользователь отправляет `/start` нужному боту, получает числовой ID и передаёт его администратору для привязки к `domain\username`.

Имя, по которому открывается админка, должно присутствовать в SAN сертификата.
Оно задаётся через `ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML`. При изменении SAN
сертификат админки автоматически перевыпускается; сертификаты API этот
дополнительный SAN не получают.

## Настройка Windows NPS

![Группа RADIUS-серверов](img/1-1.png)

1. В NPS создайте группу в `Remote RADIUS Server Groups`, например
   `free2fa4rdg`.
2. Добавьте IP-адрес Linux-сервера и укажите тот же shared secret, который
   хранится в `.env` как `RADIUS_CLIENT_SECRET`.
3. Установите таймаут ответа не меньше `FREE2FA_TIMEOUT + 5` секунд.

![Параметры RADIUS-сервера](img/1-23.png)

В `Connection Request Policies` откройте политику RD Gateway и выберите
перенаправление запросов в созданную группу:

![Политика RD Gateway](img/1-4.png)

Сетевой экран должен разрешать `1812/udp` только от доверенных NPS/RADIUS
клиентов. Значение `RADIUS_CLIENT_SECRET` необходимо менять одновременно на
Linux-сервере и в NPS.

## Модель пользователей и 2FA flow

Таблица `users`:

```sql
domain_and_username TEXT PRIMARY KEY,
telegram_id         INTEGER,
max_id              INTEGER,
is_bypass           BOOLEAN NOT NULL DEFAULT FALSE
```

Имена приводятся к нижнему регистру при добавлении/изменении через Admin API и при RADIUS-аутентификации.

Смысл полей:

| Значение | Поведение |
| --- | --- |
| Положительный `telegram_id`/`max_id` | Отправить push в соответствующий мессенджер |
| Оба ID равны `0` | Пользователь зарегистрирован, но мессенджер не привязан |
| Любой ID отрицательный | Жёсткий запрет, даже если включён bypass |
| `is_bypass = true` | Разрешить вход без push |

Обычный запрос проходит в две стадии:

1. FreeRADIUS вызывает `POST /authorize`. API проверяет пользователя, запускает независимую отправку push во все настроенные и включённые мессенджеры и сразу отвечает FreeRADIUS. Сетевой таймаут одного канала (например, недоступный MAX) не задерживает другой канал и сам `/authorize`.
2. FreeRADIUS вызывает `POST /authenticate`. API ждёт решение до `FREE2FA_TIMEOUT`; первое решение из Telegram или MAX побеждает. Решение, принятое до начала `/authenticate`, сохраняется на всё окно аутентификации и не теряется.
3. При разрешении FreeRADIUS возвращает `Access-Accept`. Если включён `FREE2FA_CACHE_ENABLED`, результат кэшируется по ключу `User-Name|MS-Machine-Name` на `FREE2FA_CACHE_TTL` секунд. При отсутствии `MS-Machine-Name` чтение и запись кэша пропускаются.

Внутренний `client_key` заранее генерируется установщиком как
`FREE2FA_API_KEY` и передаётся FreeRADIUS и 2FA API. API сравнивает его
константным по времени способом; регистрация первого ключа по сети не
используется.

## HTTP API

Основной API, внутренний HTTPS `5000`:

- `POST /authorize` — предварительная проверка и отправка push;
- `POST /authenticate` — ожидание решения пользователя;
- `GET /health` — health check.

Admin API, внутренний HTTPS `8000`, снаружи доступен через nginx как `/api/*`:

- `POST /auth/admin` — получить JWT на 30 минут;
- `GET|POST /users/` — список/создание пользователей;
- `GET|PUT|DELETE /users/{username}` — чтение/изменение/удаление;
- `GET /verify-token` — проверка JWT;
- `POST /change-password` — смена пароля;
- `POST /reset-password` — сброс пароля в `admin` по отдельному
  `ADMIN_RESET_SECRET`, если разрешён; старые JWT отзываются;
- `GET /reset-password-enabled` и `GET /health` — служебные проверки.

Новый пароль администратора должен содержать минимум 8 символов и символы
минимум из трёх групп: строчные буквы, заглавные буквы, цифры, специальные
символы. Портал показывает конкретную причину отказа: неверный текущий пароль,
несовпадение, недостаточная длина, распространённый или слабый пароль.

## Переменные окружения

### Сертификаты и админка

| Переменная | Назначение |
| --- | --- |
| `CA_EXPIRY_DAYS` | Срок корневого CA; default `5475` дней |
| `SERVICE_CERT_EXPIRY_DAYS` | Срок сервисных сертификатов; рекомендуемый default `397` дней |
| `ADDITIONAL_DNS_NAME_FOR_ADMIN_HTML` | Дополнительный DNS SAN только для сертификата админки |
| `ADMIN_SECRET_KEY` | Обязательный секрет подписи JWT |
| `ADMIN_RESET_SECRET` | Отдельный секрет сброса пароля, не менее 32 символов |
| `RESET_PASSWORD` | Включить публичный endpoint сброса пароля по secret key |

При миграции `SERVICE_CERT_EXPIRY_DAYS` автоматически ограничивается значением
`CA_EXPIRY_DAYS`. Поэтому legacy CA на 365 дней получает сервисные сертификаты
на 365 дней; 397 используется для новых установок с более долгим CA.

### 2FA API и боты

| Переменная | Назначение / default |
| --- | --- |
| `FREE2FA_TELEGRAM_BOT_TOKEN` | Telegram token; `none` отключает Telegram |
| `FREE2FA_TELEGRAM_BOT_PROXY` | Необязательный HTTP/SOCKS proxy Telegram; сохраняется при миграции старой версии |
| `FREE2FA_TELEGRAM_BOT_LANGUAGE` | `ru` или `en`; legacy-имя переменной языка |
| `FREE2FA_LANG` | Предпочтительная переменная языка; `ru` или `en` |
| `FREE2FA_API_KEY` | Общий внутренний ключ FreeRADIUS и 2FA API, не менее 32 символов |
| `FREE2FA_MAX_BOT_TOKEN` | MAX token; отсутствующее/пустое значение отключает MAX |
| `FREE2FA_MAX_API` | Base URL MAX API, default `https://platform-api2.max.ru` |
| `FREE2FA_HTTP_TIMEOUT` | Таймаут HTTP-запросов к MAX, default `10` |
| `FREE2FA_TIMEOUT` | Время ожидания решения 2FA, default `20` секунд |
| `FREE2FA_AUTO_REG_ENABLED` | Миграционный режим: разрешать неизвестных и пользователей без ID в любом включённом мессенджере; неизвестные создаются как `0/0` |
| `FREE2FA_BYPASS_ENABLED` | Разрешать `0/0` без push на стадии `/authenticate`; см. ограничения ниже |
| `ALLOW_API_FAILURE_PASS` | Разрешить вход, если отправка push в бот завершилась исключением |
| `FREE2FA_UNSAFE_MODE_ACK` | Явное подтверждение запуска с AUTO_REG, BYPASS или fail-open |

`FREE2FA_MAX_WEBHOOK_PATH`, `FREE2FA_MAX_WEBHOOK_SECRET` и `FREE2FA_MAX_MESSAGE_LENGTH` объявлены в конфигурации, но текущим кодом не используются. Оба бота работают через long polling, webhook endpoint отсутствует.

### FreeRADIUS

| Переменная | Назначение / default |
| --- | --- |
| `RADIUS_CLIENT_SECRET` | Обязательный shared secret RADIUS-клиента, не менее 16 символов |
| `REQUIRE_MESSAGE_AUTHENTICATOR` | Значение `require_message_authenticator` и `limit_proxy_state`, default `true` |
| `RADIUS_START_SERVERS` | Начальное число workers, default `5` |
| `RADIUS_MAX_SERVERS` | Максимум workers, default `32` |
| `RADIUS_MIN_SPARE_SERVERS` | Минимум свободных workers, default `3` |
| `RADIUS_MAX_SPARE_SERVERS` | Максимум свободных workers, default `10` |
| `FREE2FA_CACHE_ENABLED` | Включить in-memory RADIUS cache, compose default `true` |
| `FREE2FA_CACHE_TTL` | TTL успешной 2FA, compose default `32400` секунд (9 часов) |
| `FREE2FA_DEBUG_ENABLED` | Запустить FreeRADIUS с `-X` |

## Переход MAX API на новый домен

Проект переведён на `https://platform-api2.max.ru`:

- новый адрес является default в Python и в обоих compose-файлах;
- адрес явно устанавливается и для `MaxBot`, потому что SDK `maxapi` имеет собственный старый default;
- в образ `free2fa4rdg_api` добавлены корневой и актуальный выпускающий сертификаты Минцифры; они лежат в `/usr/share/ca-certificates`, поэтому compose volume с внутренней CA их не скрывает;
- `update-ca-certificates` собирает системный bundle, а `SSL_CERT_FILE` и `REQUESTS_CA_BUNDLE` направляют Python-клиенты на него.

Сертификаты устанавливаются только внутрь контейнера 2FA API, хостовая система не изменяется. Источники и контрольные данные на 24 июня 2026 года:

| Файл | Источник | SHA-256 fingerprint сертификата | Срок действия |
| --- | --- | --- | --- |
| `russian_trusted_root_ca.crt` | [Госуслуги](https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt) | `D2:6D:2D:02:31:B7:C3:9F:92:CC:73:85:12:BA:54:10:35:19:E4:40:5D:68:B5:BD:70:3E:97:88:CA:8E:CF:31` | до 27.02.2032 |
| `russian_trusted_sub_ca_rsa2024.crt` | [AIA Минцифры](http://nuc-cdp.digital.gov.ru/cdp/subca_ssl_rsa2024.crt) | `21:55:78:50:36:C9:00:DB:B5:F1:BB:2A:15:69:C8:0C:55:59:5B:D6:BF:94:86:7A:29:BB:DD:BC:7D:88:A3:F2` | до 19.07.2029 |

Чтобы включить MAX, добавить токен в используемый `.env`:

```dotenv
FREE2FA_MAX_BOT_TOKEN=<token бота MAX>
# Необязательно: это значение уже используется по умолчанию
FREE2FA_MAX_API=https://platform-api2.max.ru
```

Готовый образ `clllagob/free2fa4rdgmm:api_latest` уже содержит эту цепочку.
При разработке локальный API-образ нужно пересобрать:

```bash
# Локальный/dev compose
docker compose --env-file docker/dev/.env -f docker/dev/docker-compose.yml \
  up -d --build --force-recreate free2fa4rdg_api

# Production-тег при самостоятельной публикации
docker build -t clllagob/free2fa4rdgmm:api_latest docker/free2fa4rdg_api
docker compose --env-file docker-compose/.env -f docker-compose/docker-compose.yml \
  up -d --no-deps --force-recreate free2fa4rdg_api
```

Все production-компоненты публикуются в одном Docker Hub repository с тегами
`api_latest`, `admin_api_latest`, `admin_html_latest`, `freeradius_latest` и
`setup_latest`.

## Важные ограничения и технический долг

- MAX остаётся отключённым, пока в `.env` не задан непустой `FREE2FA_MAX_BOT_TOKEN`.
- `RADIUS_CLIENT_IP` присутствует только в dev `.env`, нигде не используется. `clients.conf` сейчас принимает клиентов с `0.0.0.0`; границу доступа должен обеспечивать firewall.
- При `FREE2FA_AUTO_REG_ENABLED=true` неизвестные, `0/0` и пользователи без
  ID в любом включённом мессенджере проходят без push. Это позволяет временно
  отключить Telegram и заполнить MAX ID у старых пользователей. После
  отключения режима пользователь без подходящего ID получает отказ, если для
  него не включён глобальный или индивидуальный bypass.
- `ALLOW_API_FAILURE_PASS` срабатывает только когда доставка не удалась ни в
  один доступный пользователю канал. Он не является общим fail-open при
  недоступности самого 2FA API.
- Polling Telegram и MAX работает под отдельными supervisor-циклами: после
  временной сетевой ошибки каждый канал переподключается независимо с паузой
  5 секунд. Следующие исходящие запросы также не требуют перезапуска сервиса.
- Решения и pending-запросы живут в памяти одного процесса API. Старые
  callback-сообщения отклоняются, но полноценный RADIUS `State`/challenge ID
  пока не реализован.
- Начальные и reset-учётные данные администратора — `admin/admin`, но такой
  вход может только сменить пароль. Reset требует отдельный секрет.
- Базовые образы закреплены digest. Их digest нужно регулярно и осознанно
  обновлять после CVE-проверки и полного прогона тестов.
- Миграция SQLite выполняется при старте обоих API через `ALTER TABLE` и
  нормализацию `NULL`; регрессионные тесты проверяют сохранение legacy users,
  административный bootstrap и режимы Telegram-only/MAX-only. Полноценного
  end-to-end CI с настоящими NPS и ботами пока нет.

## Быстрая проверка после изменений

Минимум перед сборкой:

```bash
# Синтаксис Python без создания pyc
python3 -c 'import ast, pathlib; [ast.parse(p.read_text(), filename=str(p)) for p in pathlib.Path("docker").rglob("*.py")]'

# Синтаксис shell
for f in docker/*.sh docker/*/*.sh; do bash -n "$f" || exit 1; done
bash -n install.sh tests/test_install_migration.sh \
  tests/test_install_unknown_version_audit.sh
bash tests/test_install_migration.sh
bash tests/test_install_unknown_version_audit.sh

# Валидность compose (не публиковать вывод: он содержит подставленные секреты)
docker compose --env-file docker/dev/.env -f docker/dev/docker-compose.yml config --quiet
docker compose --env-file docker-compose/.env -f docker-compose/docker-compose.yml config --quiet

# Регрессионные тесты fallback между Telegram и MAX внутри собранного API-образа
docker build -t free2fa4rdg-api:test docker/free2fa4rdg_api
docker run --rm --entrypoint python \
  -v "$PWD/docker/free2fa4rdg_api/files/app:/app:ro" \
  -v "$PWD/docker/free2fa4rdg_api/tests:/tests:ro" \
  -w /app free2fa4rdg-api:test \
  -m unittest discover -s /tests -v

# Регрессионные тесты старого admin DB и пароля запускаются аналогично
# из образа docker/free2fa4rdg_admin_api с каталогом tests, см. команды миграции.
```

Затем собрать dev-стек, проверить `ps`/логи, вход в админку, CRUD пользователя
и полный RADIUS challenge с фактическим ботом.

## Откат на предыдущую версию

Если после обновления нужно временно вернуться на предыдущую опубликованную версию, укажите нужный архивный тег в `.env`:

```dotenv
FREE2FA_IMAGE_VERSION=0.2
```

Затем примените изменение:

```bash
docker compose pull
docker compose up -d --force-recreate
```

Для возврата на актуальную версию снова укажите:

```dotenv
FREE2FA_IMAGE_VERSION=latest
```

и повторите запуск:

```bash
docker compose pull
docker compose up -d --force-recreate
```

Docker volumes при таком откате не удаляются. База пользователей, пароль администратора, CA и сертификаты сохраняются, если не выполнять `docker compose down -v`.

## Лицензия

Проект распространяется на условиях
[GNU General Public License v3 или более поздней версии](LICENSE).
