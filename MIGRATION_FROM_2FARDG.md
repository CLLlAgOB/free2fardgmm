# Миграция с Telegram-only `2fardg`

Поддерживается обновление старой Telegram-only версии `free2fa4rdg` на
объединённую версию Telegram + MAX без очистки пользователей, пароля
администратора и CA.

## Что переносится

- Docker volume `free2fa4rdg_db` с таблицами `users` и `admins`;
- Telegram ID, `is_bypass` и существующий хеш пароля администратора;
- корневой CA и сервисные сертификаты из прежних volumes;
- Telegram token, язык и `FREE2FA_TELEGRAM_BOT_PROXY`;
- RADIUS secret, workers, cache, DNS SAN и режимы доступа.

В таблицу `users` при первом запуске добавляется `max_id` со значением `0` для
старых записей. В `admins` добавляются признаки обязательной смены пароля и
версия токена. Обновление использует явные имена столбцов и не зависит от их
физического порядка в старой SQLite-базе.

Для старых установок с `CA_EXPIRY_DAYS=365` мигратор устанавливает
`SERVICE_CERT_EXPIRY_DAYS=365`, а не новый рекомендуемый default `397`.
Сервисный сертификат не может иметь настроенный срок больше срока CA. Для
новых установок с CA на 3650 дней сохраняется значение 397.

## Перед обновлением

Обновлять нужно в прежнем каталоге установки. Не выполняйте `docker compose
down -v`.

Установщик резервирует `.env` и Compose-файл, но данные volume желательно
скопировать отдельно в окно обслуживания:

```bash
cd /opt/2fa
docker compose stop free2fa4rdg_freeradius free2fa4rdg_api free2fa4rdg_admin_api
docker run --rm \
  -v "$(basename "$PWD")_free2fa4rdg_db:/source:ro" \
  -v "$PWD:/backup" \
  alpine tar -czf /backup/free2fa4rdg-db-before-upgrade.tar.gz -C /source .
```

Если старая установка использовала заданный `COMPOSE_PROJECT_NAME`, подставьте
его вместо `$(basename "$PWD")`. После копирования можно снова запустить старые
сервисы либо сразу продолжить обновление.

## Обновление

1. Скачайте новый `install.sh` в прежний каталог с `.env` и
   `docker-compose.yml`:

   ```bash
   curl -fsSLo install.sh \
     https://raw.githubusercontent.com/CLLlAgOB/free2fardgmm/main/install.sh
   chmod 700 install.sh
   ```
2. Запустите `sudo ./install.sh`.
3. Выберите `Upgrade in place`.
4. Проверьте найденное имя старого Compose-проекта. Установщик проверит volume
   `<project>_free2fa4rdg_db` и сохранит имя в `COMPOSE_PROJECT_NAME`.
5. Выберите политику исправления `.env`:
   - `Repair all` — добавить безопасные defaults и сгенерировать отсутствующие
     внутренние ключи;
   - `Ask before every` — принять или пропустить каждый пункт отдельно;
   - `Report only` — не исправлять найденные пункты.
6. Выберите `Preserve current messenger settings`, если нужно оставить
   работающую Telegram-only конфигурацию.
7. Просмотрите отчёт. Для Compose можно установить поддерживаемый файл либо
   оставить существующий со всеми найденными предупреждениями.
8. Подтвердите только те переходные режимы, которые действительно нужны.
9. Обновите контейнеры:

```bash
docker compose pull
docker compose up -d --force-recreate
docker compose ps
docker compose logs --tail=200 free2fa4rdg_api free2fa4rdg_admin_api
```

Для офлайн-обновления используйте локальный Compose:

```bash
sudo COMPOSE_SOURCE_FILE=/полный/путь/к/2fardgmm/docker-compose/docker-compose.yml \
  ./install.sh
```

Если ничего не указывать и скрипт запускается из корня репозитория, этот файл
обнаруживается автоматически. При недоступном GitHub существующий Compose
сохраняется, а ошибка записывается в compatibility report и installer log.

Проверьте список пользователей, вход администратора и один полный RADIUS
запрос. После успешной проверки сохраните `.env.backup-*`,
`docker-compose.yml.backup-*`, `upgrade-report-*` и архив БД вне сервера.

## Неизвестная или изменённая версия

Для неизвестной версии установщик выполняет структурный аудит, не пытаясь
угадать номер релиза:

- проверяет наличие настроек `.env`, boolean/integer значения, язык, HTTPS URL
  MAX и минимальную длину внутренних ключей;
- не выводит token, shared secret или signing key в отчёт;
- проверяет пять обязательных Compose-сервисов и шесть постоянных volumes;
- проверяет переменную в контексте конкретного сервиса. Например, наличие
  `FREE2FA_API_KEY` только у API недостаточно — тот же ключ должен быть
  проброшен FreeRADIUS;
- короткий старый RADIUS secret не заменяет автоматически без предупреждения,
  поскольку одновременно потребуется изменить Windows NPS.

Поддерживаемый Compose исправляет весь набор связей целиком. Автоматическое
редактирование произвольного YAML по одной строке намеренно не выполняется:
это могло бы сломать пользовательские networks, ports, anchors или overrides.
Если выбрать `Keep existing Compose`, файл останется нетронутым, а строки
`COMPOSE VARIABLE NOT PASSED`, `COMPOSE SERVICE MISSING` и
`COMPOSE VOLUME MISSING` останутся в отчёте для ручного исправления.

Если обновление было начато старой версией скрипта и setup сообщает
`SERVICE_CERT_EXPIRY_DAYS must be between 1 and CA_EXPIRY_DAYS`, ограничьте
срок значением текущего CA и повторите запуск:

```bash
sed -i 's/^SERVICE_CERT_EXPIRY_DAYS=.*/SERVICE_CERT_EXPIRY_DAYS=365/' .env
docker compose up -d
```

## Варианты мессенджеров

### Только Telegram

Оставьте прежний Telegram token, при необходимости proxy, а
`FREE2FA_MAX_BOT_TOKEN` — пустым. Старые пользователи сразу продолжают работать;
`max_id=0` им не мешает.

### Telegram и MAX

Укажите оба token. Для пользователя запрос отправляется во все включённые
мессенджеры, где у него задан положительный ID; достаточно подтверждения в
одном из них.

### Только MAX после старой версии

Укажите MAX token и отключите Telegram значением
`FREE2FA_TELEGRAM_BOT_TOKEN=none`. Старые Telegram ID не удаляются, но до
заполнения `max_id` не могут принять MAX push.

Для плавного перехода можно временно включить:

```dotenv
FREE2FA_AUTO_REG_ENABLED=true
FREE2FA_UNSAFE_MODE_ACK=true
```

В этом режиме legacy-пользователь без MAX ID проходит без push — это
контролируемый, но реальный риск. Заполните MAX ID через портал, затем
обязательно установите:

```dotenv
FREE2FA_AUTO_REG_ENABLED=false
FREE2FA_UNSAFE_MODE_ACK=false
```

Без переходного режима пользователи без MAX ID получают отказ (`404`) — система
закрывается безопасно, а не пропускает их.

### Оба мессенджера отключены

Контейнер API запускается, но обычные пользователи не проходят. Доступ остаётся
только у явно отмеченных `is_bypass` либо временно через подтверждённый
AUTO_REG/BYPASS. Такой режим пригоден для обслуживания, но не для обычной 2FA.

## Почему сохраняется старая база

И старая, и новая Compose-конфигурации используют одинаковые логические volume:

- `free2fa4rdg_db`;
- `free2fa4rdg_admin_api_certs`;
- `free2fa4rdg_admin_html_certs`;
- `free2fa4rdg_ca_certs`;
- `free2fa4rdg_ca_private`;
- `free2fa4rdg_api_certs`.

Фактическое имя Docker volume содержит префикс Compose-проекта. Поэтому
перенос файлов в другой каталог без сохранения `COMPOSE_PROJECT_NAME` создаёт
новую пустую базу. Установщик теперь фиксирует прежний project name в `.env` и
предупреждает, если ожидаемый DB volume не найден.
