# persistence-postgres

Python-пакет для области ответственности `ProductsFlow.Persistence.Postgres`.

SQLAlchemy Unit of Work, PostgreSQL inbox/outbox и уведомления LISTEN/NOTIFY.

Проверка из `backend/`

```bash
make check pkg=persistence-postgres
make test pkg=persistence-postgres
```

`PostgresEventStore` принимает открытое асинхронное подключение SQLAlchemy.
`append` проверяет ожидаемую версию и сохраняет весь пакет в savepoint.
Внешнюю транзакцию фиксирует вызывающий код.

`PostgresCommandTransaction` передаёт обработчику ту же сессию, в которой
записан inbox. `PostgresLeasedOutbox` подтверждает обработку только по текущему
токену аренды. Перед его подключением добавьте колонку `lease_id UUID NULL` в
схему потребителя. `PostgresOutboxRetentionPruner` удаляет только опубликованные
записи и ограничивает размер транзакции.
