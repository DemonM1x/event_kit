# Бенчмарки EventKit

Один генератор HTTP-нагрузки работает с Python и Rust через существующий REST API. Отдельный адаптер измеряет только вычисления рекомендательного движка. Все примеры запускаются из корня репозитория.

## 1. Поднять изолированный стенд

Для Python нужны Docker Compose v2 и `uv` на машине генератора. `uv` использует версию Python и зависимости из lock-файла репозитория. Сгенерируйте настройки, пароли БД и секреты для отдельного Compose-проекта.

Если Docker запущен в WSL, выполняйте команды Compose и замеры CPU/RAM в терминале того же дистрибутива. Для рабочей копии на диске C откройте `/mnt/c/event_kit`. Укажите Linux-окружение Python отдельно, чтобы обе ОС могли использовать эту рабочую копию.

```bash
cd /mnt/c/event_kit
export UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/eventkit-bench/venv"
uv run --project backend --locked python -m benchmarks.stand --dataset mvp --port 18000
docker compose --env-file .env.bench-mvp -p eventkit-bench-mvp -f compose.yaml -f benchmarks/compose.yaml config --quiet
docker compose --env-file .env.bench-mvp -p eventkit-bench-mvp -f compose.yaml -f benchmarks/compose.yaml up --build -d --wait backend
export EVENTKIT_BENCH_PASSWORD="$(cat benchmarks/.results/stand-mvp/password)"
uv run --project backend --locked python -m benchmarks.run seed --target http://127.0.0.1:18000 --size mvp --users 64 --output benchmarks/.results/mvp.json
uv run --project backend --locked python -m benchmarks.run run --target http://127.0.0.1:18000 --label python --scenario health --profile smoke --backend-container eventkit-bench-mvp-backend-1 --postgres-container eventkit-bench-mvp-db-1 --output benchmarks/.results/python-health.json
```

Для среды, где Docker доступен напрямую из PowerShell, используйте следующие команды.

```powershell
uv run --project backend --locked python -m benchmarks.stand --dataset mvp --port 18000
docker compose --env-file .env.bench-mvp -p eventkit-bench-mvp -f compose.yaml -f benchmarks/compose.yaml config --quiet
docker compose --env-file .env.bench-mvp -p eventkit-bench-mvp -f compose.yaml -f benchmarks/compose.yaml up --build -d --wait backend
$env:EVENTKIT_BENCH_PASSWORD = Get-Content benchmarks/.results/stand-mvp/password -Raw
uv run --project backend --locked python -m benchmarks.run seed --target http://127.0.0.1:18000 --size mvp --users 64 --output benchmarks/.results/mvp.json
```

Стенд поднимает PostgreSQL, миграции и backend без autoreload. Backend доступен через loopback. У профиля повышены лимиты запросов для нагрузочных тестов. Проверки авторизации, Argon2id, CSRF, ограничения движка и размер пула PostgreSQL действуют в обоих прогонах. CPU и память каждого контейнера настраиваются в `.env.bench-mvp`.

Seed рассчитан на пустой стенд с миграциями EventKit. Он создаёт синтетического поставщика, мероприятия и каталог через публичные операции, а в манифест сохраняет ID и адреса тестовых аккаунтов. Пароль остаётся в локальном файле стенда. Для большого каталога повторите шаги с отдельным суффиксом `large`, портом `18001`, проектом `eventkit-bench-large` и `seed --size large`.

| Набор | Площадки | Предложения | Особенность |
|---|---:|---:|---|
| `mvp` | 15 | 75 | Типовая конференция и мероприятие с бюджетом ниже цены любой площадки |
| `large` | 150 | 750 | Большой каталог с подходящими и нерелевантными позициями, чтобы измерить чтение и фильтрацию вместе с подбором |

После seed сохраните состояние PostgreSQL и манифест как исходную точку. Перед сравнительными прогонами восстанавливайте одно и то же состояние в отдельной БД каждого backend. Это особенно важно для сценариев, которые создают заявки, мероприятия, сессии и историю рекомендаций. По умолчанию мероприятие назначается на 14 дней вперёд. Для длительно хранимого снимка дату можно передать как `seed --start-at <RFC3339>` в пределах, которые допускает API.

## 2. Запустить HTTP-нагрузку

```powershell
$url = 'http://127.0.0.1:18000'
$data = 'benchmarks/.results/mvp.json'
$api = 'eventkit-bench-mvp-backend-1'
$db = 'eventkit-bench-mvp-db-1'

uv run --project backend --locked python -m benchmarks.run run --target $url --label python --profile idle --backend-container $api --postgres-container $db --output benchmarks/.results/python-idle.json
uv run --project backend --locked python -m benchmarks.run run --target $url --label python --scenario health --profile smoke --output benchmarks/.results/python-health.json
uv run --project backend --locked python -m benchmarks.run run --target $url --label python --manifest $data --scenario catalog --profile ramp --rates 10,25,50,100,200 --backend-container $api --postgres-container $db --postgres-waits --output benchmarks/.results/python-catalog.json
uv run --project backend --locked python -m benchmarks.run run --target $url --label python --manifest $data --scenario recommend-selected --profile ramp --rates 0.5,1,2,4,8 --backend-container $api --postgres-container $db --output benchmarks/.results/python-recommendations.json
uv run --project backend --locked python -m benchmarks.run run --target $url --label python --manifest $data --scenario mixed --profile spike --backend-container $api --postgres-container $db --output benchmarks/.results/python-spike.json
```

| Сценарий | Что измеряется |
|---|---|
| `health` | `GET /health/live`, лёгкий HTTP-маршрут |
| `catalog` | Списки площадок и предложений с фильтрами и пагинацией. Для проверки размера каталога передайте соответствующий манифест |
| `recommend-selected`, `recommend-city`, `recommend-heavy`, `recommend-no-match` | Подбор для одной площадки, поиск по городу, поиск на большом каталоге и отсутствие комплекта. Каждому расчёту передаётся новый ключ идемпотентности |
| `transactions` | Создание и изменение мероприятия, генерация комплекта, заявка и решение поставщика |
| `conflict` | Два параллельных изменения одного мероприятия с одной версией. Успешная итерация требует ровно одного `200` и одного `409 VERSION_CONFLICT` |
| `login`, `refresh` | Вход с Argon2id и ротация refresh token. Запрос CSRF измеряется отдельной операцией |
| `mixed` | 80% чтений каталога, 10% подборов, 10% транзакций по умолчанию |

Каждый сценарий можно запускать с профилями `smoke`, `steady`, `ramp`, `spike` и `soak`. `idle` использует только монитор ресурсов. `ramp` ищет максимальную прошедшую пороги ступень. `spike` переходит к восстановлению сразу после всплеска и учитывает запросы, которые остались в обработке. `soak` длится 1 час, параметр `--duration 7200` задаёт 2 часа. Частоту, пороги и смесь можно менять через отдельную копию [profiles.json](profiles.json), переданную в `--config`. Готовые пороги служат начальной точкой для экспериментов.

Частота профиля задаёт **старты сценариев в секунду** независимо от скорости ответов. Один старт транзакции вызывает несколько HTTP-запросов. Отчёт отдельно показывает фактический HTTP RPS, успешный 2xx RPS, долю ошибок, число запросов по кодам, таймауты и пропущенные старты. Если растут `scheduler_lag`, `max_in_flight` или `no_available_customer`, повторите ступень с подходящим лимитом генератора, числом аккаунтов или ресурсами машины генератора. Для проверки предела увеличивайте частоту, пока соседняя ступень не перестанет выполнять пороги, затем повторите граничные ступени.

По умолчанию генератор допускает до **3 000 одновременно незавершённых сценариев**. `--max-in-flight` меняет эту ёмкость, а `--rates` задаёт интенсивность запуска. При заполненной ёмкости генератор считает новый старт в `dropped_arrivals.max_in_flight`. Число одновременных сценариев может отличаться от числа HTTP-запросов в обработке, если сценарий выполняет несколько запросов.

```powershell
uv run --project backend --locked python -m benchmarks.run run --target http://127.0.0.1:18000 --label python --scenario health --profile ramp --rates 400,1000,2000,3000 --max-in-flight 3000 --output benchmarks/.results/python-health-3000.json
```

JSON включает среднюю задержку, `p50/p95/p99` и максимум для каждой HTTP-операции и сценария. HTTP latency замеряется от отправки запроса до полной загрузки тела. Пороги оценивают задержки принятых ответов вместе с отдельными ограничениями на ошибки и пропущенные старты. Временные ряды показывают задержки, CPU и память. `recovery_seconds` оценивает время от окончания всплеска до начала последней непрерывной серии здоровых окон по 5 секунд. Значение `null` означает, что за отведённое время устойчивое восстановление не зарегистрировано. Выход `0` означает, что профиль прошёл применимые пороги, `1` — пороги не выполнены, `2` — ошибка запуска или стенда. Для `ramp` достаточно одной прошедшей ступени, чтобы отчёт содержал измеренную рабочую точку.

`--backend-container` и `--postgres-container` включают отдельные замеры CPU и памяти контейнеров через Docker. 100% CPU соответствует одному полностью занятому логическому ядру. Пики отражают дискретные замеры. CPU-секунды и CPU-секунды на 1 000 принятых HTTP-ответов оцениваются по этим замерам. В простое дополнительно снимается сумма RSS процессов, где её поддерживает `docker top`. `--postgres-waits` добавляет активность, блокировки и ожидание I/O из `pg_stat_activity` на Compose-стенде. Ожидание выдачи соединения внутри приложения требует внутренней метрики пула.

Для Rust измените `--target`, `--label` и имя контейнера. Используйте тот же манифест, ту же схему и данные PostgreSQL, тот же профиль, ресурсы, политики API и реализацию алгоритма. Собирайте Rust в release. Если Python-бэкенда уже нет в репозитории, генератор можно запускать независимо через `uv run --no-project --python 3.12 --with httpx==0.28.1 python -m benchmarks.run` с теми же аргументами.

```powershell
uv run --project backend --locked python -m benchmarks.compare benchmarks/.results/python-catalog.json benchmarks/.results/rust-catalog.json
```

Проводите замеры версий по очереди на одном оборудовании и повторяйте каждый прогон. Для отдельной машины генератора используйте тестовый адрес с явным `--allow-remote` или SSH-туннель до loopback-порта. При удалённом запуске ресурсные замеры выполняются на Docker-хосте, доступном через выбранный Docker context.

## 3. Измерить движок отдельно

```powershell
uv run --project backend --locked python -m benchmarks.run engine-fixture --case selected --output benchmarks/.results/engine-selected.json
uv run --project backend --locked python -m benchmarks.engine_python --fixture benchmarks/.results/engine-selected.json --warmup 3 --iterations 20 --output benchmarks/.results/python-engine-selected.json
```

Доступны `selected`, `city`, `heavy` и `no-match`. Файл фиксирует каталог, мероприятие, правила, веса и лимит поиска. Адаптер загружает его один раз, прогревает движок и измеряет вызовы `generate` без HTTP, PostgreSQL и загрузки JSON. В отчёте есть CPU-время, задержки итераций и пиковый RSS процесса, включая загрузку и прогрев. Таймаут HTTP здесь не применяется.

Будущему адаптеру Rust нужен тот же входной JSON и тот же формат отчёта, который создаёт Python-адаптер. Обязательные поля для сравнения — `schema_version`, `implementation`, `case`, `fixture_sha256` от байтов входного файла, `iterations`, `warmup`, `latency_ms` с `p50/p95/p99`, `cpu_seconds`, `peak_rss_bytes` и `result`. В `result` записываются комплекты, строки смет, стратегии и диагностика в том же порядке и представлении. Например, UUID передаются строками, а суммы — целыми числами в копейках. Команда сравнения проверяет совпадение входа и результата перед выводом замеров.

```powershell
uv run --project backend --locked python -m benchmarks.compare benchmarks/.results/python-engine-selected.json benchmarks/.results/rust-engine-selected.json
```
