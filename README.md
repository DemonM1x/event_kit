# EventKit

## Quick start

```sh
# При первом запуске
cp -n .env.example .env
# Заполните .env и создайте секреты по docs/local-setup.md.

docker compose config --quiet
docker compose up --build -d
docker compose ps -a
```

Параметр `events.max_start_days` в [`config/backend.json`](config/backend.json) задаёт окно
планирования мероприятий в сутках. Значение по умолчанию и верхняя граница составляют 365 дней.

## Перенос backend на Rust

Этапы P0–P12 доступны через `compose.rust.yaml`. Запуск и проверка инфраструктуры описаны
в [отчёте P0–P1](docs/P0_P1.md). Перенос регистрации, сессий и профиля описан в [отчёте P2](docs/P2.md).
Справочник, компания и карточки продавца описаны в [отчёте P3–P4](docs/P3_P4.md).
Календарь доступности описан в [отчёте P5](docs/P5-P6.md#p5), публичный каталог и избранное — в [отчёте P6](docs/P5-P6.md#p6).
Создание, список, просмотр и редактирование мероприятий описаны в [отчёте P7](docs/P7.md).

P8 переносит доменный расчёт потребностей, доступности, совместимости и стоимости комплекта в
`backend-rust/src/recommendation_engine`. Общие сценарии Python и Rust хранятся в
[`backend/tests/contracts/engine_p8.json`](backend/tests/contracts/engine_p8.json). Из `backend-rust/`
их можно запустить командой `cargo test --locked --test engine_p8`, а из `backend/` —
`uv run pytest tests/contracts/test_engine_p8.py`. Эти проверки работают без HTTP и PostgreSQL.
Версионированный seed правил выполняется сервисом `migrate` по [инструкции локального запуска](docs/local-setup.md).

P9 добавляет ограниченный поиск комплектов, три стратегии выбора и точный scoring. Движок принимает
проверенную конфигурацию из `config/recommendation.json` и сигнал отмены от вызывающего кода.
Как и закреплённый Python-эталон, поиск пропускает уже выбранную карточку при обработке следующего
дефицита. Увеличение её количества по §9.5 требует согласованного обновления обоих движков.

Общие сценарии P9 находятся в [engine_p9.json](backend/tests/contracts/engine_p9.json).
Проверки можно запустить без HTTP и PostgreSQL из `backend-rust/` командой
`cargo test --locked --test engine_p9` и из `backend/` командой
`uv run pytest tests/contracts/test_engine_p9.py`.

P10 подключает подбор площадок, генерацию комплектов и историю подборов в Rust. Backend читает
`RECOMMENDATION_CONFIG_PATH` и `REQUIREMENT_RULES_PATH`. Файл из
`RECOMMENDATION_CONFIG_LOCAL_PATH` переопределяет основной JSON, а
`RECOMMENDATION_TIMEOUT_SECONDS` имеет приоритет над обоими файлами. Число одновременных
расчётов задаёт `max_parallel_jobs` в конфигурации движка.

Общие проверки P10 входят в `backend-rust/tests/http-stand.sh`. Скрипт
`backend-rust/tests/auth-interop-stand.sh` проверяет чтение сохранённых подборов и повторы по
`Idempotency-Key` при переключении между Python и Rust на раздельных тестовых БД.

Приёмка P15 запускается из корня репозитория и использует отдельные тестовые стенды.
Команды и результаты приведены в [отчёте P15](docs/P15-acceptance.md).
