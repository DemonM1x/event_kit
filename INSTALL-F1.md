# EventKit — обновление F1

Предварительное условие: F0 установлен, `docker compose ps -a` показывает healthy frontend/backend/db и migrate Exited (0). Архив — overlay поверх F0, не самостоятельный репозиторий. Backend, Compose, `.env`, secrets, зависимости, API-контракт и generated schema не изменяются.

## Установка на MacBook

1. Распакуйте EventKit-F1.zip. Объедините вложенную папку `frontend/` с существующей папкой `frontend/` проекта (не удаляйте старую папку целиком). `INSTALL-F1.md` перенесите в корень. Если вручную изменяли F0, сравните файлы перед заменой. Файлы `package-lock.json` и `src/api/generated/schema.ts` обязательно сохраните.
2. Из корня `event_kit` отформатируйте код с использованием уже установленного образа F0. Рабочий контейнер монтирует исходники read-only, поэтому `docker compose exec frontend npm run format` не подходит. Используется временный контейнер с writable mount только frontend, без доступа к БД и секретам:

```sh
docker run --rm --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$PWD/frontend,target=/work" \
  --workdir /work \
  --entrypoint /app/frontend/node_modules/.bin/prettier \
  eventkit-frontend --write .
```

Если локальный образ имеет другое имя, вместо команды можно выполнить `sh frontend/scripts/bootstrap.sh`. При наличии lockfile bootstrap использует npm ci и перегенерирует schema из неизменённого контракта; потребуется доступ к npm registry.

3. Vite подхватит изменённые исходники через bind mount. При необходимости: `docker compose restart frontend`. Откройте **http://localhost:5173** (используйте именно configured PUBLIC_ORIGIN; localhost и 127.0.0.1 не взаимозаменяемы для cookie/Origin).

4. Проверки:

```sh
docker compose exec frontend npm run format:check
docker compose exec frontend npm run lint
docker compose exec frontend npm run typecheck
docker compose exec frontend npm run test:run
docker compose exec frontend npm run build -- --outDir /tmp/eventkit-dist
```

Не удаляйте volumes и не используйте `docker compose down -v`. Node dependencies и Dockerfile не менялись; пересборка образов для HMR не нужна.

## Проверка в браузере

- `/register`: создайте тестового заказчика, после успешной регистрации откроется `/login`. Войдите, проверьте `/customer`.
- Обновите страницу: сессия восстанавливается в браузере с Web Locks. Измените имя через `/profile`, откройте `/seller`: должно перенаправить в `/customer`.
- Откройте `/customer` во второй вкладке того же браузера. Выход в первой завершает обе сессии интерфейса. После выхода переход на `/profile` ведёт к login.
- Зарегистрируйте отдельного поставщика (иная почта). Вход ведёт в `/seller`, попытка открыть `/customer` перенаправляет обратно.
- Неверный пароль и повторная регистрация должны отображать ошибки. На форме регистрации короткий пароль блокируется до POST.

Если браузер не поддерживает Web Locks, автоматический refresh отключается по требованиям архитектуры: вход вручную после reload/expiry. Для E2E используйте Chromium.

## E2E (Playwright)

В CI уже настроены Playwright и isolated Compose. Локально при наличии Node 24 (из frontend/ после npm ci):

```sh
npx --no-install playwright install chromium
PLAYWRIGHT_BASE_URL=http://localhost:5173 npm run test:e2e
```

Тесты создают уникальные тестовые аккаунты. Использовать только локальную тестовую/одноразовую БД, не production. При частых повторных запусках backend может ответить 429 из-за штатного rate limit; не отключать его.

## Границы и проверка

- F1 реализует transport, auth, профиль, UX guards и минимальные role dashboards. Полноценные кабинеты, дизайн-система, каталог и конструктор не входят в F1.
- Проверка исходников выполнена на основе F0 и исходного backend/OpenAPI. В среде подготовки отсутствует доступ к npm registry (`EAI_AGAIN`), поэтому полноценный TypeScript typecheck, Prettier, ESLint, Vitest и Playwright не были выполнены. Их нужно запустить указанными командами; F1 нельзя считать окончательно принятым до прохождения проверок.
- Новые зависимости не добавлялись. Сгенерированные DTO берутся из существующего `schema.ts`. Токены не сохраняются в localStorage/sessionStorage/IndexedDB.

После успешных проверок:

```sh
git status --short
git add frontend/ INSTALL-F1.md
git commit -m "feat(frontend): implement F1 auth and typed API transport"
```

Не добавляйте `.env` или `secrets/` в Git. Следующий этап F2: дизайн-система, UI Kit, layouts и навигация.
