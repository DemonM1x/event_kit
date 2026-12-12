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
