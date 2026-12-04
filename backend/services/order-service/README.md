# Order

Order владеет корзиной, статусом заказа и сагой checkout.

- `src/core/domain` содержит агрегаты, инварианты и порты хранения.
- `src/core/application` содержит команды, запросы и преобразование агрегатов в публичные представления.
- `src/contracts` содержит HTTP DTO без зависимостей от домена и инфраструктуры.
- `src/infrastructure` реализует хранение, миграции, публикацию AMQP и клиент Catalog.
- `src/hosts` собирает зависимости и запускает HTTP API, миграции, сагу и публикацию outbox.

Docker Compose собирает отдельные цели `http_api`, `migrator`, `saga_worker` и
`outbox_worker`. Имена сервисов остались `order-api`, `order-bootstrap`,
`order-worker` и `order-outbox-worker`.

Из каталога `backend`:

```bash
make build service="order-bootstrap order-api order-worker order-outbox-worker"
make test pkg=order-service
make check pkg=order-service
make architecture-check
uv run pytest tests/e2e/test_checkout_saga.py
```

### Пробуждение издателей outbox

PostgreSQL уведомляет издателей команд и событий после коммита транзакции
вставки. У каждого потока свой канал `LISTEN`. Периодический опрос
публикует накопленные записи после рестарта, подбирает отложенные повторы и
служит резервом на случай потерянного уведомления.

### Транспорт котировки Catalog

При заданном `ORDER_CATALOG_GRPC_TARGET=catalog-grpc:8081` Order получает
котировки пакетами до ста позиций и проверяет состав ответа, количество и
цену перед созданием заказа. JWT покупателя передаётся в gRPC metadata.
Предельное время запроса задаёт `ORDER_CATALOG_GRPC_TIMEOUT_SECONDS`.
Профиль Compose `grpc` запускает сервер Catalog. В production клиент
использует TLS. Для собственного CA укажите `ORDER_CATALOG_GRPC_ROOT_CERT_PATH`
внутри тома `/run/catalog-grpc-ca`. При пустом target используется
существующий HTTP-клиент.
