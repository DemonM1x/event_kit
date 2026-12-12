# Backend EventKit · P0–P1

## P0 · Bootstrap и API

- `backend/pyproject.toml`, `backend/uv.lock`, `backend/Dockerfile`, Compose и CI фиксируют Python 3.12, асинхронный FastAPI/PostgreSQL 16 и режимы разработки, диагностики и тестов.
- `backend/app/main.py` и `backend/app/api/v1/routers/` описывают 55 бизнес-операций из архитектуры и два служебных маршрута `healthLive` и `healthReady`. Readiness проверяет подключение и актуальную ревизию Alembic. Экспорт контракта работает без runtime-настроек, БД и секретов.
- [OpenAPI](openapi.json), [реестр](backend-api.md) и [JSON-примеры](examples/) содержат роли, Bearer и cookie/CSRF, DTO, фильтры, success и error responses, ETag, If-Match, Idempotency-Key и уровни доступа. Все 55 бизнес-операций имеют статус `planned`. Исполняемые заглушки завершают валидный запрос с `503 SERVICE_UNAVAILABLE`.
- `config/backend.json`, `config/recommendation.json`, `config/requirement_rules.v1.json` и `.env.example` содержат валидируемые настройки, веса и правила v1. Формулы и алгоритм подбора входят в следующие этапы.
- Alembic `0001_baseline` даёт runtime-роли право чтения ревизии. `infra/postgres/init/01-roles.sql` разделяет bootstrap, migration и runtime.
- Применён локальный [fastapi-templates](skills.lock.md) по ревизии из `skills-lock.json`. Повторная сверка с upstream завершилась сетевым таймаутом. Установленная копия не обновлялась.

## P1 · HTTP и PostgreSQL

- `backend/app/core/` реализует единый ErrorResponse, 428 для отсутствующего If-Match, request ID, JSON-логи, deadline, лимиты тела и query, строгий JSON и query, CORS, security headers и доверенные прокси.
- `backend/app/db/`, `backend/app/repositories/` и `backend/app/api/dependencies.py` реализуют async pool, request session, сервисный UoW, безопасное преобразование ошибок PostgreSQL, пагинацию, owner scope и CAS, разбор Idempotency-Key и внедрение времени.
- Alembic `0002_rate_limit_buckets` добавляет счётчики с составным ключом и индексом очистки. Лимит по IP проверяется до чтения тела. Общий лимит по пользователю доступен через `authorize` после проверки личности, которую реализует P2. Объявлены scopes для login/register/refresh, рекомендаций и телеметрии. `python -m app.scripts.cleanup_rate_limits` удаляет истёкшие окна.
- Публичные методы, пути, operation IDs и роли сверены с §7. Изменения БД ограничены базовой ревизией и таблицей лимитов.

## Проверки

| Проверка | Результат |
|---|---|
| `ruff check .`, `ruff format --check .`, `mypy app` | Пройдены |
| `python -m app.scripts.export_openapi --check`, `python -m app.scripts.export_contract_fixtures --check` | Пройдены |
| `uv lock --check --offline` | Пройден |
| `pytest` с отдельным PostgreSQL 16.2 в WSL | 60 пройдено. Включены CAS, owner scope, атомарный rate limiter с двумя пулами, ограничения БД, rollback, таймаут и отмена |
| `alembic upgrade 0001_baseline`, `alembic upgrade head`, `alembic check` | Пройдены на пустой БД с переходом через P0. Проверены runtime DML и запрет DDL |
| Uvicorn + PostgreSQL 16.2 в WSL | Liveness 200 и readiness 503 на базовой ревизии. После перехода на head и перезапуска PostgreSQL readiness 200, бизнес-заглушка 503, dev-документация доступна |
| `docker compose config --quiet` | Пройден для базовой, debug и тестовой конфигураций |
| Сборка и запуск Compose | Доступ к Docker Engine в WSL закрыт для текущей учётной записи |

## Передача frontend и следующим этапам

- После bootstrap frontend выполните `npm run generate:api` из `frontend/`. Источник типов — [OpenAPI snapshot](openapi.json), источник примеров для mocks — [JSON fixtures](examples/). Успешные ответы бизнес-операций в этих примерах описывают контракт следующего этапа.
- Подтверждение контракта владельцем frontend, генерация TS, интеграция SPA, TLS/CSP на ingress и сквозные customer/seller сценарии ещё предстоят.
- Для `DELETE /events/{event_id}` OpenAPI следует буквальной матрице §7 без обязательного If-Match. Итоговое решение перед реализацией P12 требует согласования с frontend и владельцем архитектуры.
- См. [README](../README.md) для отдельного тестового проекта, ролей и переменных.
