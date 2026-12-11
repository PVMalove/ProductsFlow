# observability-core

Python-пакет для области ответственности `ProductsFlow.Observability.Core`.

Настройка OpenTelemetry и перенос W3C trace context в фоне и HTTP.

Проверка из `backend/`

```bash
make check pkg=observability-core
make test pkg=observability-core
```

`OutboxRetentionCleanup` запускается как фоновая задача хоста и ограничивает
число и размер пакетов удаления. Каждому хранилищу соответствует реализация
`OutboxRetentionPruner`.
