# Backend EventKit · P0–P12

Ниже приведена история Python-реализации. Действующий [OpenAPI](openapi.json) после ограничения объёма содержит только операции P0–P12 и health-маршруты. Упоминания `planned` в исторических отчётах относятся к прежней ревизии контракта. План реализации и приёмки Rust описан в [P0–P12](../docs/backend_prompts.md) и [P15](../docs/P15.md).

## P0 · Bootstrap и API

- `backend/pyproject.toml`, `backend/uv.lock`, `backend/Dockerfile`, Compose и CI фиксируют Python 3.12, асинхронный FastAPI/PostgreSQL 16 и режимы разработки, диагностики и тестов.
- `backend/app/main.py` и `backend/app/api/v1/routers/` описывают 55 бизнес-операций из архитектуры и два служебных маршрута `healthLive` и `healthReady`. Readiness проверяет подключение и актуальную ревизию Alembic. Экспорт контракта работает без runtime-настроек, БД и секретов.
- [OpenAPI](openapi.json), [реестр](backend-api.md) и [JSON-примеры](examples/) содержат роли, Bearer и cookie/CSRF, DTO, фильтры, success и error responses, ETag, If-Match, Idempotency-Key и уровни доступа. Операции со статусом `planned` после проверок P1 отвечают `503 SERVICE_UNAVAILABLE`.
- `config/backend.json`, `config/recommendation.json`, `config/requirement_rules.v1.json` и `.env.example` содержат валидируемые настройки, веса и правила v1. Формулы и алгоритм подбора входят в следующие этапы.
- Alembic `0001_baseline` даёт runtime-роли право чтения ревизии. `infra/postgres/init/01-roles.sql` разделяет bootstrap, migration и runtime.
- Применён локальный [fastapi-templates](skills.lock.md) по ревизии из `skills-lock.json`. Повторная сверка с upstream завершилась сетевым таймаутом. Установленная копия не обновлялась.

## P1 · HTTP и PostgreSQL

- `backend/app/core/` реализует единый ErrorResponse, 428 для отсутствующего If-Match, request ID, JSON-логи, deadline, лимиты тела и query, строгий JSON и query, CORS, security headers и доверенные прокси.
- `backend/app/db/`, `backend/app/repositories/` и `backend/app/api/dependencies.py` реализуют async pool, request session, сервисный UoW, безопасное преобразование ошибок PostgreSQL, пагинацию, owner scope и CAS, разбор Idempotency-Key и внедрение времени.
- Alembic `0002_rate_limit_buckets` добавляет счётчики с составным ключом и индексом очистки. Лимит по IP проверяется до чтения тела. Общий лимит по пользователю доступен через `authorize` после проверки личности, которую реализует P2. Объявлены scopes для login/register/refresh, рекомендаций и телеметрии. `python -m app.scripts.cleanup_rate_limits` удаляет истёкшие окна.
- Публичные методы, пути, operation IDs и роли сверены с §7. Изменения БД ограничены базовой ревизией и таблицей лимитов.

## Проверки P0–P1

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

## P2 · Backend auth

- Реализованы `register`, `login`, `getCsrf`, `refresh`, `logout`, `getMe` и `updateMe`. Пути, operation IDs и поля запросов и ответов сохранены. OpenAPI описывает очистку refresh-cookie при `refresh 401`. Событие повторного использования refresh сохраняет отзыв семейства в PostgreSQL до ответа.
- Миграция `0003_auth` добавляет `users`, `auth_sessions` и `refresh_tokens`. Runtime-роль обновляет только имя, хэш пароля и время изменения пользователя. Роль аккаунта устанавливается при регистрации. Использованные refresh-токены хранятся до абсолютного истечения семейства. Очистка выполняется командой `python -m app.scripts.cleanup_auth_sessions`.
- Для FastAPI применён локальный [fastapi-templates](skills.lock.md). Параметры JWT, cookie, Argon2id и лимитов взяты из конфигурации P1. Argon2id, signed double-submit CSRF и обнаружение повторного использования refresh сверены с [OWASP Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html), [OWASP CSRF Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) и [RFC 9700 §4.14](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.14).

### Проверки P2

| Проверка | Результат |
|---|---|
| `ruff check .`, `ruff format --check .`, `mypy app`, `uv lock --check --offline` | Пройдены |
| `export_openapi --check` и `export_contract_fixtures --check` | Пройдены |
| `pytest` с отдельным PostgreSQL 16.2 в WSL | 75 пройдено, включая серверный E01, конкурентную регистрацию и повторное использование refresh, отзыв сессии, RBAC и лимиты |
| `alembic upgrade 0002_rate_limit_buckets`, `alembic upgrade head`, `alembic check` | Пройдены на временной БД с переходом с P1 на P2 |
| Argon2id на Windows, 10 операций каждого типа | Медиана 91 мс для хэширования и 90 мс для проверки при 64 МиБ, трёх проходах и одном внутреннем потоке |
| `docker compose config --quiet` | Пройден для базовой, debug и тестовой конфигураций с синтетическими настройками. Запуск Compose ограничен доступом к Docker Engine |

## P2 · Передача frontend

1. Выполняйте `GET /api/v1/auth/csrf` и cookie-операции под одним Web Lock для origin. Храните `csrf_token` из JSON в памяти и передавайте его в `X-CSRF-Token`. Cookie передаёт браузер через same-origin fetch. Браузер выставляет `Origin`, а backend проверяет точное совпадение с `ALLOWED_ORIGINS`. Ответ `getCsrf` может повторить действующий токен той же привязки. Пример начального запроса включает два заголовка `Set-Cookie`. [GET /auth/csrf](examples/getCsrf/metadata.json)
2. Отправляйте JSON на `POST /api/v1/auth/register` и `POST /api/v1/auth/login`. Регистрация возвращает `201 UserRead`, затем UI ведёт на login. Login возвращает `200 AuthResponse` и устанавливает HttpOnly refresh-cookie. После login и успешного refresh снова вызывайте `getCsrf` внутри того же Web Lock. Токен доступа храните в памяти и передавайте в `Authorization: Bearer <access_token>` для `/me` и будущих защищённых операций. [Регистрация](examples/register/metadata.json) · [Login](examples/login/metadata.json) · [Чтение профиля](examples/getMe/metadata.json) · [Изменение имени](examples/updateMe/metadata.json)
3. При загрузке страницы выполните `getCsrf → refresh → getCsrf` и восстановите пользователя из `AuthResponse.user`. При 401 от защищённой операции используйте общий promise для refresh, повторяя исходный запрос один раз с прежним `Idempotency-Key`, если он был. При `403 CSRF_FAILED` обновите CSRF и один раз повторите cookie-операцию. При `refresh 401` сбросьте сессию и авторизуйтесь заново. При отсутствии Web Locks используйте повторный вход вместо фонового refresh. [Refresh](examples/refresh/metadata.json)
4. Для `logout` отправляйте текущий CSRF и, если доступен, Bearer. Успех возвращает пустой `204` и очищает refresh-cookie. После очистки повторный logout использует анонимный CSRF, полученный через `getCsrf`. Очистите access и QueryClient, отмените ожидающие queries и передайте другим вкладкам событие logout через BroadcastChannel. Содержимое токенов остаётся в памяти вкладки. [Logout](examples/logout/metadata.json)

Production использует `__Secure-eventkit_refresh` с `Path=/api/v1/auth` и `__Host-eventkit_csrf` и `__Host-eventkit_csrf_context` с `Path=/`. В HTTP development имена меняются на `eventkit_dev_refresh`, `eventkit_dev_csrf` и `eventkit_dev_csrf_context`, атрибут `Secure` отсутствует. Во всех средах эти cookie имеют `HttpOnly`, `SameSite=Strict` и host-only область. `Max-Age` refresh ограничен остатком срока семейства. Значения токенов в JSON-примерах синтетические и предназначены для mocks.

После bootstrap frontend запустите `npm run generate:api`. Playwright E01, TLS/CSP на ingress, email verification, password reset и MFA относятся к дальнейшим этапам.

## P3–P4 · Справочник, компания и карточки продавца

- P3 реализует `getReference`, `getSellerCompany`, `createCompany` и `updateCompany`. Справочник отдаёт активные города, enum и пары типа и формата из общих доменных типов. Продавец создаёт и изменяет свою компанию. Уникальность владельца обеспечивает PostgreSQL, а отсутствие компании для остальных seller routes возвращает `409 COMPANY_REQUIRED`.
- P4 реализует `listSellerVenues`, `createVenue`, `getSellerVenue`, `updateVenue`, `setVenueStatus`, `listSellerOffers`, `createOffer`, `getSellerOffer`, `updateOffer` и `setOfferStatus`. Списки поддерживают фильтр `status`, пагинацию и сортировку от новых записей. Вложенная компания содержит публичные поля.
- Создание даёт `draft`. При публикации сервер повторно валидирует полный Write DTO. Архив считается терминальным и для смены статуса, и для PATCH полей. Обе операции возвращают `409 INVALID_TRANSITION` для архивной карточки при актуальной версии. GET отдельной записи возвращает ETag, мутация принимает If-Match и возвращает следующую версию в JSON.
- Изменения компании и карточек блокируют одну строку компании перед проверкой городов. Для изменения существующей карточки порядок блокировок — компания, затем карточка. Исключение города черновика или опубликованной карточки возвращает `409 CONFLICT` с деталью `CITY_IN_USE` для `body.city_ids`. Архивные карточки сохраняют города, с которыми они были созданы или отредактированы. P5 и последующим этапам следует учитывать этот порядок при операциях, требующих обеих блокировок.
- Миграция [0004](../backend/migrations/versions/0004_reference_company.py) добавляет справочник, компанию и связь с городами и идемпотентно создаёт Москву. [0005](../backend/migrations/versions/0005_seller_listings.py) добавляет площадки, предложения и их нормализованные связи. Runtime-роль читает города и сохраняет карточки без права физического удаления основных записей. Порядок повторного запуска seed приведён в [локальном руководстве](../docs/local-setup.md).
- Основной код находится в [роутерах seller](../backend/app/api/v1/routers/seller.py), [сервисе компании](../backend/app/services/seller.py) и [сервисе карточек](../backend/app/services/listings.py). Применён локальный `fastapi-templates` с ревизией из [skills.lock.md](skills.lock.md).

### Проверки P3–P4

| Проверка | Результат |
|---|---|
| `ruff check .`, `ruff format --check .`, `mypy app`, `uv lock --check --offline` | Пройдены |
| `export_openapi --check`, `export_contract_fixtures --check` | Пройдены |
| `pytest` с отдельным PostgreSQL 16.2 | 122 пройдено. Включены оба порядка гонки между исключением города и записью карточки, гонка PATCH/status, повторная валидация при публикации, межролевой и межкомпанейский доступ |
| `alembic upgrade head`, `alembic check`, `python -m app.scripts.seed_reference` | Upgrade и сверка схемы пройдены на пустой БД и с ревизии P2. Seed дважды выполнен отдельной командой |
| `docker compose config --quiet` | Пройдена проверка базовой, debug и тестовой конфигураций с синтетическими настройками. Docker Engine в WSL отклонил доступ к сокету, запуск приложения и readiness проверены тестами с отдельным PostgreSQL |

### Передача frontend и следующим этапам

- Для интеграции доступны [OpenAPI](openapi.json), [реестр](backend-api.md) и [JSON-примеры](examples/). После bootstrap frontend выполните `npm run generate:api` из `frontend/`. В этой ветке отсутствует `frontend/package.json`, поэтому TypeScript-генерация, MSW и браузерные проверки ещё ожидают frontend.

## P5–P6 · Календарь, публичный каталог и избранное

- P5 реализует шесть операций `list/create/deleteVenueAvailability` и `list/create/deleteOfferAvailability`. Удаление принимает `If-Match` версии интервала. Обе мутации блокируют родительскую карточку и повышают её версию при успешном commit. Читайте актуальную карточку перед последующим PATCH или сменой статуса. Пересечение возвращает `409 CONFLICT`. Список упорядочен по `starts_at`, затем по `id`.
- Миграция [0006](../backend/migrations/versions/0006_listing_availability.py) добавляет два календаря с GiST exclusion constraints. Новая база получает `btree_gist` при инициализации PostgreSQL. Для обновления базы P4 используется [порядок установки расширения](../docs/local-setup.md) с правами администратора БД.
- Для P8 и повторной проверки перед заявкой используйте [evaluate_availability](../backend/app/recommendation_engine/availability.py) с UTC-окном, включающим нужные буферы, и доменными `AvailabilityInterval`. Смежные available-интервалы покрывают окно, любое пересечение с unavailable имеет приоритет, пробелы дают unknown. Календарь описывает доступность карточки. Гарантию наличия подтверждает поставщик.
- P6 реализует `listVenues`, `getVenue`, `listOffers`, `getOffer`, `listFavorites`, `addFavorite` и `removeFavorite`. Публичные ответы содержат опубликованные карточки и публичные поля компании. Поиск обрабатывает `q` как буквальную подстроку названия, а `max_price_minor` фильтрует ставку. Порядок при равенстве основного ключа определяется `id` по возрастанию.
- Миграция [0007](../backend/migrations/versions/0007_favorites.py) добавляет связи с составным PK. Повторный PUT опубликованной площадки возвращает `204`. DELETE своей связи возвращает `204`, в том числе при отсутствии связи или после архивации площадки. Список избранного сортируется по дате добавления и скрывает снятые с публикации площадки.
- Применён `fastapi-templates`. Для передачи потребителям обновлены [OpenAPI](openapi.json), [реестр](backend-api.md) и [JSON-примеры](examples/).

### Проверки P5–P6

| Проверка | Результат |
|---|---|
| `ruff check .`, `ruff format --check .`, `mypy app`, `uv lock --check --offline` | Пройдены |
| `export_openapi --check`, `export_contract_fixtures --check` | Пройдены |
| `alembic upgrade 0005_seller_listings`, `alembic upgrade head`, `alembic check` | Пройдены на отдельной PostgreSQL 16.2 в WSL |
| `pytest` | 150 тестов пройдено с PostgreSQL. Включены readiness, серверный E02, проверки ролей, гонки пересекающихся интервалов, откат версии карточки и конкурентный PUT в избранное |
| `docker compose config --quiet` | Пройдена проверка базовой, debug и тестовой конфигураций. Запуск Compose ограничен доступом к сокету Docker Engine |

## P7 · Мероприятия заказчика

- `createEvent`, `listEvents`, `getEvent` и `updateEvent` работают для роли `customer`. Список содержит только события владельца без `deleted_at` и сортируется по `created_at DESC, id ASC`. Чужие и удалённые события возвращают `404` при чтении или изменении.
- При записи backend проверяет активность города, наличие его часового пояса в PostgreSQL, допустимость пары типа и формата и окно планирования. `starts_at` и вычисляемый `ends_at` возвращаются в UTC. Смена города сохраняет момент начала. UI преобразует локальное время через часовой пояс выбранного города из `GET /reference`. [OpenAPI](openapi.json) · [Примеры запросов и ответов](examples/)
- `GET` одного мероприятия возвращает `ETag` с версией. Передавайте его в `If-Match` при PATCH. Успешный PATCH возвращает следующую версию в JSON. При `409 VERSION_CONFLICT` перечитайте мероприятие перед повторным редактированием. Прошедшее событие можно изменить с сохранением начала и длительности.
- [Миграция 0008](../backend/migrations/versions/0008_events.py) добавляет `events` и `event_requirements`. Явные требования возвращаются в порядке кода. Переданный в PATCH массив заменяет требования атомарно вместе с версией, пустой массив их очищает. Базовые требования рассчитывает движок.
- Для P8–P12 используйте выборку по владельцу с исключением удалённых. P10 и P11 проверяют будущее начало события и используют `event_version` сохранённого запуска. В P12 блокируйте удаление при наличии любого `pending` или `accepted` элемента заявки. Для P12 потребуется выдать runtime-роли право обновлять `events.deleted_at`. [Репозиторий](../backend/app/repositories/events.py) · [Сервис](../backend/app/services/events.py)
- Применён `fastapi-templates`. Backend публикует обновлённые [OpenAPI](openapi.json), [реестр](backend-api.md) и [JSON-примеры](examples/). Генерация TypeScript и браузерные проверки ожидают bootstrap frontend.

### Проверки P7

| Проверка | Результат |
|---|---|
| `ruff check .`, `ruff format --check .`, `mypy app`, `uv lock --check --offline` | Пройдены |
| `export_openapi --check`, `export_contract_fixtures --check` | Пройдены |
| `alembic upgrade 0007_favorites`, `alembic upgrade head`, `alembic check` | Пройдены на отдельной PostgreSQL 16.2 в WSL |
| `pytest` | 183 теста пройдены, включая customer scope, временные границы, конкурентный PATCH и откат версии вместе с требованиями |
| `docker compose config --quiet` | Базовая, debug и тестовая конфигурации валидны. Запуск Compose блокирует отсутствие доступа к Docker Engine |

## Передача остальным этапам

- Источник типов — [OpenAPI snapshot](openapi.json), источник примеров для mocks — [JSON fixtures](examples/).
- Для `DELETE /events/{event_id}` действует зафиксированный контракт §7 без обязательного `If-Match`.
- Настройка отдельного тестового проекта, ролей и переменных описана в [руководстве по локальному запуску](../docs/local-setup.md).

## P11 · Создание и история заявок customer

- `createInquiry` создаёт заявку со статусом `pending` и одну часть на компанию. Площадка и предложения одного владельца попадают в общую часть. `listInquiries` поддерживает пагинацию, фильтр статуса и сортировку от новых заявок. `getInquiry` возвращает `ETag` версии. Все три маршрута проверяют роль customer и принадлежность ресурса. [OpenAPI](openapi.json) · [Примеры](examples/) · [Роутер](../backend/app/api/v1/routers/inquiries.py)
- Backend блокирует событие, затем карточки по UUID и сверяет версии, публикацию, доступность, совместимость и стоимость. При `409 STALE_RECOMMENDATION` клиенту нужно заново получить подбор. Один `Idempotency-Key` воспроизводит исходный ответ `201` в течение 24 часов. Чтение актуального статуса выполняется через GET. [Сервис заявок](../backend/app/services/inquiries.py) · [Идемпотентность](../backend/app/services/idempotency.py)
- Миграция `0011_inquiries` добавляет заявки, части по компаниям и частичный уникальный индекс для `pending`, `partial` и `accepted`. Права runtime для новых таблиц ограничены чтением и вставкой. P12 потребуются права обновления статусов, версий, временных отметок и ответа поставщика. Для seller DTO берите сводку из `event_snapshot` и строки из `lines_snapshot` только после проверки компании. [Миграция](../backend/migrations/versions/0011_inquiries.py) · [Модели](../backend/app/db/models/inquiries.py)
- Применён `fastapi-templates`. Проверки P11 включают отправку, повтор, разделение по поставщикам, устаревшие комплекты, права доступа, конкуренцию и откат всей транзакции. [Интеграционные тесты](../backend/tests/integration/test_inquiries.py)
- На отдельной PostgreSQL 16 проверены обновление с `0010_recommendations`, откат и повторное применение `0011_inquiries` и `alembic check`. Прошли все 240 backend-тестов, включая 20 интеграционных тестов P11. Также прошли Ruff, mypy и проверки экспорта OpenAPI и примеров.

## P12 · Входящие заявки, решения поставщиков и удаление мероприятий

- `listSellerInquiries` и `getSellerInquiry` ограничены компанией продавца. Ответ содержит только её строки, контакты заказчика и сводку из снимка мероприятия на момент отправки. Список поддерживает `status`, `limit` и `offset`. Детальная карточка возвращает `ETag` версии части. [Роутер заявок](../backend/app/api/v1/routers/inquiries.py)
- `decideInquiry` принимает `If-Match` версии части, `cancelInquiry` — версии всей заявки. После успешной записи перечитайте нужный ресурс по GET. Повторный `createInquiry` с исходным ключом возвращает исходный ответ. Новый ключ позволяет отправить заявку после `rejected` или `cancelled`, пока подбор актуален. [Сервис заявок](../backend/app/services/inquiries.py)
- `deleteEvent` возвращает `204` при мягком удалении своего события и `409 CONFLICT` при любой части со статусом `pending` или `accepted`. История заявок остаётся доступной. Создание заявки, решение, отмена и удаление сериализуются на строке события. [Сервис мероприятий](../backend/app/services/events.py)
- [Миграция 0012](../backend/migrations/versions/0012_inquiry_lifecycle.py) выдаёт runtime-роли права на обновление отдельных колонок статуса, версии, временных отметок и ответа поставщика. Она использует колонки и ограничения, добавленные на предыдущих этапах.
- Применён `fastapi-templates`. Для передачи frontend опубликованы [OpenAPI](openapi.json), [реестр](backend-api.md) и [примеры](examples/). Генерация TypeScript и браузерные E2E ожидают bootstrap frontend.
- На отдельной PostgreSQL 16.2 в WSL прошли 265 backend-тестов, включая сценарии E06–E08 через API, конкурентные решения и гонки с удалением. Проверены обновление с `0011_inquiries`, откат и повторное применение `0012_inquiry_lifecycle`, а также `alembic check`.
- Прошли Ruff, mypy и проверки экспорта OpenAPI и примеров. `docker compose config --quiet` прошла для базовой, диагностической и тестовой конфигураций. Запуск Compose ограничен доступом к сокету Docker Engine.

## P15 · Приёмочная проверка P0–P12

12 декабря 2026 года, ревизия `e853d05`. **Функциональная приёмка пройдена. Эксплуатационная готовность к закрытому пилоту пока не подтверждена** из-за состояния зависимостей, пробелов CI, обслуживания БД и отсутствия замера на демонстрационном каталоге. Изменения в репозитории ограничены [промптом P15](../docs/P15.md) и этим отчётом. Применён локальный [fastapi-templates](skills.lock.md). P13–P14, E10, E12 и браузерные сценарии за пределами проверки.

### Проверки

| Проверка | Результат |
|---|---|
| `ruff check .`, `ruff format --check .`, `mypy app`, `uv lock --check --offline` | Пройдены. Ruff проверил формат 124 файлов, mypy проверил 87 исходников. |
| `python -m app.scripts.export_openapi --check`, `python -m app.scripts.export_contract_fixtures --check` | Пройдены. Сверены матрица §7, маршруты, operation IDs, роли, DTO, ошибки, заголовки, cookie и примеры 204. Из 55 бизнес-операций 50 реализованы. Обе health-операции реализованы. Контрактные тесты подтвердили 503 для пяти `planned` операций P13–P14. В маршрутах P0–P12 заглушек и критических TODO не обнаружено. |
| `python -m pytest -ra` | 265 пройдено, 0 пропусков. Из 80 сценариев `tests/integration` 79 использовали PostgreSQL 16.15 в тестовом Compose-проекте. Тест отказа БД намеренно использовал недоступный адрес. |
| `coverage run --branch --concurrency=thread,greenlet --source=app -m pytest -ra` | Повторно прошли все 265 тестов. Для `app/core`, `app/services` и `app/recommendation_engine` покрыто 2 439 из 2 579 исполняемых строк (94,6%) и 563 из 690 ветвей (81,6%). Покрытие строк по модулям — 91,3%, 98,4% и 93,0% соответственно. |
| `docker compose config --quiet`, backend-only `up --wait` | Валидны базовая, debug и тестовая конфигурации. Реально запущены `db`, `migrate` и `backend`. HTTP `live/ready` вернули 200/503 на P11, 200/200 после обновления, 200/503 при остановке БД и 200/200 после восстановления. |
| `alembic heads`, `alembic upgrade head`, `alembic check` | Единственная голова `0012_inquiry_lifecycle`. Проверены чистый upgrade и переход с `0011_inquiries`, расхождений ORM и БД Alembic не выявил. Интеграционный тест подтвердил работу от `eventkit_runtime`, запрет создания таблиц и обновления `alembic_version`. |
| `pg_dump -Fc`, `pg_restore --exit-on-error`, `docker compose down` и повторный запуск | Дамп восстановлен в одноразовую БД. Совпали ревизия и количества пользователей, подборов, заявок и частей. После повторного запуска эти значения сохранились, readiness вернул 200. |
| Gitleaks 8.30.0, история Git с полной маскировкой совпадений | Просканировано 46 коммитов, совпадений нет. Проверены правила Git для `.env`, тестовой конфигурации и файлов секретов, а также allowlist backend build context. |

Среда прогона — WSL Ubuntu 24.04, Docker Engine 29.9.3, Compose 5.7.0, Python 3.12.12. Контейнеры собирались из временной Linux-копии ревизии из-за ошибки Docker при чтении Windows-атрибутов. После таймаута повторного запроса к реестру тестовый образ построен от уже собранного runtime-образа с `uv sync --frozen` и тестами этой же ревизии. Для smoke и pytest использованы разные тестовые БД и тома. Проекты остановлены обычным `down` с сохранением томов.

Цель в 80% по строкам достигнута. Среди непокрытых ветвей — отзыв семейства refresh для деактивированного пользователя, обработка потерянной резервации при финализации ключа идемпотентности и некорректное значение в цепочке доверенных прокси. [Auth](../backend/app/services/auth.py#L132) · [Idempotency](../backend/app/services/idempotency.py#L208) · [Trusted proxies](../backend/app/core/network.py#L35)

### Серверные сценарии

| Сценарий | Фактический результат |
|---|---|
| E01 | Регистрация, login, восстановление через refresh, logout и отказ после отзыва подтверждены HTTP-тестом. |
| E02 | Подтверждены черновики оборудования и услуг, публикация и видимость в каталоге. |
| E03 | Через HTTP опубликована оснащённая площадка с интервалом доступности. Заказчик получил её в кандидатах. Интеграционный тест проверил приоритет `available` перед `unknown`. |
| E04 | HTTP golden fixture §9.6 дал смету 15 650 000 копеек и резерв 9 350 000 копеек. Причины, необязательные дефициты и разные варианты при достаточном каталоге проверены тестами движка. |
| E05 | Некорректный прямой POST мероприятия вернул 422, список мероприятий остался прежним. Интеграционные тесты подтвердили отказ без записи для невалидного POST заявки. |
| E06 | Заявка разбита на две компании, повтор с тем же ключом вернул исходное тело, каждый продавец получил свою часть. |
| E07 | Два решения перевели заявку в `accepted`. Интеграционные тесты покрыли отмену, версии, запрещённые переходы и конкурирующие решения. |
| E08 | Устаревший подбор дал 409 без записи заявки, частей и ключа. После нового подбора заявка создана. |
| E09 | Через HTTP получен `no_match` при недоступности, нехватке мощности, запрете внешнего кейтеринга и превышении бюджета. Площадка без интервала отмечена как `unknown`. |
| E11 | На разных учётных записях подтверждены 403 для чужой роли и 404 для чужих приватных ресурсов. Продавцы видели только данные своих частей заявки. |

Сквозной запросный сценарий шёл через Uvicorn по HTTP с PostgreSQL. Продавцы зарегистрировались, создали компании, площадку и предложения, открыли интервалы и опубликовали карточки. Заказчик добавил площадку в избранное, создал мероприятие, получил кандидатов и подбор, перечитал сохранённый комплект, отправил заявку и увидел итог решений. PostgreSQL-тесты также проверили конкурентный refresh, повторную заявку, конфликты версий, пересекающиеся интервалы, гонки решения с отменой и создания заявки с удалением мероприятия, сохранение истории и rollback.

### Эксплуатация

- `pip-audit` установить не удалось из-за сброса соединения с индексом PyPI. Запрос `GET /advisories` с фильтром `affects` по 34 зафиксированным Linux runtime-версиям вернул 13 опубликованных совпадений для `starlette==0.50.0`, `pyjwt==2.12.0` и `pydantic-settings==2.12.0`. Пять записей имеют уровень high. Это результат сверки версий. Применимость каждого предупреждения к конфигурации EventKit требует отдельной оценки. [GitHub Advisory API](https://docs.github.com/en/rest/security-advisories/global-advisories) · [Starlette](https://github.com/advisories/GHSA-82w8-qh3p-5jfq) · [PyJWT](https://github.com/advisories/GHSA-xgmm-8j9v-c9wx) · [pydantic-settings](https://github.com/advisories/GHSA-4xgf-cpjx-pc3j)
- В CI настроены frozen build, линтер, форматирование, mypy, pytest, проверки экспорта, миграций и readiness. В workflow отсутствуют secret scan, dependency scan и порог покрытия. CI проверен по конфигурации и локальными командами, удалённый workflow не запускался. [Backend CI](../.github/workflows/backend.yml)
- Интеграционные тесты подтвердили повторяемость seed Москвы и правил требований, очистку auth-сессий и rate-limit, сохранение использованных refresh-токенов до истечения семейства и отсутствие контактных данных заявки в проверенных логах. Для истёкших idempotency-записей есть очистка при повторном обращении к ключу. Штатная периодическая команда очистки всей таблицы отсутствует. [Idempotency service](../backend/app/services/idempotency.py)
- TTL ключа идемпотентности и сохранённого подбора соответствуют значениям §7 (24 часа и 30 минут). Оба заданы в коде, хотя §14.2 относит TTL к конфигурации. [Ключи идемпотентности](../backend/app/services/idempotency.py#L18) · [Подбор](../backend/app/services/recommendations.py#L77)
- В локальном руководстве есть запуск, конфигурация, диагностика, миграции и отдельный тестовый проект. Инструкция оператора по резервному копированию и восстановлению отсутствует. Доступный seed покрывает справочник и правила. Демонстрационного каталога на 15 площадок, 35 поставщиков и 50–100 предложений нет, поэтому профиль на 50 одновременных сессий и p95 не измерялись. [Локальная настройка](../docs/local-setup.md)

Для интеграции доступны [OpenAPI](openapi.json), [реестр](backend-api.md) и [JSON-примеры](examples/). Статус `planned` имеют `recordInteraction`, `getSellerAnalytics`, `createPromotionRequest`, `listPromotionRequests` и `listSponsoredOffers`. Условия публичного запуска приведены в [§10.4 архитектуры](../ARCHITECTURE.md#104-персональные-данные-и-запуск).

## Rust P12 и запуск приёмки P15

Базовая ревизия Rust — `a422e41`, Python-эталон — `d423d6fdacc28b372d99947a436809f8e2c99459`. Реализованы `listSellerInquiries`, `getSellerInquiry`, `decideInquiry`, `cancelInquiry` и `deleteEvent`. Набор из 50 бизнес-операций и двух health-маршрутов совпадает с зафиксированным OpenAPI. Используется действующая миграция `0012_inquiry_lifecycle`.

- В `inquiries` выборка продавца ограничена его компанией и отдаёт её часть, снимок мероприятия и предусмотренные контрактом контакты. Решение проверяет версию части, отмена проверяет версию заявки. Изменения частей и агрегата фиксируются одной транзакцией.
- В `events` мягкое удаление блокируется при наличии pending или accepted части. Оно использует ту же блокировку мероприятия, что и создание, отмена и решение. История остаётся доступной, повтор исходного запроса с тем же ключом возвращает сохранённый ответ.
- Рекомендации `rust-best-practices` и `fastapi-templates` учтены при реализации Rust и сверке с Python. Запуск диагностического скрипта Rust не потребовался.

| Проверка | Результат |
|---|---|
| Python `pytest -q tests/unit` | 175 пройдено, 0 пропусков. |
| Python `app.scripts.export_openapi --check`, `app.scripts.export_contract_fixtures --check`, `alembic heads` | Проверки прошли. Голова Alembic — `0012_inquiry_lifecycle`. |
| Сверка OpenAPI и `backend-rust/tests/reference.json` | Совпали все 52 operation IDs и метод с путём для каждой операции P12. |
| `ruff check` и `pytest --collect-only` для `inquiries_http.py` | Ruff прошёл, собрано 19 тестов, из них 12 описывают новые сценарии P12. HTTP-запуск ожидает тестовые стенды. |
| `cargo fmt`, Clippy, Rust unit и PostgreSQL tests, release build | Rust toolchain недоступен в среде. |
| Compose, живые E07/E11, переключение Python → Rust → Python, браузерные сценарии | Проверка заблокирована. В Windows-сессии отсутствует `docker`, обращение к WSL возвращает `E_ACCESSDENIED`. |

P15 остаётся открытой до прогона на отдельных PostgreSQL 16 стендах. Проверки миграции, резервного копирования и восстановления, сканирования зависимостей и секретов также ожидают полной приёмки.
