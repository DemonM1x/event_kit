# Как вставить F0 в EventKit

Этот пакет подготовлен для исходного архива `event_kit-master.zip` (ревизия `12ca85bb3b9cc60637d3133bbf7b77d3ac907160`). Это **overlay**, а не отдельный проект: backend, contracts и остальные исходники остаются на месте.

## Установка

1. Распакуйте архив. Скопируйте папку `frontend/` в корень существующего EventKit, заменив пустую папку `frontend/`.
2. Скопируйте `compose.yaml` в корень проекта с заменой (исходный файл сохранён по содержанию, добавлен frontend, его сеть и volume). Если исходный Compose уже менялся в вашей ветке, перенесите добавления через merge вместо слепой замены.
3. Скопируйте `.env.example` в корень (добавлены только `FRONTEND_CPUS` и `FRONTEND_MEMORY`). **Не заменяйте рабочий `.env`**; эти переменные имеют значения по умолчанию в Compose.
4. Скопируйте `.github/workflows/frontend.yml` в существующую `.github/workflows/`. Backend workflow не удаляйте. Скрытые файлы внутри `frontend/` тоже нужны.
5. В терминале из корня существующего проекта:

```sh
sh frontend/scripts/bootstrap.sh
```

Это обязательный первый шаг: настоящий npm lockfile и generated API schema не были созданы из-за отсутствия доступа к npm registry в среде подготовки. Сценарий требует Docker и интернет, не требует Node.js на хосте. Альтернатива с Node 24 описана в `frontend/README.md`. Скрипт не трогает backend, `.env`, secrets и БД.

6. Если `.env` ещё не настроен, выполните инструкции `docs/local-setup.md`. Затем:

```sh
docker compose config --quiet
docker compose up --build -d
docker compose ps -a
```

Откройте http://localhost:5173 (или свой `PUBLIC_ORIGIN`).

7. Выполните проверки из `frontend/README.md`. Добавьте в git созданный lockfile и API schema до запуска CI.

## Отчёт F0

Применён репозиторный skill `react-expert`, его разделы state management/testing и обязательные правила `AGENTS.md`. API, миграции, backend-код и бизнес-правила не изменены. F0 не вводит неподтверждённую авторизацию и новые бизнес-эндпоинты. Минимальный CSS выбран вместо новых UI-библиотек; дизайн-система отложена до F2. Для гарантированной публикации loopback-порта frontend выделена обычная bridge-сеть `frontend_net`, к которой backend и БД не подключаются. Внутренние `app_net` и `db_net` оставлены без изменений.

Ограничения проверки: среда подготовки предоставила Node 22 вместо Node 24; npm registry недоступен по DNS, Docker CLI отсутствует. Поэтому npm-установка, реальная генерация OpenAPI TS, Prettier, ESLint, полная TypeScript-проверка, Vitest, Vite build и Playwright/Docker Compose не подтверждены. Версии прямых npm-зависимостей закреплены, но совместимость всего дерева должна быть проверена при bootstrap. Не считать F0 прошедшим runtime/CI Definition of Done до этих проверок.

Проверено в доступной среде: синтаксический разбор 20 файлов TypeScript/TSX (0 синтаксических ошибок; не заменяет `tsc --noEmit`), `node --check` для ESLint-конфига, `sh -n` для bootstrap, чтение JSON/YAML, сравнение исходных сервисов Compose и параметров сетей/томов/секретов. Запрос `npm view react@19.2.0 version` завершился `EAI_AGAIN` (DNS registry.npmjs.org).
