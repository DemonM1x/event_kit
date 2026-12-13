# EventKit — быстрый запуск

Инструкция для локальной разработки на macOS/Linux. Актуальна для frontend F7.0 и backend P12 (миграция `0012_inquiry_lifecycle`).

## 1. Обычный запуск (проект уже настроен)

Запустите Docker Desktop и откройте терминал в корне `event_kit/`, где находится `compose.yaml`.

```bash
docker compose up -d
docker compose ps -a
```

Откройте **http://localhost:5173**.

Если исходники backend или миграции обновлялись, сначала выполните раздел 3. Обычный `up -d` не гарантирует пересборку старого образа.

## 2. Первый запуск на новом компьютере

Необходимы Docker Engine (на macOS — Docker Desktop), Docker Compose v2 и доступ к интернету для загрузки образов и зависимостей. Node.js и Python на хосте для запуска через Docker не обязательны.

### 2.1. Настройка окружения

Из корня проекта:

```bash
cp -n .env.example .env
```

Если `.env` уже существует, не перезаписывайте его. В новом файле заполните три разных случайных пароля (`POSTGRES_PASSWORD`, `EVENTKIT_MIGRATION_PASSWORD`, `EVENTKIT_RUNTIME_PASSWORD`) и строки подключения. Для генерации каждого пароля можно использовать `openssl rand -hex 24`.

Формат строк подключения:

```dotenv
DATABASE_URL=postgresql+asyncpg://eventkit_runtime:RUNTIME_PASSWORD@db:5432/eventkit
MIGRATION_DATABASE_URL=postgresql+asyncpg://eventkit_migrator:MIGRATION_PASSWORD@db:5432/eventkit
```

Замените `RUNTIME_PASSWORD` и `MIGRATION_PASSWORD` на соответствующие значения из `.env`. Используйте URL-safe пароли. Остальные настройки сохраните из `.env.example`, в частности:

```dotenv
APP_ENV=development
PUBLIC_ORIGIN=http://localhost:5173
ALLOWED_ORIGINS=["http://localhost:5173"]
FRONTEND_PORT=5173
FRONTEND_PROXY_TARGET=http://backend:8000
COOKIE_SECURE=false
```

`COOKIE_SECURE=false` допустимо только для локального HTTP-окружения. Не меняйте пароли уже инициализированной БД простым редактированием `.env`: роли PostgreSQL создаются при первом запуске пустого тома.

### 2.2. Секреты авторизации

Создайте отсутствующие файлы, не заменяя существующие:

```bash
umask 077
mkdir -p secrets
chmod 700 secrets
for role in jwt csrf rate_limit; do
  if [ ! -e "secrets/$role" ]; then
    openssl rand -base64 32 | tr '+/' '-_' > "secrets/$role"
    chmod 644 "secrets/$role"
  fi
done
```

Права соответствуют `docs/local-setup.md`: каталог закрыт для других пользователей хоста, файлы читаются непривилегированным процессом внутри контейнера. Не публикуйте `.env` и `secrets/` в Git или архивах для передачи.

### 2.3. Подготовка frontend

Если отсутствует `frontend/package-lock.json` или `frontend/src/api/generated/schema.ts`, выполните:

```bash
sh frontend/scripts/bootstrap.sh
```

Если оба файла уже есть и соответствуют текущему контракту, этот шаг можно пропустить. После изменения OpenAPI повторите bootstrap или генерацию типов (`npm run generate:api` из `frontend/` при установленных зависимостях).

### 2.4. Сборка и запуск

```bash
docker compose config --quiet
docker compose up --build -d
docker compose ps -a
```

Ожидаемое состояние:

| Сервис | Состояние | Назначение |
|---|---|---|
| `db` | healthy | PostgreSQL |
| `migrate` | Exited (0) | Применение миграций Alembic |
| `backend` | healthy | FastAPI |
| `frontend` | healthy | React + Vite |

`migrate` — одноразовый сервис: его успешное завершение нормально. Compose запускает backend только после успешных миграций, frontend — после готовности backend.

Откройте http://localhost:5173. Для проверки готовности backend:

```bash
docker compose exec backend python -m app.scripts.check_ready
curl -f http://localhost:5173/health/ready
```

Backend и PostgreSQL по умолчанию не публикуются наружу; Vite проксирует `/api` и `/health`.

## 3. Обновление backend и миграций без потери данных

При обновлении backend (например, переходе с P8 на P12 для F7.0) важно пересобрать **общий образ backend и migrate**. Исходники `backend/app` монтируются с хоста, а миграции копируются в образ при сборке, поэтому старый образ может видеть старую схему даже при актуальном коде приложения.

Сначала убедитесь, что в локальном репозитории есть `backend/migrations/versions/0012_inquiry_lifecycle.py` (для версии P12). Для важных данных сделайте резервную копию БД. Затем выполните из корня:

```bash
docker compose stop frontend backend
docker compose build migrate backend
docker compose run --rm migrate alembic upgrade head
docker compose run --rm --no-deps migrate alembic current
docker compose up -d --force-recreate migrate backend frontend
docker compose ps -a
```

Для P12 ожидается:

```text
0012_inquiry_lifecycle (head)
```

Если после сборки видите `0008_events (head)`, проверьте актуальность локальных исходников и миграций: образ всё ещё не содержит нужной версии. Если миграция завершилась ошибкой, не продолжайте запуск до её устранения.

При изменении зависимостей backend (`uv.lock`) дополнительно синхронизируйте том окружения со свежим образом перед запуском backend:

```bash
docker compose run --rm --no-deps backend uv sync --offline --frozen --no-dev
```

**Не выполняйте `docker compose down -v`: команда удаляет том PostgreSQL вместе с данными.**

## 4. Обновление только frontend

Для установки ZIP-патча поверх проекта (пример F7.0):

```bash
unzip -o ~/Downloads/EventKit-F7.0.zip -d .
```

Не заменяйте целиком папку `frontend/`. При изменении только исходников Vite подхватывает изменения автоматически; пересборка backend не нужна, если он уже актуален.

При необходимости форматирования:

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$PWD/frontend,target=/work" \
  --workdir /work \
  --entrypoint /app/frontend/node_modules/.bin/prettier \
  eventkit-frontend --write .
```

При изменении `frontend/package-lock.json` обновите только том npm-зависимостей (для стандартного имени Compose-проекта `eventkit`):

```bash
docker compose stop frontend
docker compose build frontend
docker compose rm -f frontend
docker volume rm eventkit_frontend_node_modules
docker compose up -d frontend
```

Том PostgreSQL не трогайте.

## 5. Проверка после запуска или обновления

```bash
docker compose exec frontend npm run lint
docker compose exec frontend npm run test:run
docker compose exec -e NODE_OPTIONS="--max-old-space-size=1024" frontend npm run build -- --outDir /tmp/eventkit-dist
```

Сборка направляется в `/tmp`, потому что исходники frontend примонтированы read-only. Если сборка завершается из-за лимита памяти контейнера, увеличьте `FRONTEND_MEMORY` в `.env` и пересоздайте frontend.

Для VS Code (необязательно, если используется Docker): при наличии Node.js 24 установите локальные зависимости командой `(cd frontend && npm ci)`. Они нужны редактору для разрешения типов `node` и `vite/client`.

## 6. Частые проблемы

| Симптом | Решение |
|---|---|
| «Не удалось подтвердить безопасность запроса» при входе | Откройте именно `http://localhost:5173`, проверьте `PUBLIC_ORIGIN`, `ALLOWED_ORIGINS` и `COOKIE_SECURE`; очистите cookies сайта. После изменения `.env` пересоздайте backend. Не отключайте CSRF. |
| «Не удалось выполнить запрос» в разделе заявок | Проверьте логи backend, актуальность образа и миграций по разделу 3. Пустой список заявок сам по себе не должен вызывать ошибку. |
| `0008_events (head)` вместо `0012_inquiry_lifecycle (head)` | Убедитесь, что исходники P12 присутствуют, пересоберите migrate/backend и примените миграции. |
| Ошибки типов только в VS Code | Установите локальные зависимости и выполните `TypeScript: Restart TS Server`. Не удаляйте `types` из `tsconfig.json`. |

Диагностика:

```bash
docker compose ps -a
docker compose logs --tail=100 backend
docker compose logs --tail=50 migrate
docker compose logs --tail=50 frontend
```

## 7. Остановка и повторный запуск

```bash
docker compose stop  # остановить, сохранив контейнеры и данные
docker compose up -d # запустить повторно
```

Для удаления контейнеров и сетей с сохранением именованных томов:

```bash
docker compose down
```

## Дополнительная документация

- `README.md` — базовый запуск.
- `docs/local-setup.md` — секреты, конфигурация, миграции и тестовый backend.
- `frontend/README.md` — bootstrap, сборка и проверки frontend.
- `INSTALL-F7.0.md` — установка и проверка системы заявок.

Инструкция предназначена для локальной разработки, не для production. Команды сверены с конфигурацией предоставленного проекта; повторный запуск Docker при подготовке инструкции не выполнялся.
