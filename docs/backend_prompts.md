# EventKit — последовательные промпты для разработки backend

**Назначение:** передавать coding agents по одному промпту в порядке P0–P15. Это план реализации, а не утверждение, что код существует или тесты уже прошли.

**Источники:** `ARCHITECTURE.md` v1.0, `AGENTS.md`, `eventkit_context_full.md` (приложенные версии с суффиксами в имени). Положить их в корень репозитория под этими каноническими именами. Приоритет: утверждённый архитектурный контракт и правила AGENTS, затем продуктовый контекст для объяснения цели. Архитектурные решения §17 — предложенный baseline, подлежащий согласованию команды. При конфликте остановить затронутую часть, описать решение в ADR; не менять контракт молча.

## 1. Как использовать

Передавать агенту **общий обязательный промпт из §2 + один Pn**; после завершения и review — следующий. Каждый этап включает код, тесты, миграции при необходимости, документацию и контракт. Не начинать следующий этап, пока обязательные проверки предыдущего не выполнены либо явно не согласован блокер. P0 публикует полный контракт для параллельной работы frontend; последующие этапы реализуют его без несовместимых изменений. Нумерация, декомпозиция, файлы реестра и формат отчёта ниже — организационные решения этого плана, не новые продуктовые требования.

| Epic | Результат |
|---|---|
| P0 | Bootstrap, полный contract-first, Docker и конфигурация |
| P1 | Общая HTTP/DB-инфраструктура, ошибки, валидация, rate limits |
| P2 | Auth, сессии, CSRF, профиль |
| P3 | Справочники и компания seller |
| P4 | Seller CRUD площадок и предложений |
| P5 | Календари доступности |
| P6 | Публичный каталог и избранное |
| P7 | Мероприятия (удаление с полной проверкой в P12) |
| P8 | Engine: домен, требования, совместимость и стоимость |
| P9 | Engine: поиск, scoring, стратегии |
| P10 | API подбора, snapshots, конкурентность, идемпотентность |
| P11 | Создание и чтение заявок customer |
| P12 | Обработка заявок seller, отмена и удаление мероприятия |
| P13 | Телеметрия и аналитика |
| P14 | Запросы продвижения, operator CLI, sponsored |
| P15 | Полный backend integration gate, demo seed, эксплуатация |

## 2. Общий обязательный промпт (применять к каждому Pn)

Ты backend-разработчик EventKit. Прочитай `AGENTS.md`, `ARCHITECTURE.md`, относящийся продуктовый контекст, локальные инструкции, текущий код, git status, миграции и тесты. До изменения кода прочитай обязательный skill `fastapi-templates`: https://www.skills.sh/wshobson/agents/fastapi-templates (upstream: https://github.com/wshobson/agents/tree/main/plugins/api-scaffolding/skills/fastapi-templates). Установка при необходимости на уровне проекта: `npx skills add https://github.com/wshobson/agents --skill fastapi-templates`. Зафиксируй реально проверенную ревизию в `contracts/skills.lock.md`; не выдумывай hash, при недоступности skill сообщи. Не меняй чужие файлы без необходимости.

### Границы разработки

- Реализуй только backend: `backend/`, migrations, tests, backend JSON/ENV, необходимые общие `contracts/`, `infra/`, Compose, README и CI. Не реализуй React, TS-клиент, страницы, MSW или frontend тесты. Передавай frontend-агенту contract snapshot, fixtures и инструкцию регенерации типов. При согласованном изменении контракта frontend владелец обновляет generated TS и mocks в общем change set.
- Модульный монолит: Python 3.12, FastAPI, Pydantic 2/settings, SQLAlchemy 2 async/asyncpg, Alembic, PostgreSQL 16, PyJWT, pwdlib[argon2], pytest/pytest-asyncio/httpx, Ruff, mypy; закреплённые версии и `uv.lock`. Не вводи Redis, Kafka, Celery, отдельный сервис engine/DB, Kubernetes без ADR. Engine — чистый Python-пакет, не знает про ORM, HTTP, секреты и ПДн.
- MVP: Москва/ЦФО; conference, birthday, corporate; venue, av, furniture, catering; customer (B2B/B2C) и seller, одна роль на аккаунт, одна компания на seller. Каталог 15 площадок, 35 поставщиков, 50–100 предложений. Нет оплаты/резервирования/чатов/ML/LLM/сложных внешних календарей/загрузки файлов/автоматической верификации компаний. Заявка означает запрос, не бронь. Реклама отдельно от органического подбора.
- Router → service → repository; Pydantic DTO отдельно от ORM. AsyncSession на запрос, не делить между concurrent tasks; одна транзакция на use case, rollback, явные блокировки, ORM/bindparams. DB PK UUID, timestamptz, FK/unique/check/exclusion, индексы, Alembic — единственный механизм изменения schema, без `create_all()` при старте. Core data нормализовать, JSONB — для версионированных immutable snapshots. Не удалять связанные бизнес-записи физически. Для DB tests только отдельный PostgreSQL.
- Изменяемые настройки — JSON/`.env`: все хосты, DSN, параметры cookie, TTL, лимиты, таймауты, логирование, веса, rule versions, ресурсы. Не превращать security invariants, enum, wire-поля и математические формулы в произвольные настройки. Не коммитить `.env`, secrets, ПДн. Централизованный типизированный loader, ENV > explicitly selected local JSON > base JSON, fail-fast, read-only mounts.

### Общий API-контракт и синхронизация

- Все бизнес-пути из таблиц Pn относительны `/api/v1`; без trailing slash; P=public, A=обе authenticated роли, C=customer, S=seller. JSON snake_case, UUID strings, lowercase enums, RFC3339 aware datetime; ответы UTC; деньги integer minor RUB ≤100000000000 на входе. Никаких float для денежных расчётов. Read DTO явно включает nullable; `?` в описании DTO означает необязательное в запросе. `EntityMeta={id:UUID,created_at:datetime,updated_at:datetime,version:int>=1}`. `Page<T>={items:T[],total:int,limit:int,offset:int}`, default limit 20, max 100, offset 0..10000, стабильный ID tie-break. 204 без body.
- Отдельные Create/Patch/Read, response_model и явный operation_id для каждого route. PATCH отсутствующее поле не меняет, null только для nullable, пустой PATCH запрещён. Перечитать запись в owner scope, merge whitelist, validate итоговый Write DTO, потом commit. `If-Match: "<version>"` для PATCH (кроме /me), смены listing status, удаления interval, отмены/решения заявки; при отсутствии 428 PRECONDITION_REQUIRED, устаревшем 409 VERSION_CONFLICT; atomic compare-and-set. GET singleton с version возвращает ETag. Правило If-Match для DELETE event уточнить отдельно (см. P12 и §4).
- FastAPI/Pydantic → `contracts/openapi.json` (генерировать `uv run python -m app.scripts.export_openapi` из backend, без БД) → `frontend/src/api/generated/schema.ts` (frontend-агент запускает `npm run generate:api`). Не редактировать generated файлы вручную. В начале Pn проверить текущий snapshot. После реализации экспортировать снова, прогнать contract diff, согласовать изменения. Не вводить новые поля/пути/operation IDs без согласования.
- Дополнительный человекочитаемый реестр `contracts/backend-api.md`: для каждой операции фиксировать method, full path, operation ID, назначение/consumer, роли и auth scheme, path/query/headers, типы/ограничения/required/null/default, body schema, success status и DTO, ошибки с codes, response headers/cookies, example links, этап-владелец и статус planned/implemented/verified. На каждом этапе актуализировать только изменённые строки и проверять отсутствие drift с OpenAPI. Сохранять JSON examples в `contracts/examples/<operation_id>/` (request/response/error; headers отдельным metadata при необходимости; 204 без фиктивного body). Валидация примеров по схемам, согласованные фикстуры для UI.
- P0 замораживает все 55 бизнес-операций и два health routes из ARCHITECTURE §7. Допустим временный contract-only router с явным 503 SERVICE_UNAVAILABLE, не ложным success; вести список незавершённых маршрутов, удалить stub по мере этапов. Экспорт без DB, secret files и network; конфигурацию runtime валидировать отдельно, не ослаблять fail-fast. `/docs` и `/openapi.json` только dev/защищённый режим. Операции OpenAPI содержат HTTPBearer, cookie/CSRF requirements, реальные success/error schemas и headers; JSON login, не OAuth2 form.
- Ошибки: единый формат и обработчики для validation, HTTP, domain и неожиданных исключений. Не возвращать raw input/ctx/SQL/traceback; `X-Request-ID` всегда, проверять incoming ID или генерировать. `Cache-Control: no-store` для private/auth.

### 4.1 Ошибки

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Проверьте введённые данные",
    "details": [{"field": "body.guests_count", "code": "OUT_OF_RANGE", "message": "Допустимо от 1 до 1000"}],
    "request_id": "f476ae95-46db-4a63-a5d1-ae7673ac3a15"
  }
}
```

Единый handler для RequestValidationError, HTTP/domain errors и unexpected exceptions. `details` всегда массив; field — путь с индексами через точку, не сырые input/ctx из Pydantic. 400 BAD_REQUEST (некорректный JSON/операция), 401 UNAUTHENTICATED (Bearer challenge на защищённых маршрутах), 403 FORBIDDEN/CSRF_FAILED, 404 NOT_FOUND (включая чужие приватные ресурсы), 409 CONFLICT/EMAIL_ALREADY_EXISTS/STALE_RECOMMENDATION/INVALID_TRANSITION/VERSION_CONFLICT/IDEMPOTENCY_CONFLICT, 413 PAYLOAD_TOO_LARGE, 415 UNSUPPORTED_MEDIA_TYPE, 422 VALIDATION_ERROR, 429 RATE_LIMITED (Retry-After), 503 SERVICE_UNAVAILABLE, 500 INTERNAL_ERROR. `NO_MATCH` — успешный результат с пустым массивом, не исключение. `X-Request-ID` возвращать всегда; доверять внешнему только после проверки формата либо генерировать сервером. Не возвращать SQL, tracebacks, secrets.

### Общая валидация, безопасность и тесты

- `extra="forbid"` включая nested DTO и query models, strict ints/bools (не строки, bool или float вместо integer), запрет duplicate JSON keys, duplicate scalar query keys, unknown filters, invalid JSON, nonfinite, UNIX timestamp вместо datetime; query/path парсить как HTTP strings. Trim обычного текста, lowercase email, запрет NUL/control chars кроме newline/tab в многострочном описании; пароль не trim. Проверять cross-field, активность FK, принадлежность, полные бизнес-инварианты. Не принимать служебные поля, чужой owner/company_id, рассчитанную цену/score/status/promotion вне явно разрешённых операций. Все записи с проверкой owner scope, чужой приватный ID → 404; чужая роль → 403.
- Content type JSON, body 64 KiB, query 4 KiB, DB statement timeout 5s, request deadline 10s; лимиты из конфига, в P1 общий limiter. No-store, CORS exact allowlist, trusted proxy, безопасные ошибки и структурные логи без PII/токенов. SQL LIKE literal escaped `%`/`_`, sort whitelist. Изоляция персональных данных, никакого remote fetch. Не ослаблять auth ради тестов.
- Unit (DTO, domain, engine); integration (httpx ASGI + реальный отдельный PostgreSQL); security (две customer и две seller учётки, guest, role/owner/nested ID, mass assignment); contract (schema, examples, routes/operation_id/status/headers, generated snapshot diff). Для каждого endpoint positive, boundary, malformed, not-found, auth/role/owner, transaction rollback где применимо; проверять отсутствие мутации при отказе. Не использовать реальные данные, dev volume или production DB.
- После каждого этапа: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy app`, `uv run pytest` из backend; migration upgrade на пустом и предыдущем schema (если менялся); export и проверка OpenAPI; при infra changes реальный Compose readiness. Coverage ≥80% core auth/services/engine как финальный gate, критические ветки явно покрыты. Не заявлять, что команда прошла, если не запускалась.
- Передай отчёт в `contracts/backend-progress.md`: Pn, изменённые файлы, skill/revision, API IDs/схемы/examples, миграции, тесты/команды/результаты, ограничения/ADR, незавершённые planned routes, инструкции frontend (включая `npm run generate:api`). Отсутствие frontend в текущей ветке не означает, что frontend-интеграция проверена. Запрещены скрытые mock success, TODO в завершённых критических use cases, несогласованное расширение MVP.

## P0 — Bootstrap, Docker и contract-first

**Зависимости:** нет.

**Промпт агенту:**

Создай backend scaffold по §3. Организуй `app/main.py`, `api/v1/routers`, dependencies, core, db/models, schemas, repositories, services, recommendation_engine, scripts, migrations, tests/{unit,integration,contracts,security}. Настрой pyproject, lockfile, pytest, Ruff, mypy, CI backend; базовую ревизию Alembic и тестовую инфраструктуру. Не реализуй бизнес-логику.

Создай Dockerfile backend (non-root, pinned image, uv sync --frozen, .dockerignore), `db` PostgreSQL16 и `migrate` one-shot из того же образа; раздели bootstrap, DDL, runtime credentials; app_net/db_net internal, backend/migrate используют db:5432, persistent postgres_data, healthchecks и startup dependencies. В штатном стеке frontend ждёт healthy backend, но **не пиши frontend**: если он ещё отсутствует, подготовь backend-only Compose profile/override или команды запуска db/migrate/backend, не добавляй фиктивный frontend. Сохрани общую топологию, не публикуй backend/DB по умолчанию; debug override только loopback. Reload только development; bind mounts и отдельный .venv volume, resource/pool bounds. Отдельный test Compose project/volume. Миграционный профиль не получает auth secrets. Не удаляй volume без согласия.

Реализуй централизованный config loader, schema validation, безопасную диагностику, документируй `.env.example`, конфиги и workflow. Подготовь typed engine config и versioned rules JSON, пока без алгоритма. Сформируй API DTO и contract-only route skeleton для всех §6–7, полный OpenAPI и registry/examples, включая `GET /health/live` → 200 `{status:"ok"}` без DB, `GET /health/ready` → 200 такой же DTO или 503 при DB/schema mismatch (вне /api/v1). Не выдавай временные бизнес routes за готовые. Утверди контракт с frontend owner, особенно auth cookies/headers, nullable и error details.

### API-контракт этапа

Новых публичных бизнес-endpoints нет; сохранить ранее утверждённые схемы и operation IDs.

### DTO и обязательные правила

### 14.2 Конфигурация: JSON и `.env` (обязательное правило)

**Все изменяемые параметры должны храниться в конфигурационных JSON-файлах или `.env`, а не в исходном коде.** Не хардкодить адреса, порты хоста, credentials, таймауты, TTL, лимиты, коэффициенты алгоритма, параметры логирования, окружения, feature flags и параметры подключения. Константы протокола (имена API endpoints, поля DTO, enum), математические формулы и неизменяемые security invariants — часть контракта/кода, а не произвольные настройки. Пользовательские и бизнес-данные хранятся в PostgreSQL, не в `.env`.

| Файл | Содержимое | Git |
|---|---|---|
| `.env.example` | Полный перечень переменных, безопасные dev defaults, пустые placeholders секретов | да |
| `.env` | Значения окружения, host ports, DSN, параметры запуска и ссылки на секреты | нет |
| `config/backend.json` | Несекретные настройки backend: DB pool, таймауты, лимиты API/валидации, логирование, параметры cookie/TTL и безопасности | да |
| `config/recommendation.json` | Версия настроек engine, scoring weights, beam width, search limit, max parallel jobs и прочие параметры поиска | да |
| `config/requirement_rules.v1.json` | Версионированные правила и коэффициенты Event Requirement Model (§9.2); источник для seed в `requirement_rules` | да |
| `frontend/public/config.json` | Только публичные настройки интерфейса (например `api_base_url`, UI feature flags); не бизнес-правила и не секреты | да |
| `config/*.local.json`, `.env.test`, секретные файлы | Необязательные локальные переопределения/тестовые значения; правила `.gitignore` и `.dockerignore` обязательны | нет |

**Загрузка:** `backend/app/core/config.py` централизует типизированные Pydantic Settings и JSON-модели. JSON монтируется read-only в контейнер backend и, если нужен для миграций, в migrate; пути передаются через `BACKEND_CONFIG_PATH`, `RECOMMENDATION_CONFIG_PATH`, `REQUIREMENT_RULES_PATH`. Порядок приоритета для одного параметра: явная переменная окружения > локальный JSON override (если явно подключён) > основной JSON. `.env` на хосте используется Compose для interpolation; нужные переменные явно передаются конкретному сервису через `environment`/secret mounts, не раздавать весь `.env` всем контейнерам. Для каждого разрешённого ENV override документировать точное имя, JSON key, тип, диапазон и единицы; не поддерживать произвольное слияние неизвестных ключей. Отсутствие обязательного значения, невалидный JSON, неизвестный ключ, несовместимая версия, невалидный secret или конфликт настроек приводят к fail-fast при запуске (без печати секретов). Не использовать тихий fallback на хардкод. Изменения конфигурации применяются при перезапуске; не вводить hot reload для backend config в MVP.

Обязательные группы переменных `.env.example`:

| Группа | Переменные / локальные значения |
|---|---|
| Среда | `APP_ENV=development`, `PUBLIC_ORIGIN=http://localhost:5173`, `FRONTEND_PORT=5173`, `BACKEND_PORT=8000`, `POSTGRES_PORT=5432` (последние два для debug override) |
| Маршрутизация | `FRONTEND_PROXY_TARGET=http://backend:8000`, `ALLOWED_ORIGINS` (JSON array, точный origin), `TRUSTED_PROXIES` (JSON array, только доверенные прокси) |
| PostgreSQL | `POSTGRES_DB=eventkit`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DATABASE_URL`, `MIGRATION_DATABASE_URL` (локально указывают `db:5432`, разные роли; пароли/DSN заполняются локально) |
| Security | `JWT_SECRET_FILE`, `CSRF_SECRET_FILE`, `RATE_LIMIT_SECRET_FILE` (раздельные случайные секреты, mounted read-only); `COOKIE_SECURE=false` только для HTTP development |
| Config files | `BACKEND_CONFIG_PATH=/app/config/backend.json`, `RECOMMENDATION_CONFIG_PATH=/app/config/recommendation.json`, `REQUIREMENT_RULES_PATH=/app/config/requirement_rules.v1.json` |
| Допустимые overrides | `LOG_LEVEL`, `ACCESS_TTL_SECONDS=900`, `REFRESH_TTL_SECONDS=604800`, `SESSION_TTL_SECONDS=2592000`, `RECOMMENDATION_TIMEOUT_SECONDS=3` |

### Тесты, которые необходимо написать

- Loader: приоритет ENV/local/base; неизвестный ключ, отсутствующий secret, неверный тип/диапазон, несовместимая версия, production insecure cookie и wildcard → fail-fast; секреты не в diagnostics.
- `docker compose config --quiet`, build, db/migrate/backend health; ошибочная миграция блокирует startup, readiness 503 при отсутствии DB/revision, liveness независима; restart сохраняет DB; runtime role не может DDL.
- Export OpenAPI без DB/секретов; 55 operation IDs + 2 health routes, все модели/roles/headers/status, examples; stub возвращает 503, не success; schema reproducible.
- Smoke tests lint/typecheck/pytest и Alembic upgrade на чистой DB; тестовые данные изолированы от dev.

### Критерии приёмки

Backend-only стек воспроизводимо запускается, контракт полностью доступен frontend-агенту. Полный frontend Compose/E2E пока не заявлять; отметить запланированные бизнес routes.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P1 — HTTP, DB, валидация и rate limiting

**Зависимости:** P0.

**Промпт агенту:**

Реализуй async engine/session lifecycle, service-level UoW, exception mapping, request-ID, JSON logs, timeout/size guards, strict query/body parser, no-store, exact CORS, security headers и доверенные proxies. Обеспечь контролируемую обработку PG constraint errors. Добавь reusable pagination, version/CAS, owner scope helpers, error DTO, Idempotency-Key parsing (storage/workflow P10), clock injection для тестов. Обработай 428 отдельно от общей матрицы ошибок. Не принимай дубли JSON даже если стандартный parser выбрал бы последнее значение.

PostgreSQL atomic fixed-window UPSERT HMAC bucket keys, 60s windows, API 120/min/IP и 120/min/user; подготовь scopes для auth (P2), recommendations (P10), telemetry (P13). 429 с Retry-After; корректная идентификация IP по trusted proxy; cleanup expired counters, DB unavailable → безопасный отказ. Установи защиту на уровне ASGI до тяжёлого parsing/hash. Не использовать in-memory limiter как единственную защиту. Security headers согласно §10.2; proxy/TLS/CSP для полной SPA передать владельцу frontend/infra, не заявлять их проверенными.

### API-контракт этапа

Новых публичных бизнес-endpoints нет; сохранить ранее утверждённые схемы и operation IDs.

### DTO и обязательные правила

### 10.3 Остальные угрозы и меры

| Угроза | Обязательная защита |
|---|---|
| SQL injection | SQLAlchemy expressions/bindparams, даже для LIKE, literal escape `%`/`_`; whitelist sort enum→column object; запрет f-string SQL и произвольных фильтров; least privilege |
| BOLA/IDOR и privilege escalation | query scope по authenticated owner/company, role dependency, проверка parent-child; не доверять id из body; separate public DTO; тесты на двух customers и двух sellers |
| Mass assignment | Pydantic extra=forbid, явные allowlists, не `setattr` на произвольных ключах; отдельный status endpoint, не принимать is_active/promotion/role |
| Brute force / credential stuffing | rate limit до Argon2: login 10/min IP и 5/min account; register 5/min IP; refresh 20/min IP и 10/min session; generic login error; временный throttling, не вечная блокировка |
| DoS / abuse | body<=64 KiB, query strings<=4 KiB, pagination limits, DB statement timeout 5s, request deadline 10s; rec 5/min/user и max 1 concurrent/user (advisory lock или DB lease, гарантированный release), global bounded worker concurrency; API 120/min/IP и 120/min/user; interactions 30/min/visitor; отказ 429/503 |
| Race / replay | idempotency, versioning, transactions, locks, refresh reuse detection; никаких check-then-write без DB гарантий |
| Secrets / dependency compromise | secret manager/mounted files, .env.example без значений, .env gitignored; lockfiles, audit pip/npm, secret scan, pin CI actions, review skills |
| Information disclosure | explicit DTO, errors without stack, no tokens/passwords/contact data in logs, cache no-store, private DB, generic health |
| CSRF / XSS | §10.2; tests на Origin/header/cookie, render plain text; запрет доверия frontend checks |
| Open redirect / clickjacking | redirect only allowlisted relative local paths, CSP frame-ancestors none; не брать URL из query без проверки |

Rate limiter: PostgreSQL atomic UPSERT fixed-window counters, window 60s, key HMAC scope + canonical subject; proxy coarse IP rate limiting дополнительно. Trusted proxy IP allowlist; игнорировать X-Forwarded-For от внешних клиентов. Параметры initial targets, измерять и настраивать. Cleanup expired auth/idempotency/rate/telemetry records отдельной штатной командой по cron; логировать только aggregates и request_id.

## 11. Валидация frontend / backend

Frontend: React Hook Form + Zod; controlled forms, inline error и disable submit при invalid/pending, но не security boundary. Числа разбирать явно из строк, empty не превращать в 0; деньги из рублей переводить точно в minor (разделение целой/дробной части, до двух знаков, без float*100), back-format для UI. Dropdown использует справочники. Для дат — city timezone, не допускается past start, cross-field format/type, required min/max, valid enum/email/UUID, password length, unique codes, availability end>start, количество положительно. Схемы форм используют generated wire type через compile checks, не создают собственный контракт. Backend ошибки 422 маппить на поля, 409 отображать с перезагрузкой/пересчётом, 401 — §10, network error — retry только безопасного GET или idem POST с тем же ключом, не повторять mutation автоматически без идемпотентности.

Backend: Pydantic v2 `ConfigDict(extra="forbid")` для nested body models, strict ints/bools (не принимать строки/float/bool за int), constrained strings/enums/lists, email-validator, UUID и RFC3339 aware datetime; при JSON datetime разрешена строка, не Unix timestamp. Query/path HTTP строки парсить явно с проверкой диапазонов, не применять strict int к query strings. Reject unknown query params через query models `extra=forbid`; reject duplicate scalar query keys. Validate content size, non-finite numeric, invalid JSON, duplicate JSON keys (если parser настроен, обязательный reject для security-sensitive inputs; реализовать общий parser guard). No coercion из list/dict в строку. Normalization до checks (trim обычных текстов, lowercase email), запрет NUL и управляющих символов кроме newline/tab в многострочных описаниях; password отдельные правила без trim.

| Поле/правило | Frontend | Backend authoritative |
|---|---|---|
| email/password/name | формат, длина, обязательность | те же + uniqueness normalized email, hash, byte limit, rate limit |
| city_id/type/format | select и допустимые сочетания | active city FK, enum, allowed pair |
| starts_at/duration | future, 60..1440, step 30 | aware timestamp, UTC, future≤365d, timezone conversion, бизнес-валидация на create/изменение даты и generate |
| guests_count/budget | int 1..1000, positive minor | strict int/range, safe money, проверка цены комплекта |
| requirements | checkbox, priority, no duplicates | whitelist codes, 0..20, merge базовых правил только engine |
| listing price/stock/capacity | positive, bounds | DTO+DB checks, ownership, city scope, category/kind/units constraints, no hidden extra fields |
| availability | starts<ends | aware, overlap exclusion, owner scope, parent version |
| inquiry | contact fields, confirmation, button disabled | owner/run/bundle/expiry/version/availability/budget, atomic idempotent write |
| status / promotion | показывать разрешённые actions | state machine, RBAC, transactional validation |

PATCH: получить текущую запись в owner scope, merge только переданные поля (`model_dump(exclude_unset=True)`), повторно валидировать итоговый Write DTO и domain constraints, потом commit. Для старого event past-start разрешён PATCH title/не-временных полей при неизменном starts_at, но generate/inquiry запрещены. Unique/check violation переводить в контролируемый 409 или 422 (на основе конкретного constraint), не показывать DB exception. Ошибки нормализации не включают исходный password/token.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| rate_limit_buckets | bucket_key (HMAC of scope/IP/account), window_start, count; composite PK(bucket_key,window_start); cleanup expired |

### Тесты, которые необходимо написать

- 400 malformed JSON/duplicate keys, 415 wrong content type, 413 oversized stream, query limits/unknown/duplicate keys, 422 nested extra, wrong numeric/bool, timezone; 401/403/404/409/428/429/500/503 с ErrorResponse.
- Request-ID генерируется/валидируется и совпадает с body/header; no sensitive logs; unexpected error не раскрывает детали; 204 empty.
- Concurrent atomic rate limit (несколько sessions/instances), Retry-After, window boundary, IP spoofing via untrusted XFF, HMAC key без raw PII, rollback/timeout.
- CAS concurrent updates (один выигрывает), pool release при exception/cancellation, migration constraints; CORS preflight allow/deny.

### Критерии приёмки

Общие middleware/dependencies готовы для всех последующих routes; DB limiter и error contract подтверждены тестами.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P2 — Регистрация, вход, refresh, CSRF, профиль

**Зависимости:** P1.

**Промпт агенту:**

Реализуй auth routes и RBAC dependency. Register без session, email normalized UNIQUE, роль immutable; login generic INVALID_CREDENTIALS, dummy verify неизвестного email, Argon2id и bounded crypto pool. Access JWT HS256 issuer/audience/claims, session active DB check при каждом запросе. Opaque refresh digest и rotation под lock family+token; replay отзывает всю family с commit даже при 401. Logout cookie + CSRF, optional valid Bearer session revoke, идемпотентный. CSRF signed double-submit с anonymous signed context/session binding, exact Origin, header-cookie comparison, 1h TTL; обновлять CSRF после login/refresh по отдельному getCsrf. Cookie attributes и dev names как в §10.1/10.2. /me read/update только name. Все user private responses no-store. Лимиты до Argon2: login 10/min IP и 5/min account; register 5/min IP; refresh 20/min IP и 10/min session; cleanup после family expiry.

Не реализуй email verification/password reset/MFA как заглушки; это отдельный public-launch gate. Frontend handoff: getCsrf → login/register/refresh/logout, refresh cookie invisible to JS, memory access, один coordinated retry, Origin и X-CSRF-Token, Web Locks; в backend не ослаблять reuse detection.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| POST /auth/register | register | P | RegisterRequest → UserRead 201 | auth/Register |
| POST /auth/login | login | P | LoginRequest → AuthResponse 200 + refresh cookie | auth/Login |
| POST /auth/refresh | refresh | P + cookie + CSRF | — → AuthResponse 200 + rotated cookie | api/authTransport |
| POST /auth/logout | logout | P + cookie/CSRF | — → 204 + clear cookie | auth/Logout |
| GET /auth/csrf | getCsrf | P | — → `{csrf_token}` 200 + CSRF cookie | api/authTransport |
| GET /me | getMe | A | — → UserRead 200 | auth/Profile |
| PATCH /me | updateMe | A | UserPatch → UserRead 200 (без If-Match, только name) | auth/Profile |

### DTO и обязательные правила

- `RegisterRequest={name: string(2..100), email: email(<=254), password: string(12..128 characters, <=512 UTF-8 bytes), role: Role}`. Не trim и не нормализовать пароль. Email trim + lowercase (единая политика приложения). `LoginRequest={email,password}`. `UserRead={id,name,email,role,created_at}`. `UserPatch={name?}`. `AuthResponse={access_token,token_type:"bearer",expires_in:900,user:UserRead}`. Refresh token никогда не находится в JSON.

Использовать JWT только для access. Refresh — непрозрачный криптографически случайный секрет (не требуется JWT для refresh), 32 случайных байта или больше, URL-safe, в БД SHA-256 digest (высокоэнтропийный токен, не пользовательский пароль). Выбор opaque refresh позволяет просто отзывать и отслеживать повторное использование. Access HS256 для единственного issuer/validator внутри монолита, секрет ≥32 случайных байт, не общий с CSRF или rate limiting. При разделении сервисов рассмотреть asymmetric signing. PyJWT фиксированный allowlist algorithms=[HS256], обязательные `iss=eventkit`, `aud=eventkit-api`, `sub=user UUID`, `sid=session UUID`, `jti=UUID`, `iat`, `nbf`, `exp`, `typ=access` (payload), `role` (не окончательный источник разрешений). 15 минут TTL; leeway до 30 sec, reject missing claims, wrong issuer/audience/type/algorithm/signature, future iat, invalid UUID. Не принимать alg=none; JWT подписан, не зашифрован; не помещать PII, контакты, пароли. Auth dependency каждый запрос проверяет активного пользователя, session not revoked, family expiry, актуальную роль в БД; при несовпадении claims reject 401. Logout/disable отзывает сессию немедленно.

Пароли: Argon2id через `pwdlib` (настройки benchmark и не ниже OWASP 19 MiB, t=2, p=1; допускается более сильный профиль), уникальная соль генерируется библиотекой; хранить encoded hash только. verify_and_update при login, не логировать, не возвращать в DTO. Для отсутствующего email выполнить dummy Argon2 verify, ответ login всегда generic INVALID_CREDENTIALS. Ограничить число одновременных hash operations, вынести blocking crypto в bounded threadpool. Не SHA-256/bcrypt-by-default для нового password store; bcrypt лишь возможная миграция legacy, которой в проекте нет. Ограничение на пароль (§6) против DoS; без обязательных «одна цифра/символ» и без скрытого усечения. Проверка известных скомпрометированных паролей — локальный список при наличии, не передавать пароль стороннему сервису.

- Login создаёт session family, выдаёт access в JSON, refresh в cookie `__Secure-eventkit_refresh` с HttpOnly, Secure, SameSite=Strict, Path=/api/v1/auth, без Domain, Max-Age не больше 7 дней. Family absolute TTL 30 дней; каждый refresh TTL=min(7d, remaining family). Dev локальный HTTPS предпочтителен, иначе отдельное dev-only имя cookie без префикса и Secure=false, конфиг запрещён в prod.

Cookie auth endpoints (`login/register/refresh/logout`) требуют `X-CSRF-Token` и проверенный Origin из allowlist; если Origin отсутствует, для browser write — reject. `GET /auth/csrf` выдаёт подписанный double-submit token (random nonce + HMAC, bound to session id при refresh cookie, иначе к anonymous CSRF context, отдельный secret), JSON `csrf_token`, cookie `__Host-eventkit_csrf` Secure, HttpOnly, SameSite=Strict, Path=/, без Domain; frontend хранит значение JSON в памяти. Backend проверяет подпись, срок (1h), constant-time равенство header и cookie и binding к session/anonymous context. Anonymous context — серверный signed cookie отдельного имени с теми же атрибутами; генерировать криптографически, не доверять произвольному client value. При login/refresh (session rotation) обновлять CSRF через getCsrf после успешной смены session, перед следующей cookie mutation; если expired — getCsrf и один retry только при CSRF_FAILED. `getCsrf` может повторно отдавать существующий valid token, чтобы не конфликтовать с другими вкладками; auth calls и getCsrf координируются тем же Web Lock. Любой token-bearing endpoint кроме auth принимает access только через `Authorization: Bearer ...`, не cookie; CSRF не заменяет авторизацию. Cross-site requests блокируются SameSite + Origin + header, не полагаться на один механизм. Не вводить cookie auth для бизнес endpoints. Login/register принимают только application/json; proxy и app проверяют content type.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| users | id, name, email normalized UNIQUE, password_hash TEXT, role CHECK, is_active bool, created_at, updated_at |
| auth_sessions | id (sid), user_id FK, family_expires_at, revoked_at nullable, created_at; index(user_id,revoked_at) |
| refresh_tokens | id, session_id FK, token_hash BYTEA UNIQUE, expires_at, used_at nullable, created_at; хранить used tokens до family expiry |

### Тесты, которые необходимо написать

- Register оба role, 201 без session; duplicate normalized email (включая concurrent), password 12/128 chars и 512 bytes, no trim, extra role/is_active в patch rejected; hash не plaintext.
- Login success cookie/JSON; wrong password/nonexistent/inactive, rate before hashing, dummy verify, no PII/hash in responses; cookie flags/path/TTL prod vs dev.
- JWT expired, wrong alg/iss/aud/typ/signature, missing claims, future iat, invalid UUID, role mismatch, revoked/inactive family; bearer challenge.
- CSRF absent/mismatch/expired/wrong Origin/missing Origin/wrong binding, bad signed anonymous context, same valid token reuse; refresh rotates; concurrent reuse revokes family even after error; absolute expiry; logout twice and immediate access invalidation; other user's session not revoked.
- /me name-only patch, guest denial, no-store; real PG unique and row locks.

### Критерии приёмки

E01 backend и auth security cases проходят; frontend получает точные JSON/cookie/header examples.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P3 — Справочники и компания продавца

**Зависимости:** P2.

**Промпт агенту:**

Реализуй активные cities и ReferenceRead; seed Москва UUID из §6, timezone Europe/Moscow; enum/allowed_formats как контракт. Customer и seller не могут изменять справочник. Создай company только от authenticated seller; owner_id выводить из token/DB, одна компания по unique owner_id; проверить active city_ids, E.164, normalized email, список уникальных городов, PATCH full merge/CAS.

Ограничение изменения city_ids: после P4 нельзя исключить город неархивированной venue/offer; до P4 таблиц может ещё не быть. Зафиксируй совместный invariant и в P4 дополни проверку под company lock и regression tests. PublicCompanyRead не раскрывает owner/contact/internal analytics. Для seller routes кроме company — общий dependency COMPANY_REQUIRED (409).

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| GET /reference | getReference | P | — → ReferenceRead 200 | shared/reference |
| GET /seller/company | getSellerCompany | S | — → CompanyRead 200 / 404 | seller/Company |
| POST /seller/company | createCompany | S | CompanyWrite → CompanyRead 201 | seller/Company |
| PATCH /seller/company | updateCompany | S | partial CompanyWrite → CompanyRead 200 | seller/Company |

### DTO и обязательные правила

| Тип | Значения |
|---|---|
| Role | customer, seller |
| EventType | conference, birthday, corporate |
| EventFormat | talks, banquet, party, workshop, networking |
| Category | venue, av, furniture, catering |
| OfferKind | product, service |
| PriceUnit (venue) | hour, day |
| PriceUnit (offer) | item, hour, day, person, flat |
| ListingStatus | draft, published, archived |
| AvailabilityStatus | available, unavailable, unknown |
| RequirementCode | chairs, tables, projector, screen, microphone, sound_system, wifi, catering, video_recording, lighting |
| Priority | required, optional |
| BundleStrategy | cheapest, balanced, fewer_suppliers |
| InquiryItemStatus | pending, accepted, rejected, cancelled |
| InquiryStatus | pending, partial, accepted, rejected, cancelled |

`CityRead={id, name, timezone}` (IANA timezone, Москва — Europe/Moscow); `GET /reference` возвращает `cities`, `event_types`, `event_formats`, `categories`, `requirement_codes`, `allowed_formats` (map EventType → EventFormat[]), `currency:"RUB"`. UI локализует enum. Допустимые форматы: conference=talks/workshop/networking; birthday=banquet/party; corporate=talks/banquet/party/workshop/networking. Справочник поддерживается backend seed; не дублировать списки вручную в UI.

- `CompanyWrite={name:2..160,description:0..3000,contact_email:email,contact_phone?:string nullable(<=32),city_ids:UUID[1..20] unique}`. `CompanyRead=EntityMeta+CompanyWrite`; `PublicCompanyRead={id,name,description,city_ids}`. Телефон — проверяемый формат E.164 (+ и до 15 цифр), email контакта не виден анонимам. PATCH по whitelist, `version` передаётся через If-Match, не в body.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| cities | id, name, timezone, is_active, UNIQUE(name) |
| companies | id, owner_id FK users UNIQUE, name, description, contact_email, contact_phone nullable, version, timestamps |
| company_cities | company_id, city_id; composite PK |

### Тесты, которые необходимо написать

- Reference guest, exact enum и pairs, active-only cities, deterministic seed twice, timezone IANA.
- Seller company create/read/patch, duplicate create race, invalid/duplicate/inactive city, contact phone/email, empty patch, nullable phone, version mismatch/absence, customer/guest denied.
- Два sellers: чужой owner недоступен, mass assignment rejected; PublicCompanyRead only allowed fields; migration FK/unique.

### Критерии приёмки

Reference и собственная компания готовы; проверка city shrink с listings явно передана P4.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P4 — Seller CRUD площадок, оборудования и услуг

**Зависимости:** P3.

**Промпт агенту:**

Реализуй venue и offer как отдельные агрегаты, shared validation без копирования public DTO. Draft при create, published только после проверки полного Write DTO, переходы по whitelist, archived terminal, no hard delete. Все seller routes scoped by company. Для status endpoint только {status}; версионирование каждого изменения. City membership проверять под company lock; изменение городов компании не исключает города неархивированных listings, защити race с create/update listing. Не изменять цены в уже сохранённых заявках. Фильтры seller status, pagination newest. Открытая карточка в будущих public routes только published.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| GET /seller/venues | listSellerVenues | S | — → Page<VenueRead> 200 | seller/VenueList |
| POST /seller/venues | createVenue | S | VenueWrite → VenueRead 201 | seller/VenueEditor |
| GET /seller/venues/{venue_id} | getSellerVenue | S | — → VenueRead 200 | seller/VenueEditor |
| PATCH /seller/venues/{venue_id} | updateVenue | S | partial VenueWrite → VenueRead 200 | seller/VenueEditor |
| POST /seller/venues/{venue_id}/status | setVenueStatus | S | `{status:ListingStatus}` → VenueRead 200 | seller/VenueEditor |
| GET /seller/offers | listSellerOffers | S | — → Page<OfferRead> 200 | seller/OfferList |
| POST /seller/offers | createOffer | S | OfferWrite → OfferRead 201 | seller/OfferEditor |
| GET /seller/offers/{offer_id} | getSellerOffer | S | — → OfferRead 200 | seller/OfferEditor |
| PATCH /seller/offers/{offer_id} | updateOffer | S | partial OfferWrite → OfferRead 200 | seller/OfferEditor |
| POST /seller/offers/{offer_id}/status | setOfferStatus | S | `{status:ListingStatus}` → OfferRead 200 | seller/OfferEditor |

### DTO и обязательные правила

`IncludedItem={code:RequirementCode,quantity:int(1..10000)}`; единицы измерения заданы справочником потребностей, unique code. Для catering quantity означает число гостей, video_recording — число часов, остальные — штуки/функциональные единицы.

`VenueWrite={title:2..160,description:0..3000,city_id,address:3..250,capacity:int(1..10000),price_minor:int(1..100000000000),price_unit:hour|day,formats:EventFormat[1..5],included_items:IncludedItem[0..30],power_watts:int(0..1000000),external_catering_allowed:bool,setup_buffer_minutes:int(0..360),teardown_buffer_minutes:int(0..360)}`. Мощность — доступный резерв для внешнего оборудования. Buffers — обязательное время до/после мероприятия, резервируемое в календаре площадки и учитываемое для монтажных работ. `VenueRead=EntityMeta+VenueWrite+{company:PublicCompanyRead,status:ListingStatus}`.

`OfferWrite={title:2..160,description:0..3000,kind:OfferKind,category:av|furniture|catering,city_ids:UUID[1..20],price_minor:int(1..100000000000),price_unit:item|hour|day|person|flat,quantity_available:int(1..10000),provides:IncludedItem[1..10],power_watts:int(0..1000000),delivery_minor:int(0..100000000000),setup_minutes:int(0..360),teardown_minutes:int(0..360)}`. `provides` задаёт покрытие **одной единицы исполнения**, не всего склада; правила единиц в §9. `quantity_available` — число одновременно доступных единиц исполнения; для price_unit person — максимальное число обслуживаемых гостей, для time/flat — число параллельных исполнений. MVP не резервирует stock автоматически. `OfferRead=EntityMeta+OfferWrite+{company:PublicCompanyRead,status:ListingStatus}`.

Допустимые codes по категориям: av=projector,screen,microphone,sound_system,video_recording,lighting; furniture=chairs,tables; catering=catering. Wi-Fi — только инфраструктура площадки. Catering `price_unit=person` и `provides=[{code:catering,quantity:1}]`; video_recording — отдельное hourly service, `provides=[{code:video_recording,quantity:1}]`; для прочих codes `price_unit=item|hour|day|flat` и количество означает штуки или единицы комплекта; один offer не смешивает video_recording/catering с другими codes. `kind=product` только av/furniture, услуги — в любых категориях подрядчиков. Цена — полная конечная ставка поставщика, доставка отдельна; включённые позиции площадки не оплачиваются повторно. City IDs площадок/предложений должны входить в города компании.

Публичный каталог видит только published; seller видит все свои записи. Создание — draft. Переходы draft→published, published→draft, draft/published→archived; archived терминальный; soft archive, никаких hard delete. Снятие публикации/изменение цены не переписывает уже отправленную заявку.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| venues | id, company_id FK, city_id FK, title, description, address, capacity, price_minor BIGINT, price_unit, power_watts, external_catering_allowed, setup_buffer_minutes, teardown_buffer_minutes, status, version, timestamps |
| venue_formats | venue_id, format; composite PK |
| venue_included_items | venue_id, code, quantity; PK(venue_id,code) |
| offers | id, company_id FK, title, description, kind, category, price_minor BIGINT, price_unit, quantity_available, power_watts, delivery_minor BIGINT, setup_minutes, teardown_minutes, status, version, timestamps |
| offer_cities | offer_id, city_id; composite PK |
| offer_provides | offer_id, code, quantity; PK(offer_id,code) |

### Тесты, которые необходимо написать

- CRUD обеих сущностей, valid product/service combinations, все границы capacity/price/power/stock/buffers, integer strict, unique formats/codes/cities; E.164/company prerequisite.
- Reject Wi-Fi external, wrong category/code, catering non-person or wrong provides, video mixed with other codes/non-hour/non-service; negative/zero money except allowed delivery, price_unit restrictions.
- Draft → published → draft/archived, запрещённые переходы и update archived policy согласовать по контракту; no hard delete; If-Match, ETag; concurrent update/status.
- Seller A не читает/изменяет seller B; customer/guest denied; company city shrink conflict и concurrency с listing create; DB checks/composite PK/FK.

### Критерии приёмки

Seller может публиковать корректные карточки; company city invariant реализован и проверен.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P5 — Календарь доступности

**Зависимости:** P4.

**Промпт агенту:**

Реализуй интервалы площадок и offers, полуоткрытые [start,end), duration ≤366 дней, только available/unavailable, unknown вычисляется. Интервалы immutable, delete+create; create/delete lock parent listing и повышают его version, delete проверяет If-Match версии интервала; parent-child scoped. Сортировать starts_at asc,id; exclusion constraint btree_gist гарантирует отсутствие overlap даже в race; adjacent intervals допустимы. Напиши pure helper для available/unavailable/unknown (полное покрытие смежными available; любое unavailable пересечение исключает). Не считать календарь резервом stock и не обещать бронирование.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| GET /seller/venues/{venue_id}/availability | listVenueAvailability | S | — → Page<AvailabilityRead> 200 | seller/Calendar |
| POST /seller/venues/{venue_id}/availability | createVenueAvailability | S | AvailabilityWrite → AvailabilityRead 201 | seller/Calendar |
| DELETE /seller/venues/{venue_id}/availability/{interval_id} | deleteVenueAvailability | S | — → 204 | seller/Calendar |
| GET /seller/offers/{offer_id}/availability | listOfferAvailability | S | — → Page<AvailabilityRead> 200 | seller/Calendar |
| POST /seller/offers/{offer_id}/availability | createOfferAvailability | S | AvailabilityWrite → AvailabilityRead 201 | seller/Calendar |
| DELETE /seller/offers/{offer_id}/availability/{interval_id} | deleteOfferAvailability | S | — → 204 | seller/Calendar |

### DTO и обязательные правила

`AvailabilityWrite={starts_at,ends_at,status:available|unavailable}`; `AvailabilityRead=EntityMeta+AvailabilityWrite`. Интервалы полуоткрытые `[start,end)`, ends_at > starts_at, максимум 366 дней, нельзя пересекать интервалы одной карточки. Отсутствие покрытия = unknown. Для MVP календарь площадки/предложения общий на всю карточку (не отдельные единицы склада). Unavailable на любом пересечении — исключить, available только при полном покрытии интервала (в том числе смежными available интервалами), иначе unknown. Календарь учитывается в рекомендациях, но не равен реальной гарантии наличия.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| venue_availability / offer_availability | id, venue_id / offer_id FK, starts_at, ends_at, status, version, timestamps; CHECK end>start, no overlap via EXCLUDE USING gist (listing_id WITH =, tstzrange(starts_at,ends_at,'[)') WITH &&), btree_gist migration |

### Тесты, которые необходимо написать

- Create/list/delete оба listing types, UTC offsets, invalid/naive start/end, zero duration, >366d, touching boundaries.
- PG exclusion overlap и concurrent inserts, один commit, другой controlled conflict; adjacent intervals success; parent version increment, rollback on failure; nested чужой interval через свой listing 404.
- Helper: complete coverage single/multiple adjacent, gap → unknown, no data → unknown, unavailable intersection → unavailable, outside/edge touch no overlap.
- If-Match missing/stale, owner/role/company checks, pagination ordering.

### Критерии приёмки

Календари согласованы с версионированием карточек; helper переиспользуется движком и revalidation.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P6 — Публичный каталог и избранные площадки

**Зависимости:** P5.

**Промпт агенту:**

Реализуй published-only каталог, detail, search, filters и favorites. Guest разрешён каталог, customer-only favorites. PublicCompanyRead не содержит owner или contact. Query strict whitelist: venues city_id,guests_count,format,max_price_minor,q; offers city_id,category,kind,max_price_minor,q; q≤100 literal title substring (escape %/_), max_price_minor — ставка, не total. limit/offset/sort newest|price_asc|price_desc, favorites newest only, stable ID tie-break. PUT/DELETE favorite идемпотентны; добавлять только published; скрывать draft/archived в favorites, сохранить возможность удаления собственной связи. Не добавлять telemetry автоматически в GET, отдельный endpoint P13.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| GET /venues | listVenues | P | — → Page<VenueRead> 200 | catalog/VenueList |
| GET /venues/{venue_id} | getVenue | P | — → VenueRead 200 | catalog/VenueDetail |
| GET /offers | listOffers | P | — → Page<OfferRead> 200 | catalog/OfferList |
| GET /offers/{offer_id} | getOffer | P | — → OfferRead 200 | catalog/OfferDetail |
| GET /favorites/venues | listFavorites | C | — → Page<VenueRead> 200 | events/Favorites |
| PUT /favorites/venues/{venue_id} | addFavorite | C | — → 204 | catalog/FavoriteButton |
| DELETE /favorites/venues/{venue_id} | removeFavorite | C | — → 204 | catalog/FavoriteButton |

### DTO и обязательные правила

`IncludedItem={code:RequirementCode,quantity:int(1..10000)}`; единицы измерения заданы справочником потребностей, unique code. Для catering quantity означает число гостей, video_recording — число часов, остальные — штуки/функциональные единицы.

`VenueWrite={title:2..160,description:0..3000,city_id,address:3..250,capacity:int(1..10000),price_minor:int(1..100000000000),price_unit:hour|day,formats:EventFormat[1..5],included_items:IncludedItem[0..30],power_watts:int(0..1000000),external_catering_allowed:bool,setup_buffer_minutes:int(0..360),teardown_buffer_minutes:int(0..360)}`. Мощность — доступный резерв для внешнего оборудования. Buffers — обязательное время до/после мероприятия, резервируемое в календаре площадки и учитываемое для монтажных работ. `VenueRead=EntityMeta+VenueWrite+{company:PublicCompanyRead,status:ListingStatus}`.

`OfferWrite={title:2..160,description:0..3000,kind:OfferKind,category:av|furniture|catering,city_ids:UUID[1..20],price_minor:int(1..100000000000),price_unit:item|hour|day|person|flat,quantity_available:int(1..10000),provides:IncludedItem[1..10],power_watts:int(0..1000000),delivery_minor:int(0..100000000000),setup_minutes:int(0..360),teardown_minutes:int(0..360)}`. `provides` задаёт покрытие **одной единицы исполнения**, не всего склада; правила единиц в §9. `quantity_available` — число одновременно доступных единиц исполнения; для price_unit person — максимальное число обслуживаемых гостей, для time/flat — число параллельных исполнений. MVP не резервирует stock автоматически. `OfferRead=EntityMeta+OfferWrite+{company:PublicCompanyRead,status:ListingStatus}`.

Допустимые codes по категориям: av=projector,screen,microphone,sound_system,video_recording,lighting; furniture=chairs,tables; catering=catering. Wi-Fi — только инфраструктура площадки. Catering `price_unit=person` и `provides=[{code:catering,quantity:1}]`; video_recording — отдельное hourly service, `provides=[{code:video_recording,quantity:1}]`; для прочих codes `price_unit=item|hour|day|flat` и количество означает штуки или единицы комплекта; один offer не смешивает video_recording/catering с другими codes. `kind=product` только av/furniture, услуги — в любых категориях подрядчиков. Цена — полная конечная ставка поставщика, доставка отдельна; включённые позиции площадки не оплачиваются повторно. City IDs площадок/предложений должны входить в города компании.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| favorites | user_id, venue_id, created_at; PK(user_id,venue_id) |

### Тесты, которые необходимо написать

- Published vs draft/archived visibility/detail 404, guest access, response projection no contacts/owner.
- Каждый filter, комбинации, q with %/_/SQL-like text, invalid/duplicate/unknown query, pagination total/limit/offset and sort ties.
- Favorite add/remove repeat and concurrent PUT (single composite PK), nonpublished/unknown venue, independent customers, role denial; archive hides favorite.
- GET read-only, no hidden impressions writes; E02 backend published visibility.

### Критерии приёмки

Каталог и избранное готовы для UI; не реализована лишняя логика поиска комплекта в каталоге.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P7 — CRUD мероприятий заказчика

**Зависимости:** P6.

**Промпт агенту:**

Реализуй create/list/get/update customer-only, event requirements normalized, ownership, active city and allowed type/format, future start ≤365 days, duration step 30, UTC ends_at server calculated. PATCH merge и revalidate, если starts_at не меняется, разрешить невременные изменения прошедшего event; generate/inquiry потом запрещены. Смена city не пересчитывает instant автоматически. version увеличивается; old recommendation runs остаются historical (P10). Не хранить derived requirements в пользовательском input: пустой array допустим.

DELETE event требует проверки любых pending/accepted inquiry items, поэтому оставь его contract-only до P12 (после schema inquiries). Добавь deleted_at и фильтры owner scope сразу; никаких временных DELETE без проверки.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| POST /events | createEvent | C | EventWrite → EventRead 201 | events/EventForm |
| GET /events | listEvents | C | — → Page<EventRead> 200 | events/EventList |
| GET /events/{event_id} | getEvent | C | — → EventRead 200 | events/EventDetail |
| PATCH /events/{event_id} | updateEvent | C | EventPatch → EventRead 200 | events/EventForm |

### DTO и обязательные правила

`EventWrite={title:2..120,city_id:UUID,event_type:EventType,format:EventFormat,starts_at:datetime,duration_minutes:int(60..1440, step 30),guests_count:int(1..1000),budget_minor:int(1..100000000000),requirements:RequirementInput[] (0..20)}`. `RequirementInput={code:RequirementCode,priority:Priority}` без дублей. Пустой массив разрешён: движок сформирует базовые потребности автоматически. `EventRead=EntityMeta+EventWrite+{ends_at:datetime}`; `ends_at` вычисляется сервером. `EventPatch=partial EventWrite` без null; требуется If-Match. Сохранённое мероприятие может оказаться в прошлом, но новый старт / подбор / заявка — только будущее, максимум 365 дней вперёд. При изменении города проверять timezone представления, не менять время автоматически. Дата UI конвертируется с использованием timezone города, а не браузера.

```json
{
  "title": "Конференция команды",
  "city_id": "10000000-0000-4000-8000-000000000001",
  "event_type": "conference",
  "format": "talks",
  "starts_at": "2027-03-15T10:00:00+03:00",
  "duration_minutes": 480,
  "guests_count": 70,
  "budget_minor": 25000000,
  "requirements": [{"code":"video_recording","priority":"optional"},{"code":"wifi","priority":"required"}]
}
```

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| events | id, customer_id FK users, city_id FK, title, event_type, format, starts_at, duration_minutes, guests_count, budget_minor BIGINT, version, deleted_at nullable, timestamps |
| event_requirements | event_id FK, code, priority; PK(event_id,code) |

### Тесты, которые необходимо написать

- Valid events for all pairs, forbidden pairs, inactive city; guests 1/1000, budget 1/max, duration 60/1440 + step, strict numbers, unique requirement codes.
- Frozen clock: past/now/future/365d edges, offset conversion and ends_at, invalid timezone/no offset, PATCH past title allowed/new invalid start denied.
- Owner isolation, seller/guest forbidden, deleted excluded, empty patch/null/unknown field, ETag/CAS concurrent update; atomic requirements replacement rollback.

### Критерии приёмки

Четыре event routes работают; DELETE явно остаётся planned P12.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P8 — Recommendation Engine: домен, требования, совместимость и стоимость

**Зависимости:** P7 (чистые unit tests не требуют API).

**Промпт агенту:**

Реализуй pure module `types.py`, `requirements.py`, `eligibility.py`, `compatibility.py`, `pricing.py`. Immutable frozen dataclasses/tuples, никаких FastAPI/ORM, файлов, сети, wall clock/random, ПДн; service later maps snapshots. Типы и интерфейсы строго §9.1. Конфигурация immutable, правила versioned seed. `derive_requirements` объединяет базовые и пользовательские needs по max quantity/strongest priority, deterministic reasons. `evaluate_venue` учитывает hard filters и включённое; Wi-Fi только venue, missing required допускает внешний offer кроме невозможного Wi-Fi. `evaluate_bundle` проверяет полный набор и расчёт, не выбирает strategy (P9). Реализуй все правила eligibility, stock, calendar, cumulative power, buffers, external catering, multi-provide, отсутствие лишних закупок. При проверке итогового комплекта у каждой выбранной строки должна быть польза для исходного/остаточного дефицита по правилам §9, не считать неизбежный surplus комплекта ошибкой. Не путать quantity, billing_units, coverage.

Seed `requirement_rules` из `config/requirement_rules.v1.json`, immutable versions, formula whitelist без eval, idempotent and transactional, conflict on changed content under same version. Engine receives rules and config, no DB access. Availability helper из P5 разместить в domain-neutral модуле или перенести без HTTP/ORM зависимостей.

### API-контракт этапа

Новых публичных бизнес-endpoints нет; сохранить ранее утверждённые схемы и operation IDs.

### DTO и обязательные правила

### 9.1 Интерфейс модуля

В `recommendation_engine/types.py` — frozen dataclasses / immutable domain models, отдельные от Pydantic HTTP DTO; tuples для коллекций. Входные модели содержат значения из §6, UUID, UTC datetimes и int minor, без DB connections, secrets и PII. Сервис преобразует ORM snapshots → domain inputs, результат → API schemas и immutable DB snapshot.

```python
# Сигнатуры, не готовая реализация

def derive_requirements(event: EventSpec, rules: tuple[RequirementRule, ...]) -> tuple[Requirement, ...]: ...
def evaluate_venue(event: EventSpec, venue: VenueSpec, requirements: tuple[Requirement, ...]) -> VenueEvaluation: ...
def evaluate_bundle(event: EventSpec, venue: VenueSpec, requirements: tuple[Requirement, ...], selections: tuple[OfferSelection, ...]) -> BundleEvaluation: ...
def generate(input: RecommendationInput) -> RecommendationResult: ...
```

`RecommendationInput={event,venues,offers,rules,selected_venue_id|null,max_bundles,algorithm_version}`; VenueSpec и OfferSpec включают availability intervals, company_id, version, все технические поля и published status. `RecommendationResult={bundles,diagnostics}`; bundle не генерирует persistence UUID и timestamps, их присваивает сервис. `OfferSelection={offer_id,quantity}`; price/capacity/coverage derives from catalog. `VenueEvaluation={eligible,reason_codes,requirements,availability,venue_cost_minor}`. `BundleEvaluation={eligible,reason_codes,coverage,unfulfilled_optional,total_minor,supplier_count,availability,score,lines}`. Движок детерминирован для одинакового snapshot, не обращается к часам, сети, random. Для timestamps/expiration сервис передаёт `now`, проверяя только до вычисления. Версия правил входит в `algorithm_version` (например `rules-1/engine-1`).

### 9.2 Event Requirement Model (seed rules v1)

Правила агрегируются по code: max quantity, priority required сильнее optional, причины объединяются в фиксированном порядке. Пользовательский флаг добавляет или повышает приоритет; не может понизить обязательную базовую потребность. quantity определяется правилами, UI задаёт code/priority. Для code без соответствующего правила используем default quantity: chairs=guests_count; tables=ceil(guests_count/6); catering=guests_count; video_recording=ceil(duration_minutes/60); microphone=1; остальные=1. Функциональные единицы Wi-Fi/звук/свет означают наличие одной системы, не качество сервиса.

| Условие | Потребности (R=required, O=optional) |
|---|---|
| Все типы | chairs=guests R |
| conference | wifi=1 R, projector=1 R, screen=1 R, microphone=1 R, sound_system=1 R |
| conference + talks | microphone=2 R, catering=guests O |
| conference + workshop | tables=ceil(guests/6) R |
| birthday | sound_system=1 O, catering=guests O |
| corporate | sound_system=1 R, microphone=1 O |
| banquet (любой тип) | tables=ceil(guests/6) R, catering=guests R |
| party | lighting=1 O |

Пример rule: `conference/talks/microphone`, formula=fixed, base_quantity=2, priority=required, reason_code=TALKS_QA; сообщение «Два микрофона нужны для выступлений и вопросов из зала». Формулы fixed, guests, ceil_guests_divisor, ceil_hours. Для пропущенного user-only code — объяснение USER_REQUIREMENT. Хранить эти правила в `requirement_rules`, seed immutable version, не исполнять произвольные expressions. Выбор weights и правил — предлагаемый MVP baseline, не результат исследования/обучения; дальнейшая калибровка только по данным тестирования.

### 9.3 Стадии расчёта

### 9.4 Ценообразование (int minor)

Для venue: quantity=1; billing_units=ceil(duration_minutes/60) при hour, ceil(duration_minutes/1440) при day (MVP фиксирует сутки как 24 часа, не календарные даты). Для внешних offer, quantity — положительное целое, не больше stock. При item/flat/person billing_units=1; hour/day — ceil длительности мероприятия в соответствующих единицах. Монтажные buffers не тарифицируются отдельно в MVP. Для hourly video_recording одна единица исполнения = один оператор на все мероприятие; coverage video_recording=quantity*billing_units, price per hour; для остальных time-based offers coverage=provides*quantity, а не количество часов. Catering quantity=число гостей, coverage=catering quantity. Для item/flat обычная coverage=provides*quantity. Доставка включается один раз **на выбранную карточку**, не на quantity; при двух разных карточках одного продавца начисляется обеим, поскольку у них отдельные условия. Для venue доставка=0.

`line.total_minor = quantity * billing_units * unit_price_minor + delivery_minor`. `bundle.total_minor=sum(line.total_minor)`. `budget_reserve_minor=event.budget_minor-total_minor`. Денежный максимум input; расчёты Python int, ограничить суммарную стоимость budget до публикации ответа, защищать DB BIGINT. Никаких скрытых сборов или налога поверх введённой конечной цены. Если обязательная доплата неизвестна, поставщик не должен публиковать предложение до ввода полной ставки.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| requirement_rules | id, ruleset_version, event_type, format nullable, code, priority, formula enum, base_quantity int, divisor int nullable, reason_code; unique rule scope (nulls not distinct) |

### Тесты, которые необходимо написать

- Table-driven tests всех базовых rules, default quantities, ceil guest/6, ceil hours, required override vs optional, deterministic reason ordering, no duplicate codes, chairs for all formats, user-only flags.
- Venue city/format/capacity/budget, Wi-Fi required missing, buffers and half-open intervals, unknown vs unavailable, included capped and no duplicate cost.
- Offer category/stock, service/video/catering, forbidden external catering, unknown calendar, mount times, cumulative power (две individually valid позиции вместе invalid), irrelevant offers not selected, valid indivisible multi-provide and surplus.
- Pricing item/flat/person/hour/day; 60/90 minutes, day boundary, coverage for video vs other time offers, delivery once per card not supplier, integer exact arithmetic and over-budget/overflow rejection.
- Seed rules twice, changed same version rejected, DB constraints; module import/test without DB/HTTP, immutable inputs not mutated.

### Критерии приёмки

Pure building blocks engine готовы и покрыты unit tests; HTTP ещё не подключён.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P9 — Комплектование, ranking и объяснимые результаты

**Зависимости:** P8.

**Промпт агенту:**

Реализуй `optimizer.py`, `scoring.py`, `engine.py`. generate(input) использует только доменные данные/конфигурацию, возвращает до 3 уникальных полных вариантов. Ограниченный best-first/beam search per venue, детерминированные deficits/candidates/quantity/state ranking, required first, optional skip, no duplicate offer ID, multi-provide, отсечение hard constraints. Точный score Decimal/rational ROUND_HALF_UP, strategy selection и стабильные ties по §9.3–9.5. Вариант available предпочитать unknown до ключа стратегии, неизвестность отмечать; NO_MATCH only successful result. Не обещать global optimum; SEARCH_LIMIT при любом beam pruning или deterministic expansion cap; runtime timeout отдельно 503 через service (P10), cooperative cancellation/deadline передавать через согласованный control context без зависимости core от wall clock. Не выдавать partial invalid bundles. Promotion fields вообще не участвуют во входе organic search/scoring.

Храни config schema/version/fingerprint; не менять weights без version и golden tests. Возвращай explanations, code/quantity/included/missing before external, lines coverage, optional gaps, reserve, supplier_count including venue company. Ниже нормативные стадии, формулы и fixture — реализуй без упрощения.

### API-контракт этапа

Новых публичных бизнес-endpoints нет; сохранить ранее утверждённые схемы и operation IDs.

### DTO и обязательные правила

1. Загрузить опубликованный каталог нужного города и применимую версию правил. Hard filter площадок: city_id, capacity>=guests, event format, venue cost<=budget, отсутствие unavailable на `[start-setup_buffer,end+teardown_buffer)`. Wi-Fi required и отсутствует — исключить (в каталоге нет поставщика Wi-Fi). Остальные required можно покрыть извне, не требовать их наличия непосредственно в venue. Неизвестный календарь площадки допустим только как явно помеченный вариант «наличие требует подтверждения»; unavailable запрещён.
2. Для каждой площадки: required/optional needs, included quantity=min(need, available included), deficit=max(need-included,0). Не рекомендовать offer для отсутствующего дефицита. Если offer покрывает несколько codes сразу, допустимо избыточное покрытие как нераздельный комплект, но не покупать дополнительную строку без пользы; объяснять это. Внешний кейтеринг при запрете исключается; собственный catering покрывается included_items. Если дефицит required невозможно закрыть — площадка не даёт полного варианта.
3. Offer filter: published, city served, provides закрывает хотя бы один положительный дефицит, stock sufficient для quantity, setup/teardown_minutes<=buffers площадки, available или unknown на интервале `[start-setup_minutes,end+teardown_minutes)`. Совокупная мощность `sum(quantity*power_watts)` не выше power_watts площадки; проверка агрегатная, не только по одному offer. Не обещать совместимость по люменам, размерам экрана, безопасности электросети и другим характеристикам, не моделируемым в MVP. Такие требования требуют будущего расширения справочника.
4. Формировать комбинации с учётом обязательных и дополнительных потребностей, цен, количества подрядчиков, stock, суммарной мощности и совместимости. Не принимать вариант с непокрытым required или total>budget. Optional можно пропустить и явно перечислить. Уникальность — `(venue_id, sorted(offer_id,quantity))`. Никаких случайных покупок и повышения бюджета без согласия. Предложения с unknown availability разрешены, но маркируются. availability bundle=available только если все строки available; иначе unknown.
5. Выбрать до max_bundles различных решений, по одному для cheapest, balanced, fewer_suppliers в этом порядке (при совпадении взять следующего уникального по соответствующему порядку; если нет — пропустить стратегию). У дешёвого варианта первична стоимость, у сбалансированного — score, у fewer_suppliers — число различных company_id, включая площадку. Для каждой стратегии сначала prefer fully available перед unknown, затем её ключ; ties: total_minor asc, supplier_count asc, stable signature asc (для cheapest score desc перед supplier_count; для fewer_suppliers score desc после total). Это не обещание глобального оптимума при ограниченном поиске; UI пишет «самый экономичный из найденных».
6. Сохранить результат с explanation codes, breakdown, optional gaps, price snapshot и версиями всех задействованных listing rows. Наличие рекламы не влияет на stages 1–5. UI показывает причины, включённое и докупаемое, бюджетный резерв, unknown availability, search limit. Нельзя выдавать частичную подборку как полный комплект.

### 9.4 Ценообразование (int minor)

Для venue: quantity=1; billing_units=ceil(duration_minutes/60) при hour, ceil(duration_minutes/1440) при day (MVP фиксирует сутки как 24 часа, не календарные даты). Для внешних offer, quantity — положительное целое, не больше stock. При item/flat/person billing_units=1; hour/day — ceil длительности мероприятия в соответствующих единицах. Монтажные buffers не тарифицируются отдельно в MVP. Для hourly video_recording одна единица исполнения = один оператор на все мероприятие; coverage video_recording=quantity*billing_units, price per hour; для остальных time-based offers coverage=provides*quantity, а не количество часов. Catering quantity=число гостей, coverage=catering quantity. Для item/flat обычная coverage=provides*quantity. Доставка включается один раз **на выбранную карточку**, не на quantity; при двух разных карточках одного продавца начисляется обеим, поскольку у них отдельные условия. Для venue доставка=0.

`line.total_minor = quantity * billing_units * unit_price_minor + delivery_minor`. `bundle.total_minor=sum(line.total_minor)`. `budget_reserve_minor=event.budget_minor-total_minor`. Денежный максимум input; расчёты Python int, ограничить суммарную стоимость budget до публикации ответа, защищать DB BIGINT. Никаких скрытых сборов или налога поверх введённой конечной цены. Если обязательная доплата неизвестна, поставщик не должен публиковать предложение до ввода полной ставки.

### 9.5 Поиск и scoring v1

При каталоге 50–100 предложений не нужен ML. Использовать ограниченный best-first/beam search per venue: фиксированный порядок deficit codes (required прежде optional, затем меньшее число допустимых предложений, затем code), candidate offers отсортированы по `(availability_rank, effective cost, offer_id)`; для каждого deficit перебрать все покрывающие предложения и дополнительные quantity от 1 до min(stock remaining, ceil(deficit / per-unit coverage)), с учётом billing_units для видео. Один offer в bundle один раз, quantity можно увеличивать; доставка при увеличении не дублируется. Каждый state содержит выбранные quantity, coverage, cost, power, companies; отсечь state при нарушении бюджета, stock, power. После required разрешить skip optional, также хранить полные решения, полученные до optional additions. Сохранять максимум 100 states на слой per venue, приоритет required_remaining, optional_remaining, availability_rank, cost, suppliers, signature; дедуп по signature. Если required нельзя закрыть, переход запрещён. Ограничение расширений 100000 суммарно на run и 3 секунды wall-clock safety deadline; при достижении детерминированного лимита отметить SEARCH_LIMIT, вернуть лучшие полностью валидные найденные варианты. При превышении runtime deadline — 503 (не возвращать незавершённый или случайный результат); алгоритм периодически проверяет cancellation/deadline. Не заявлять, что решение не существует, если был pruning (отмечать SEARCH_LIMIT при любом отсечении beam).

Score рассчитывается только после hard filters, базовые веса:

```text
budget_efficiency = 1 - total_minor / budget_minor
included_coverage = average(min(included_i / required_quantity_i, 1))  # по всем needs
optional_coverage = average(min(fulfilled_i / required_quantity_i, 1)) # только optional; если нет -> 1
supplier_efficiency = 1 / supplier_count
availability_factor = 1 if all available else 0
score = round_half_up(100 * (0.25*budget_efficiency + 0.25*included_coverage
                         + 0.20*optional_coverage + 0.15*supplier_efficiency
                         + 0.15*availability_factor))
```

`included_coverage` только оснащение venue; `fulfilled_i` = included + external, capped to need; если needs пусты -> 1. Decimal или рациональная арифметика, явное round half up, диапазон 0..100. score — индекс соответствия, не вероятность успеха. Из-за размеров MVP soft criteria парковки, метро, рейтинга, интерьера и географии внутри города отложены; не придумывать несуществующие оценки. Sponsored results отдельным запросом: проверять для каждого offer возможность заменить/добавить его в валидный комплект того же venue и покрыть реальный deficit без превышения бюджета/stock/power; не менять organic score.

### 9.6 Сквозной тест сметы

Fixture: conference/talks, 70 гостей, 8 часов, бюджет 25000000 коп. Площадка 8000000/day, chairs 100, wifi 1, projector 1, screen 1, microphone 1, sound_system 0; пользователь требует video_recording и catering. Поставщики: microphone item 250000, sound_system flat 1200000, video_recording hour 250000 (×8), catering person 60000 (×70), delivery=0. Все интервалы доступны, мощность/буферы подходят. Итог 15650000 коп. (156500 руб.), резерв 9350000 коп.; второй микрофон, звук, видеозапись и кофе-брейк — недостающие. При сокращении бюджета ниже минимально допустимой комбинации — no_match, при включённом звуке в площадке — не покупать звук, при внешнем catering запрещённом и отсутствии внутреннего — no_match. Fixture адаптирован из продуктового примера; видео — категория AV в пределах MVP.

### Тесты, которые необходимо написать

- Golden §9.6: 70 guests/8h, total 15650000 коп, reserve 9350000, correct line billing/coverage/reasons. Under budget threshold → no_match; included sound not purchased; external catering forbidden → no_match.
- Each strategy ordering, available before unknown, score/tie exact Decimal rounding, supplier_count dedup including venue, uniqueness `(venue_id, sorted(offer_id,quantity))`, max_bundles 1/2/3, fewer valid solutions allowed.
- Optional skipped under budget, required never omitted; multi-provide/quantity increments and delivery once; zero deficit venue-only.
- Beam prune/expansion cap SEARCH_LIMIT; no invalid partial; deterministic result same snapshots and permuted input order; bounded expansions; cancellation signal and timeout path (service integration P10).
- Property tests with fixed seeded generators or approved test-only library: every required covered, every selected compatible/published, sum lines equals total, reserve≥0, stock/power valid, unique ids, score 0..100. Compare small fixtures to brute force when no pruning; ad independence.

### Критерии приёмки

Engine returns deterministic valid full bundles and diagnostics with golden/property tests; pure module does not create IDs/timestamps or persist data.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P10 — API подбора, сохранение вариантов и идемпотентность

**Зависимости:** P9.

**Промпт агенту:**

Реализуй service adapter ORM→immutable engine input→API DTO/snapshot. Candidate list — hard venue eligibility plus needs/deficits, preliminary not guarantee, available/unknown then cost/id, pagination no custom sort. Generate: validate owner event, future and range, optional venue_id published (unknown/nonpublic 404; valid but unsuitable no_match), max_bundles 1..3. Read consistent snapshot repeatable read, finish transaction before CPU, bounded worker pool and cooperative cancellation; per-user max 1 concurrent, global bounded, 5/min/user and runtime deadline 3s from config; 503 on runtime timeout, no partial persisted. In new transaction lock event then selected listing rows sorted ID, recheck versions including calendar parent version, save run/bundles immutable including rules/config fingerprint, source versions, server UUID/timestamps, expiry 30min. 201 ok/no_match, history with old snapshots not overwritten.

Implement shared persistent Idempotency-Key UUID service for generate and later createInquiry. Fingerprint canonical JSON including event_id, operation_id/user scope; 24h successful response snapshot; same key+payload → original status/DTO even after state changes (authorization still checked), different payload 409 IDEMPOTENCY_CONFLICT; duplicate in-flight waits or 409 REQUEST_IN_PROGRESS retry; no cache auth/validation failures; no duplicate on timeout. Save successful run and idempotency atomically. Use advisory lock or DB lease for per-user compute, release on errors/cancellation; no long DB transaction across CPU. Specify how idempotency reservation avoids race without holding row lock across computation, handle expired keys; agree implementation detail if persistent lease schema is needed.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| GET /events/{event_id}/venue-candidates | listVenueCandidates | C | — → Page<VenueCandidate> 200 | recommendations/VenueSelect |
| POST /events/{event_id}/recommendation-runs | generateRecommendations | C | GenerateRequest → RecommendationRunRead 201 | recommendations/Generate |
| GET /events/{event_id}/recommendation-runs | listRecommendationRuns | C | — → Page<RecommendationRunRead> 200 | recommendations/History |
| GET /events/{event_id}/recommendation-runs/{run_id} | getRecommendationRun | C | — → RecommendationRunRead 200 | recommendations/Compare |

### DTO и обязательные правила

- `GenerateRequest={venue_id?:UUID nullable (default null),max_bundles?:int(1..3,default 3)}`. Без venue_id сравниваются все допустимые площадки; с venue_id — варианты только этой площадки.
- `RequirementResult={code,quantity_required:int,priority,quantity_included:int,quantity_missing:int,reason_code:string,explanation:string}`. missing = max(required - included,0), до подбора внешних предложений.
- `CostLine={listing_type:"venue"|"offer",listing_id,company_id,title,quantity:int,price_unit,unit_price_minor:int,billing_units:int,delivery_minor:int,total_minor:int,coverage:IncludedItem[],availability:AvailabilityStatus}`. quantity — число единиц исполнения, billing_units — число тарифицируемых единиц на одно исполнение (для person/item/flat =1). Venue line quantity=1, coverage=included_items, delivery=0. Для video_recording coverage — фактические часы. `BundleRead={id,venue_id,strategy,score:int(0..100),requirements:RequirementResult[],lines:CostLine[],unfulfilled_optional:IncludedItem[],total_minor,budget_reserve_minor,supplier_count:int,availability:AvailabilityStatus,explanations:string[]}`.
- `RecommendationRunRead={id,event_id,event_version,algorithm_version:string,created_at,expires_at, status:"ok"|"no_match", bundles:BundleRead[],diagnostics:{eligible_venues:int,reason_codes:string[]}}`. id bundle и run — UUID; варианты неизменяемые, сохранённые в БД. `expires_at=created_at+30min`. `reason_codes` для no_match: NO_VENUE, NO_COMPATIBLE_OFFERS, BUDGET_EXCEEDED, AVAILABILITY_UNKNOWN, SEARCH_LIMIT (последний также при неполном поиске). Отсутствие полного решения не утверждать категорично при SEARCH_LIMIT.
- `VenueCandidate={venue:VenueRead,availability:AvailabilityStatus,estimated_venue_cost_minor:int,missing_requirements:RequirementResult[]}`; это предварительная оценка, не гарантия полного комплекта.

### 7.7 Idempotency и заявки: транзакционные гарантии

Для генерации и отправки: `Idempotency-Key` — UUID, уникальный `(user_id, operation_id, key)`; scope включает event_id в fingerprint canonical JSON. Хранить request hash, response id/status, expiration (24h). Повтор того же запроса отдаёт прежний успешный статус/DTO (сохранённый snapshot), даже если бизнес-статус изменился; клиент затем refetch GET. Другой payload с тем же ключом — 409. Concurrent duplicate: уникальный индекс + transaction, второй ждёт завершения или получает 409 REQUEST_IN_PROGRESS с возможностью retry. Не создавать повторных заявок при timeout. Не кэшировать validation/auth ошибки. Для заявки вставка inquiry + N inquiry_items + lines/snapshots + idempotency в одной транзакции. Блокировки: event, затем связанные listing rows в стабильном порядке ID, затем inquiry parent и items при обработке; все записи календаря также lock parent listing. Recheck version под lock. Для расчёта собрать согласованный read snapshot (repeatable read), завершить DB transaction до CPU; в новой transaction при сохранении проверить event и версии выбранных карточек, при конфликте 409; no_match можно сохранять как диагностический snapshot.

Статусы частей: pending→accepted/rejected (seller), pending→cancelled (customer); терминальные accepted/rejected/cancelled. Отмена допустима при хотя бы одном pending и отсутствии accepted; все pending → cancelled, rejected остаются. Если есть accepted, отмена через MVP недоступна, участники связываются напрямую. Общий статус выводится: все accepted → accepted; все rejected → rejected; все cancelled либо cancelled+rejected и нет pending/accepted → cancelled; все pending → pending; любое другое сочетание → partial. Parent row locked для обеих операций; после изменения item parent version увеличивается; accepted_at фиксируется. «accepted» означает согласие поставщика связаться/выполнить заявку на заявленных условиях, не подтверждение оплаты или юридически гарантированное бронирование.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| recommendation_runs | id, event_id FK, event_version, algorithm_version, created_at, expires_at, status, diagnostics JSONB |
| recommendation_bundles | id, run_id FK, venue_id FK, strategy, score, total_minor BIGINT, budget_reserve_minor BIGINT, snapshot JSONB, source_versions JSONB; unique(run_id,strategy), snapshot schema version |
| idempotency_keys | user_id, operation_id,key UUID, fingerprint,response_status,response_snapshot JSONB,expires_at; composite PK(user_id,operation_id,key) |

### Тесты, которые необходимо написать

- Candidates ordered, filters, preliminary missing, venue selection 404 vs no_match, future and owner, archived excluded.
- End-to-end real PG fixture §9.6 → expected snapshot/DTO, expiry, version, diagnostics, historic GET/list with nested run scope; no_match 201 empty.
- Idempotency same key exact DTO/status, different body/event conflict, same UUID other user/operation isolated, concurrent duplicate single run, expired key policy, error not cached, interrupted transaction rollback.
- Concurrent event/listing/calendar edits between snapshot and save 409 no partial run; lock ordering; recommendation cap/timeout 503 with no leaked worker/lease/session, 429 per-user/global policy, retry behavior, CPU off event loop.
- DB snapshot immutability and schema version validation, rules/config fingerprint, response without PII, price recomputation not by client.

### Критерии приёмки

Frontend can select venue, generate and compare history using frozen API DTO. No separate compare endpoint; snapshots and retries reliable.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P11 — Создание и чтение заявок customer

**Зависимости:** P10.

**Промпт агенту:**

Реализуй создание одной заявки из сохранённого run/bundle и разделение на одну часть per company (venue owner included, merge if same company). Принимаются только run_id/bundle_id/contact/message; цена и строки из snapshot. Проверяй customer/event/run/bundle chain, ownership, active event, future, expiry, event_version, all listing versions and calendar, current published state, hard constraints/price/budget and availability. При stale 409 STALE_RECOMMENDATION — no auto-reprice, no partial inquiry, regenerate required. Используй lock order event → listing rows sorted IDs, recheck under lock. Atomic inquiry + all items + line/event snapshots + idempotency record, rollback on any error. Shared idem service from P10; unique active bundle/customer as §8, prohibit active/accepted duplicates even with different keys. Allow new inquiry after cancelled/rejected only if run current, with new key. 

Initial pending status for parent/items; immutable event/line snapshot for historical results, contact data only participants, no logs/engine. No payment, stock deduction, reservation or automatic confirmation. Customer list/status filter and GET own inquiry only. Seller processing and cancellation P12.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| POST /events/{event_id}/inquiries | createInquiry | C | InquiryCreate → InquiryRead 201 | inquiries/Submit |
| GET /inquiries | listInquiries | C | — → Page<InquiryRead> 200 | inquiries/History |
| GET /inquiries/{inquiry_id} | getInquiry | C | — → InquiryRead 200 | inquiries/Detail |

### DTO и обязательные правила

`InquiryCreate={run_id:UUID,bundle_id:UUID,contact_name:2..100,contact_email:email,contact_phone?:E164 nullable,message?:string(0..1000)}`. `InquiryRead={id,event_id,bundle_id,status:InquiryStatus,created_at,updated_at,version,total_minor,currency:"RUB",items:InquiryItemRead[]}`. `InquiryItemRead={id,company_id,status,lines:CostLine[],response_message:string nullable,version,updated_at}` — одна часть заявки на компанию, включая площадку при совпадении владельца. Customer видит все части своей заявки. `SellerInquiryRead=InquiryItemRead+{inquiry_id,event_summary:{title,city_id,starts_at,ends_at,guests_count},contact_name,contact_email,contact_phone,message}`; seller видит только свои строки, не чужие цены и данные. `SellerDecision={status:"accepted"|"rejected",response_message?:string(0..1000) nullable}`.

POST create требует Idempotency-Key; проверяет owner event, run, bundle, expiry, version события, текущие версии каталога и календаря, доступность, бюджет, состояние публикации. Если хоть одна позиция устарела — 409 STALE_RECOMMENDATION и предложение пересчитать, не изменять цену автоматически. Не принимать стоимость с клиента. Заявка не списывает деньги и не резервирует товар; customer подтверждает передачу введённых контактов всем компаниям комплекта. Дублирование исходного bundle в активной/accepted заявке одного заказчика запрещено (409); после cancelled/rejected допустима новая с новым ключом, если run ещё актуален.

### 7.7 Idempotency и заявки: транзакционные гарантии

Для генерации и отправки: `Idempotency-Key` — UUID, уникальный `(user_id, operation_id, key)`; scope включает event_id в fingerprint canonical JSON. Хранить request hash, response id/status, expiration (24h). Повтор того же запроса отдаёт прежний успешный статус/DTO (сохранённый snapshot), даже если бизнес-статус изменился; клиент затем refetch GET. Другой payload с тем же ключом — 409. Concurrent duplicate: уникальный индекс + transaction, второй ждёт завершения или получает 409 REQUEST_IN_PROGRESS с возможностью retry. Не создавать повторных заявок при timeout. Не кэшировать validation/auth ошибки. Для заявки вставка inquiry + N inquiry_items + lines/snapshots + idempotency в одной транзакции. Блокировки: event, затем связанные listing rows в стабильном порядке ID, затем inquiry parent и items при обработке; все записи календаря также lock parent listing. Recheck version под lock. Для расчёта собрать согласованный read snapshot (repeatable read), завершить DB transaction до CPU; в новой transaction при сохранении проверить event и версии выбранных карточек, при конфликте 409; no_match можно сохранять как диагностический snapshot.

Статусы частей: pending→accepted/rejected (seller), pending→cancelled (customer); терминальные accepted/rejected/cancelled. Отмена допустима при хотя бы одном pending и отсутствии accepted; все pending → cancelled, rejected остаются. Если есть accepted, отмена через MVP недоступна, участники связываются напрямую. Общий статус выводится: все accepted → accepted; все rejected → rejected; все cancelled либо cancelled+rejected и нет pending/accepted → cancelled; все pending → pending; любое другое сочетание → partial. Parent row locked для обеих операций; после изменения item parent version увеличивается; accepted_at фиксируется. «accepted» означает согласие поставщика связаться/выполнить заявку на заявленных условиях, не подтверждение оплаты или юридически гарантированное бронирование.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| inquiries | id, event_id FK, customer_id FK, run_id FK, bundle_id FK, status, contact_name,email,phone nullable,message nullable,total_minor BIGINT, currency, event_snapshot JSONB, version,timestamps |
| inquiry_items | id, inquiry_id FK, company_id FK, status, lines_snapshot JSONB, response_message nullable, accepted_at nullable, version,timestamps; UNIQUE(inquiry_id,company_id) |

### Тесты, которые необходимо написать

- Customer valid inquiry, one item per company including merged venue/offer company, total preserved, contact/email/phone/message constraints, snapshot immutable after catalog changes.
- Reject foreign event/run/bundle and invalid chain; expired run, past event, changed event/listing/calendar versions, unpublished, budget or unavailable → 409, zero rows written.
- Idempotency replay same 201/DTO after later status (P12 test), mismatched payload, concurrent same/different keys; active bundle unique, transaction failure midway rolls back parent/items/idem.
- PostgreSQL partial unique index on inquiries(bundle_id,customer_id) status IN (pending,partial,accepted); validate actual active item states as §8; DB UNIQUE(inquiry_id,company_id).
- Customer listing filters/pagination/ownership, no seller/guest access, no private PII in logs.

### Критерии приёмки

E06 creation/retry/split and E08 stale checks pass; seller decision/cancel remain planned.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P12 — Seller inbox, жизненный цикл заявки и удаление мероприятия

**Зависимости:** P11.

**Промпт агенту:**

Реализуй seller list/detail/decision scoped by company_id and item_id, expose only own item lines and event_summary/contact (not competitor prices or other seller lines). Decision accepted/rejected only pending; response_message optional nullable ≤1000, accepted_at on acceptance. Customer cancellation allowed iff at least one pending and no accepted; pending→cancelled, rejected unchanged. Lock parent before items for both flows; version CAS on affected resource (item for decision, inquiry for cancel); update parent aggregate/version; terminal item transitions prohibited. Derived parent status exactly §7.7. Rejected/cancelled allow repeat new inquiry if current run (P11); partial with accepted remains active. 

Complete DELETE event from P7: owner scoped soft delete, reject 409 if any pending/accepted item in any inquiry; preserve historical DB links/snapshots. Lock event and serialize with inquiry creation; coordinate locks with seller decision/cancellation to prevent invalid deletion; use documented global order event → listing → inquiry parent/items where needed. Event delete not expressly listed in If-Match header policy §7; clarify whether to require it before changing frozen contract; no silently introduced required header. No hard delete.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| GET /seller/inquiries | listSellerInquiries | S | — → Page<SellerInquiryRead> 200 | seller/Inbox |
| GET /seller/inquiries/{item_id} | getSellerInquiry | S | — → SellerInquiryRead 200 | seller/InquiryDetail |
| POST /seller/inquiries/{item_id}/decision | decideInquiry | S | SellerDecision → SellerInquiryRead 200 | seller/InquiryDetail |
| POST /inquiries/{inquiry_id}/cancel | cancelInquiry | C | — → InquiryRead 200 | inquiries/Cancel |
| DELETE /events/{event_id} | deleteEvent | C | — → 204 | events/EventDetail |

### DTO и обязательные правила

`InquiryCreate={run_id:UUID,bundle_id:UUID,contact_name:2..100,contact_email:email,contact_phone?:E164 nullable,message?:string(0..1000)}`. `InquiryRead={id,event_id,bundle_id,status:InquiryStatus,created_at,updated_at,version,total_minor,currency:"RUB",items:InquiryItemRead[]}`. `InquiryItemRead={id,company_id,status,lines:CostLine[],response_message:string nullable,version,updated_at}` — одна часть заявки на компанию, включая площадку при совпадении владельца. Customer видит все части своей заявки. `SellerInquiryRead=InquiryItemRead+{inquiry_id,event_summary:{title,city_id,starts_at,ends_at,guests_count},contact_name,contact_email,contact_phone,message}`; seller видит только свои строки, не чужие цены и данные. `SellerDecision={status:"accepted"|"rejected",response_message?:string(0..1000) nullable}`.

Статусы частей: pending→accepted/rejected (seller), pending→cancelled (customer); терминальные accepted/rejected/cancelled. Отмена допустима при хотя бы одном pending и отсутствии accepted; все pending → cancelled, rejected остаются. Если есть accepted, отмена через MVP недоступна, участники связываются напрямую. Общий статус выводится: все accepted → accepted; все rejected → rejected; все cancelled либо cancelled+rejected и нет pending/accepted → cancelled; все pending → pending; любое другое сочетание → partial. Parent row locked для обеих операций; после изменения item parent version увеличивается; accepted_at фиксируется. «accepted» означает согласие поставщика связаться/выполнить заявку на заявленных условиях, не подтверждение оплаты или юридически гарантированное бронирование.

### Тесты, которые необходимо написать

- Seller A sees only own part and contact, not B lines or whole total, foreign item 404, guest/customer forbidden, company required. Status filter and pagination.
- All item transition and aggregate truth-table cases: all pending/accepted/rejected, cancelled+rejected, mixed pending/accepted/rejected → partial. Cancel pending+rejected, deny if accepted or no pending. accepted_at, message, parent/item versions.
- If-Match missing/stale, concurrent decision vs cancel, two decisions same item, different company items, aggregate no lost update and no deadlock. Idem replay original create DTO despite later decision, GET updated state.
- DELETE event allowed without active items, deny pending/accepted, foreign event, soft-delete hides list/detail and retains history; race create inquiry/delete and decision/delete safe. Regenerate after event deletion prohibited.
- Re-submit after rejected/cancelled with new key, reject when partial contains accepted, stale run rejected.

### Критерии приёмки

E06/E07/E08 backend lifecycle complete; all event/inquiry endpoints implemented.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P13 — Телеметрия каталога и аналитика seller

**Зависимости:** P12.

**Промпт агенту:**

Реализуй explicit interaction POST (GET не записывает telemetry), listing_type/id, impression/view, resolve company from published listing; authenticated session or random first-party anonymous identifier, hashed visitor identifier; no fingerprinting, IP/contact/raw session ID in records. Dedup listing+kind+visitor+30-minute bucket using PG partial unique indices; 30/min/visitor rate limit. Keep telemetry failures independent of customer flow; return 204 empty. Privacy-safe signed anonymous identifier cookie if chosen; document attributes and security contract with frontend, no arbitrary trusting client identity.

Seller analytics company-scoped; from/to required ISO dates inclusive UTC, max 90 days, to<=UTC today. Count impressions/views by interaction timestamp, inquiries by company items created_at, accepted by accepted_at (not current updated_at). conversion_rate=inquiries/views, null when views=0, ratio not percent may exceed 1. No unique-user claims. Cleanup via retention policy (P15, team approval).

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| POST /catalog/interactions | recordInteraction | P | CatalogInteraction → 204 | catalog/Telemetry |
| GET /seller/analytics | getSellerAnalytics | S | — → AnalyticsRead 200 | seller/Analytics |

### DTO и обязательные правила

`AnalyticsRead={from:date,to:date,impressions:int,views:int,inquiries:int,accepted:int,conversion_rate:number nullable}`. conversion_rate = inquiries/views, null если views=0 (не процент, UI ×100; может превышать 1, если один просмотр привёл к нескольким заявкам). `PromotionRequestRead={id,listing_type,listing_id,status:"pending"|"approved"|"rejected",created_at}`; `PromotionRequestCreate={listing_type:"venue"|"offer",listing_id}`. `CatalogInteraction={listing_type,listing_id,kind:"impression"|"view"}`; counts не гарантируют уникальных пользователей.

GET /venues filters: city_id, guests_count, format, max_price_minor (ставка, не общая стоимость), q (<=100); GET /offers: city_id, category, kind, max_price_minor (ставка), q. Общие limit/offset/sort; sort=`newest|price_asc|price_desc` (favorites newest only). q ищет substring по title, literal, не raw regex/wildcard. Favoriting только published, повтор PUT/DELETE идемпотентен; archived/draft не отображаются в listFavorites. Telemetry может отправляться для карточек каталога или реально отображённых рекомендаций; не принимает company_id, backend находит владельца. Защита от накрутки: dedup по listing/type/kind и session либо случайному first-party anonymous identifier на 30 минут; не использовать fingerprint; rate limit; без заявлений об уникальных просмотрах. Ошибка telemetry не блокирует UI.

Все seller routes кроме company требуют существующую компанию (409 COMPANY_REQUIRED). GET seller listings filter status; inquiries filter status (InquiryItemStatus); customer inquiries filter status (InquiryStatus); events/runs/inquiries сортировка created_at desc, id; availability starts_at asc,id; прочие newest. Analytics query `from` и `to` — обязательные ISO date inclusive, max 90 дней, UTC reporting timezone, to<=today UTC; count by timestamp соответствующего действия, включая accepted_at. Promotion only published, pending unique per listing; нельзя запрашивать при активной кампании. Изменение city_ids компании запрещено, если исключает город её неархивированной карточки. Availability change увеличивает version родителя, интервал неизменяем (delete + create), lock parent row. Продавец не может менять чужой interval через свой listing: scope обоими id.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| catalog_interactions | id, company_id FK, venue_id FK nullable, offer_id FK nullable, kind, visitor_hash, time_bucket, created_at; CHECK exactly one listing; unique partial indexes per listing+kind+visitor_hash+time_bucket |

### Тесты, которые необходимо написать

- Valid guest/session interaction, published only, nonexistent/draft/archived rejected controlled, reject spoofed company_id, invalid listing_type/kind, 204 no body.
- Same visitor/listing/kind/bucket dedup concurrent; different kinds/listings/visitors/new bucket count separately; forged anonymous identifier not trusted, rate limit 429, no PII/visitor raw key.
- Analytics from/to inclusive UTC edge, max90 days, future/reversed/missing invalid; counts own company only and accepted_at; zero views → null, ratio can exceed 1. Multi-company inquiry counted once per company.
- Two sellers, customer denied, SQL query parameters strict; no telemetry side effects in GET.

### Критерии приёмки

E12 backend telemetry/analytics verified with real PostgreSQL and date/ownership tests.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P14 — Продвижение и sponsored results без влияния на organic

**Зависимости:** P13.

**Промпт агенту:**

Реализуй seller promotion requests для собственных published venue/offer: pending unique per listing, запрет при active promotion, no seller self-approval. Status pending/approved/rejected, no public admin endpoint/payment. CLI `uv run python -m app.scripts.promotion approve --request-id UUID --starts-at RFC3339 --ends-at RFC3339` / `reject --request-id UUID`; separate operator credentials/permissions, lock request/listing, verify owner/published and valid period, atomic approve/reject, audit without PII. Active only approved, in period, not revoked, listing published; no status mutating GET.

Sponsored endpoint current valid own run, only active promoted offers (not venues in this endpoint), max3, `{items:SponsoredOfferRead[]}`, label sponsored. For each candidate demonstrate valid substitute/add in one current organic bundle of same venue covering real deficit within budget/stock/power/compatibility; not automatically modify saved bundle. no_match/expired/stale → empty items; foreign private run 404. Respect current event/catalog/calendar versions. Order if not defined in architecture choose stable and document as internal, no paid score change. Venue promotions can be requested/approved per contract; where/how venue advertising surfaced not defined, do not invent new API without agreement.

### API-контракт этапа

| Method / path | operation_id | Role | Body → response/status | Frontend consumer |
|---|---|---|---|---|
| POST /seller/promotion-requests | createPromotionRequest | S | PromotionRequestCreate → PromotionRequestRead 201 | seller/Promotion |
| GET /seller/promotion-requests | listPromotionRequests | S | — → Page<PromotionRequestRead> 200 | seller/Promotion |
| GET /events/{event_id}/recommendation-runs/{run_id}/sponsored-offers | listSponsoredOffers | C | — → `{items:SponsoredOfferRead[]}` 200 | recommendations/Sponsored |

### DTO и обязательные правила

- `SponsoredOfferRead={offer:OfferRead,label:"sponsored"}`; не часть organic bundles, отдельный ответ и визуальная маркировка.

`AnalyticsRead={from:date,to:date,impressions:int,views:int,inquiries:int,accepted:int,conversion_rate:number nullable}`. conversion_rate = inquiries/views, null если views=0 (не процент, UI ×100; может превышать 1, если один просмотр привёл к нескольким заявкам). `PromotionRequestRead={id,listing_type,listing_id,status:"pending"|"approved"|"rejected",created_at}`; `PromotionRequestCreate={listing_type:"venue"|"offer",listing_id}`. `CatalogInteraction={listing_type,listing_id,kind:"impression"|"view"}`; counts не гарантируют уникальных пользователей.

### Модель данных и миграции

| Таблица | Колонки и ограничения |
|---|---|
| promotion_requests | id, company_id FK, venue_id FK nullable, offer_id FK nullable, status, created_at, updated_at; exactly one listing, partial unique pending per listing |
| promotions | id, request_id FK UNIQUE, starts_at, ends_at, revoked_at nullable, created_at; starts_at<ends_at; active determined at query time |

### Тесты, которые необходимо написать

- Request own published venue/offer, reject foreign/nonpublished, pending duplicate and concurrent duplicate, active campaign duplicate, seller approval/extra fields denied.
- Operator approved/rejected paths, separate credentials, invalid date/order, unpublished/race, duplicate approval, atomic rollback, active boundary/revoked/expired, no secret/PII in audit.
- Sponsored real deficit and feasible replacement/add, max3, label, same venue, reject irrelevant/incompatible/unavailable/overbudget/stock/power, active period, stale/expired/no_match empty, other owner's run 404.
- Same organic input before/after promotion → exact same organic choices/scores/requirements/prices (ignore generated IDs/timestamps), snapshots unchanged. No promotion purchase endpoint or payment.

### Критерии приёмки

E10 backend promotion flow and advertising independence proven; no unapproved monetization mechanics.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## P15 — Integration gate, demo seed, CI и эксплуатация

**Зависимости:** P14.

**Промпт агенту:**

Заверши backend как локально запускаемый MVP. Проверь coverage всех 55 бизнес-операций и 2 health routes, отсутствие contract-only stub и critical TODO; финальные OpenAPI, registry, examples, migration graph single head, docs. Полный PostgreSQL migration upgrade clean + previous revisions; runtime least privilege and backup/restore test on disposable DB. Demo seed deterministic/idempotent transactional, 15 venues/35 suppliers/50–100 offers across MVP categories/three types, Moscow initial, fake clearly labelled, dev/test credentials from ENV/fixtures only, no default prod password; availability examples available/unknown/unavailable, fixtures for multiple valid bundles, no_match and P9 golden. Seed re-run doesn't overwrite real user content. Operator CLI and cleanup for expired auth/idempotency/rate/telemetry records with agreed retention and safe aggregate logs; do not erase business snapshots/used refresh before family expiry.

Run backend-only Compose smoke and, if frontend already exists, full-stack readiness/API proxy contract checks jointly with frontend agent; do not edit React code, fake passing Playwright or claim full-stack if absent. Provide executable backend integration scenarios E01–E12 via HTTP against real PG; E05 backend direct malformed API not UI; UI parts assigned to frontend owner. CI: frozen dependencies, lint/format/mypy/pytest, schema export diff, migration checks, secret/dependency scan and core coverage ≥80%, all critical/security branches covered. Load test 50 concurrent active browser-equivalent sessions, report environment and p95 ordinary API <500ms, rec <3s at seed size as targets not guaranteed SLA; no race/duplicate inquiry; document deviations.

Document README startup/config/debug/seed/migrations/logs/backup/restore/cleanup; `docker compose down` preserves data. Verify logs no PII, no secret in Git/build; production restrictions and public launch gates §10.4 (email verification, reset, MFA, company verification, retention/legal consent, TLS, backups) not silently marked done. This is closed pilot.

### API-контракт этапа

Новых публичных бизнес-endpoints нет; сохранить ранее утверждённые схемы и operation IDs.

### Тесты, которые необходимо написать

- Run all stage tests, E01 auth; E02 listing; E03 candidates; E04 golden rec; E05 malformed direct API; E06 split/idem; E07 decisions/cancel; E08 stale; E09 constraints; E10 promotion; E11 RBAC/BOLA; E12 analytics. Verify against real migrations/DB.
- End-to-end backend happy flow: seller register→company→venue/offer→publish/calendar; customer register→event→favorite→candidate→generate→compare (GET)→inquiry→seller decision→customer GET→analytics. Use distinct real test accounts, no stubs.
- Stress concurrency: refresh replay, idempotency duplicate, version conflicts, availability overlap, cancel vs decision, event deletion vs inquiry; no deadlocks/leaks/duplicate writes.
- Complete contract route inventory, schema examples (including errors, headers, cookies, 204), no generated drift, security scan and secret redaction, ready/live on DB outage/migration mismatch.
- Load test, repeat seed, backup/restore, runtime permissions, test/dev volumes isolation, restart preservation. Report actual measurements and unexecuted tests separately.

### Критерии приёмки

Backend MVP release candidate meets backend gates or documented blockers; frontend receives final contract and acceptance report. No claim of production/public readiness or passing frontend tests without actual verification.

Выполни общий Definition of Done и передай отчёт следующему агенту.

---

## 4. Обязательные уточнения до реализации спорных частей

Эти вопросы не закрывать догадками: записать в ADR/contract decisions и согласовать с frontend/архитектором. До уточнения продолжать независимые задачи.

- ARCHITECTURE §7 указывает If-Match для PATCH/status/interval delete/cancel/decision, но не явно DELETE event; решить в P0/P12, сохранить согласованность клиента.
- Формат ошибок для некоторых специальный codes (`INVALID_CREDENTIALS`, `COMPANY_REQUIRED`, `REQUEST_IN_PROGRESS`, `PRECONDITION_REQUIRED`) дополнить в OpenAPI согласно фактическому контракту, не заменять статус/код произвольно.
- `EntityMeta` и timestamps для технических таблиц: §8 перечисляет поля с исключениями (например composite PK); не вводить лишние wire metadata. Если нужны дополнительные технические поля для lock/lease/cleanup/config fingerprint, согласовать migration/ADR; не менять публичный DTO.
- Спецификация допускает promoted venue, но sponsored endpoint отдаёт только OfferRead; не придумывать выдачу рекламы в public catalog без отдельного решения. Политика редактирования archived карточек и точный формат visitor cookie должны быть явно согласованы, если влияют на UI.
- Сроки retention телеметрии и ПДн, limits tuning, публичный запуск и hardening требуют подтверждения. Не считать финансовые прогнозы из продуктового контекста реализованными функциями.

## 5. Финальная передача frontend-агенту

Передай `contracts/openapi.json`, `contracts/backend-api.md`, `contracts/examples/`, `contracts/backend-progress.md`, ссылку на README с Compose и test credentials setup. Frontend запускает `npm run generate:api`, использует только generated wire types и общий API client, обновляет mocks по examples, реализует минимальную форму validation и обрабатывает backend errors, no_match, unknown availability, search_limit, stale/version conflict, 401/403/429. Никакого дублирования pricing/engine на клиенте. Backend не зависит от того, готов ли UI.

Согласовать в одном PR/change set любые изменения публичных DTO/operation IDs/error codes, regenerate TS и fixtures, затем пройти полный Playwright E01–E12 уже с frontend owner. Это отдельная межкомандная проверка, не часть реализации React в этом файле.
