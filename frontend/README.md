# EventKit frontend — F0 / F1

Базовое React SPA по `AGENTS.md` и `ARCHITECTURE.md` (§3, §12, §14, §15).

## Первый bootstrap

При установке F0 впервые создаются `package-lock.json` и `src/api/generated/schema.ts`. Если F0 уже установлен, сохраняйте оба файла. F1 не меняет зависимости и API-контракт. Для первичной установки выполните один из двух вариантов с доступом к npm, из корня EventKit.

### Docker (macOS / Linux, Node на хосте не нужен)

```sh
sh frontend/scripts/bootstrap.sh
```

Скрипт использует закреплённый Node 24, монтирует только `frontend/` и `contracts/`, формирует настоящий lockfile при его отсутствии, устанавливает зависимости в временном контейнере, генерирует TypeScript из OpenAPI и форматирует исходники. Данные БД и секреты не затрагиваются. После успеха закоммитьте `frontend/package-lock.json` и `frontend/src/api/generated/schema.ts`. В следующих установках применяется `npm ci`.

### Альтернатива: установленный Node.js 24.11.1 (включая Windows)

```sh
cd frontend
npm install --package-lock-only
npm ci
npm run generate:api
npm run format
```

## Запуск полного стека

Из корня EventKit, после bootstrap:

1. Подготовьте `.env` и `secrets/` по `docs/local-setup.md`, если они ещё не подготовлены. Не перезаписывайте уже настроенный `.env`.
2. Выполните:

```sh
docker compose config --quiet
docker compose up --build -d
docker compose ps -a
```

Откройте `PUBLIC_ORIGIN` (по умолчанию `http://localhost:5173`). Порядок запуска: `db` → `migrate` → `backend` → `frontend`. Браузер работает с одним origin. Vite проксирует `/api` и `/health` без удаления префикса, target приходит только из server-side `FRONTEND_PROXY_TARGET`. Порт frontend опубликован только на loopback. Backend и PostgreSQL не публикуются по умолчанию. Изолированная сеть `db_net` недоступна frontend; `frontend_net` подключена только к frontend для loopback-публикации, а существующая `app_net` остаётся internal.

Frontend монтируется read-only для HMR, `node_modules` находится в отдельном writable volume. При обновлении lockfile:

```sh
docker compose stop frontend
docker compose build frontend
docker compose rm -f frontend
# Имя volume для default project name: eventkit. При -p используйте соответствующий префикс.
docker volume rm eventkit_frontend_node_modules
docker compose up -d frontend
```

При изменении схемы БД останавливайте frontend и backend до миграции по §14 `ARCHITECTURE.md`. Никогда не используйте `down -v` ради обновления frontend.

## Проверки

На хосте из `frontend/` после установки:

```sh
npm run format:check
npm run lint
npm run typecheck
npm run test:run
npm run build
```

В контейнере можно выполнить lint, typecheck и unit/integration тесты:

```sh
docker compose exec frontend npm run lint
docker compose exec frontend npm run typecheck
docker compose exec frontend npm run test:run
docker compose exec frontend npm run build -- --outDir /tmp/eventkit-dist
```

Обычный build пишет в `dist/`, который нельзя создать в read-only runtime bind mount. Команда выше направляет сборку в writable `/tmp/eventkit-dist`.

Playwright использует реальный backend и PostgreSQL, а не MSW. Для E2E установите браузер и запустите проверки против уже запущенного изолированного dev/test стека:

```sh
cd frontend
npx --no-install playwright install chromium
PLAYWRIGHT_BASE_URL=http://localhost:5173 npm run test:e2e
```

PowerShell: `$env:PLAYWRIGHT_BASE_URL='http://localhost:5173'; npm run test:e2e`.

Для Vite вне Docker используйте существующий диагностический compose override для публикации backend, затем `FRONTEND_PROXY_TARGET=http://localhost:8000 npm run dev` из `frontend/`. Не запускайте два frontend-сервера на одном порту.

## Границы F0

- Настроены React 19, TypeScript strict, Vite, router, Query provider, Zod config, ErrorBoundary, минимальные страницы `/` и 404.
- Подготовлены каталоги feature-модулей и инструменты React Hook Form, openapi-fetch/openapi-typescript, Vitest/RTL/MSW, Playwright, ESLint/Prettier.
- Контракт API принадлежит backend; команда `npm run generate:api` создаёт типы, без ручного DTO. После обновления контракта повторить генерацию и закоммитить результат.
- F1 добавляет авторизацию, API transport, управление сессией, профиль и защищённые маршруты `/customer` и `/seller`. Дизайн-система и полноценные кабинеты — последующие этапы. Tailwind/shadcn не добавлены без согласования.
- В CI предусмотрены проверка generated schema, lint, typecheck, unit/integration, build, аудит npm и Playwright smoke. CI начнёт работать после первичной генерации lockfile и schema.

## F1: авторизация и API

Маршруты: `/login`, `/register`, `/profile`, `/customer`, `/seller`. Регистрация не авторизует автоматически. Пользователь с чужой ролью перенаправляется в собственный кабинет. Кабинеты пока содержат только приветствие и переход к профилю; каталог, конструктор и предложения относятся к F3–F7.

См. [API transport](src/api/README.md) и `INSTALL-F1.md` в корне проекта для инструкции обновления F0, запуска локальных проверок и E2E. В E2E создаются тестовые аккаунты в disposable dev/test БД; не запускать против production.
