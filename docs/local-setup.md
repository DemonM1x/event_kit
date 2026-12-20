# Локальная настройка EventKit

## Первый запуск

Нужны Docker Engine и Docker Compose v2. Выполняйте команды Compose из корня репозитория. Скопируйте `.env.example` в `.env`. Заполните `POSTGRES_PASSWORD`, `EVENTKIT_MIGRATION_PASSWORD` и `EVENTKIT_RUNTIME_PASSWORD` разными случайными паролями. Пароли в DSN должны совпадать с паролями ролей. Используйте URL-safe значения или percent-encoding.

| Переменная | Формат |
|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://eventkit_runtime:<runtime-password>@db:5432/eventkit` |
| `MIGRATION_DATABASE_URL` | `postgresql+asyncpg://eventkit_migrator:<migration-password>@db:5432/eventkit` |
| `*_SECRET_FILE` в `.env` | Пути на хосте. Compose подключает три отдельных файла только к backend. |

Если `migrate` сообщает `invalid MIGRATION_DATABASE_URL`, проверьте, что в `.env` указан полный URL с ролью `eventkit_migrator`, её паролем, адресом `db:5432` и именем БД. `docker compose config --quiet` проверяет Compose, а формат URL проверяет Alembic при запуске.

Создайте три файла секретов с разными base64url-значениями, каждое из 32 случайных байт или больше. Например, на Linux/macOS с OpenSSL:

```sh
umask 077
mkdir -p secrets
chmod 700 secrets
for role in jwt csrf rate_limit; do
  openssl rand -base64 32 | tr '+/' '-_' > "secrets/$role"
  chmod 644 "secrets/$role"
done
```

Закрытый каталог ограничивает доступ с хоста. Файлы должны читаться UID 10001 внутри контейнера. На Windows можно сгенерировать значения через PowerShell или WSL. Оставьте `COOKIE_SECURE=false` только для HTTP development. Порты backend и базы по умолчанию не опубликованы.

```sh
docker compose config --quiet
docker compose up --build -d
docker compose ps -a
docker compose exec backend python -m app.scripts.check_ready
docker compose exec backend python -m app.scripts.cleanup_rate_limits
docker compose exec backend python -m app.scripts.cleanup_auth_sessions
```

После запуска `db`, `backend` и `frontend` показывают `healthy`, а `migrate` завершится с кодом `0`. Интерфейс доступен по `PUBLIC_ORIGIN`, по умолчанию `http://localhost:5173`. Vite проксирует `/api` и `/health` в backend. Логи доступны через `docker compose logs db migrate backend frontend`.

### Обновление с Debian-образов

PostgreSQL на Alpine использует отдельный том `${COMPOSE_PROJECT_NAME}_postgres_data_alpine`. У стандартного проекта это `eventkit_postgres_data_alpine`. Старый том `eventkit_postgres_data` сохраняется. Если в нём есть данные, сделайте логический экспорт через `pg_dump -Fc` на старом PostgreSQL. В новом стеке сначала запустите `db`, восстановите архив через `pg_restore`, затем запускайте остальные сервисы. Физические файлы базы зависят от реализации локалей и порядка сортировки в образе.

Для Python и Node.js предусмотрены отдельные Alpine-тома зависимостей. При первом запуске Compose заполнит их из образов пакетами под musl. Vite следит за изменениями `src`, `public`, `index.html` и `vite.config.ts` через bind mounts. Для изменений файлов, скопированных при сборке, пересоберите `frontend`.

Лимиты CPU и памяти задаются в `.env` через `BACKEND_CPUS`, `BACKEND_MEMORY`, `FRONTEND_CPUS`, `FRONTEND_MEMORY`, `POSTGRES_CPUS` и `POSTGRES_MEMORY`. Проверьте фактическое потребление командой `docker stats --no-stream`. Для проверки TypeScript и сборки frontend при лимите 512 МБ можно передать `NODE_OPTIONS=--max-old-space-size=352`, а для Vitest задать `npm run test:run -- --maxWorkers=1`.

### Диагностический запуск с loopback-портами

```sh
docker compose -f compose.yaml -f compose.debug.yaml up --build -d
curl --fail http://localhost:8000/health/live
curl --fail http://localhost:8000/health/ready
```

`/docs` и `/openapi.json` доступны в development. HTML-документация работает без внешних ресурсов. `docker compose down` сохраняет данные. Роли создаются при первом запуске пустого volume. При изменении миграций остановите backend, пересоберите runtime-образ, выполните `docker compose run --rm migrate alembic upgrade head`, затем запустите backend и проверьте readiness. При изменении lockfile пересинхронизируйте volume зависимостей со сборкой.

Перед обновлением существующей базы с P4 установите `btree_gist` ролью администратора БД. Для новой базы расширение устанавливается при инициализации PostgreSQL. [PostgreSQL 16 — btree_gist](https://www.postgresql.org/docs/16/btree-gist.html)

```bash
docker compose stop backend
docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public"'
docker compose build migrate backend
docker compose run --rm migrate alembic upgrade head
docker compose up -d backend
docker compose exec backend python -m app.scripts.check_ready
```

```sh
docker compose stop backend
docker compose build migrate backend
docker compose run --rm --no-deps backend uv sync --offline --frozen --no-dev
docker compose up -d backend
```

Миграция `0004_reference_company` добавляет Москву в справочник. Seed повторно проверяет запись города
и заполняет версию правил требований из `REQUIREMENT_RULES_PATH`. Команда работает с миграционной
ролью, сохраняет совпадающие записи и откатывает транзакцию при конфликте содержимого той же версии.

```sh
docker compose run --rm --no-deps migrate python -m app.scripts.seed_reference
```

## Конфигурация

Приоритет значения — явный ENV override, явно подключённый JSON override, основной JSON. Поля JSON валидируются централизованно, конфиги примонтированы read-only. DSN требует явные роль, пароль, host, port и имя БД. Настройки меняются при перезапуске. Обязательные типы и диапазоны JSON описаны в `backend/app/core/config.py` и `backend/app/recommendation_engine/config.py`.

| ENV override | Поле JSON | Допустимо |
|---|---|---|
| `BACKEND_CONFIG_LOCAL_PATH` | Путь к override `backend.json` | Путь внутри контейнера, например `/app/config/backend.local.json` |
| `RECOMMENDATION_CONFIG_LOCAL_PATH` | Путь к override `recommendation.json` | Путь внутри контейнера |
| `COOKIE_SECURE` | `auth.cookies.secure` | Boolean, false допустим при APP_ENV=development |
| `LOG_LEVEL` | `log_level` | DEBUG, INFO, WARNING, ERROR |
| `ACCESS_TTL_SECONDS` | `auth.access_ttl_seconds` | Целое 1…900 с |
| `REFRESH_TTL_SECONDS` | `auth.refresh_ttl_seconds` | Целое 1…604800 с |
| `SESSION_TTL_SECONDS` | `auth.session_ttl_seconds` | Целое 1…2592000 с |
| `RECOMMENDATION_TIMEOUT_SECONDS` | `timeout_seconds` | Число 0 < timeout ≤ 10 с |

`ALLOWED_ORIGINS` принимает JSON-массив точных origins. `TRUSTED_PROXIES` принимает JSON-массив IP/CIDR. Оставляйте `[]`, пока доверенный ingress не настроен. Доверенный прокси должен дописывать адрес фактического клиента в X-Forwarded-For. В production настройте TLS и HSTS на ingress. Backend пишет JSON-логи без адресов, query, тела и токенов. Команды очистки можно запускать из штатного cron. Они удаляют завершившиеся окна лимитов и истёкшие семейства сессий с их refresh-токенами, затем записывают количество удалённых строк в лог.

## Проверки и передача контракта

### Проверки на хосте из `backend/`

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest
uv run python -m app.scripts.export_openapi --check
uv run python -m app.scripts.export_contract_fixtures --check
```

Для PostgreSQL тестов создайте отдельный `.env.test` из шаблона, установите `POSTGRES_DB=eventkit_test`, используйте отдельные учётные данные и укажите БД `eventkit_test` в обоих DSN. Тестовый runner получает обе роли выделенной БД для проверки DDL/DML и CAS. Тесты требуют суффикс `_test` в имени базы. Команды запускают отдельный Compose project.

```sh
docker compose -p eventkit-test --env-file .env.test -f compose.yaml -f compose.test.yaml config --quiet
docker compose -p eventkit-test --env-file .env.test -f compose.yaml -f compose.test.yaml build migrate backend
docker compose -p eventkit-test --env-file .env.test -f compose.yaml -f compose.test.yaml up -d --wait db
docker compose -p eventkit-test --env-file .env.test -f compose.yaml -f compose.test.yaml run --rm --no-deps migrate
docker compose -p eventkit-test --env-file .env.test -f compose.yaml -f compose.test.yaml run --rm --no-deps backend
docker compose -p eventkit-test --env-file .env.test -f compose.yaml -f compose.test.yaml down
```

При изменении контракта выполните `uv run python -m app.scripts.export_openapi` и `uv run python -m app.scripts.export_contract_fixtures` из `backend/`. Владелец frontend после bootstrap запускает `npm run generate:api` из `frontend/` и берёт примеры для mocks из [contracts/examples](../contracts/examples). Порядок auth-запросов и обработку ошибок описывает [отчёт P0–P2](../contracts/backend-progress.md#p2--передача-frontend).
