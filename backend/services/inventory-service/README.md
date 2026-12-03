# Inventory

Inventory владеет складскими остатками, резервами и выделением товара для заказа.

- `src/core/domain` содержит инварианты остатков и переходы резерва.
- `src/core/application` содержит сценарии корректировки, резерва, выделения и освобождения.
- `src/contracts` содержит публичное представление остатка.
- `src/infrastructure` реализует хранение, аудит, inbox и миграции PostgreSQL.
- `src/hosts` содержит HTTP API, мигратор, обработчики саги со сбором истёкших резервов и публикацию outbox.

Docker Compose собирает отдельные цели `http_api`, `migrator`, `saga_worker` и
`outbox_worker`. Первый остаток появляется после `product.created.v2` от Catalog.
Изменение остатков, inbox и outbox сохраняются в транзакции Inventory.

Из каталога `backend`:

```bash
make build service="inventory-bootstrap inventory-api inventory-worker inventory-outbox-worker"
make test pkg=inventory-service
make check pkg=inventory-service
make architecture-check
uv run pytest tests/e2e/test_checkout_saga.py
```

### Проекция доступности Catalog

Создание остатка, корректировка, резерв и освобождение записывают
`inventory.stock_updated.v1` в той же транзакции, что и изменение товара.
Событие несёт `product_id`, `available_stock` и `reserved_stock`. Версия —
числовой идентификатор outbox, переданный как AMQP `message_id`.

При обновлении миграция формирует снимки имеющихся остатков. Воркер объявляет
долговечную подписку `catalog.stock-events` перед публикацией, чтобы сохранить
события до подключения Catalog.
