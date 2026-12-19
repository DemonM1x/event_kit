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

Этапы P0–P7 доступны через `compose.rust.yaml`. Запуск и проверка инфраструктуры описаны
в [отчёте P0–P1](docs/P0_P1.md). Перенос регистрации, сессий и профиля описан в [отчёте P2](docs/P2.md).
Справочник, компания и карточки продавца описаны в [отчёте P3–P4](docs/P3_P4.md).
Календарь доступности описан в [отчёте P5](docs/P5-P6.md#p5), публичный каталог и избранное — в [отчёте P6](docs/P5-P6.md#p6).
Создание, список, просмотр и редактирование мероприятий описаны в [отчёте P7](docs/P7.md).
