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

### Хранение остатков в PostgreSQL

Остатки распределены по восьми хеш-партициям по `product_id`.
Порядок обновления и отката описан в [README слоя PostgreSQL](src/infrastructure/db/README.md).

### Проекция доступности Catalog

Создание остатка, корректировка, резерв и освобождение записывают
`inventory.stock_updated.v1` в той же транзакции, что и изменение товара.
Событие несёт `product_id`, `available_stock` и `reserved_stock`. Версия —
числовой идентификатор outbox, переданный как AMQP `message_id`.

При обновлении миграция формирует снимки имеющихся остатков. Воркер объявляет
долговечную подписку `catalog.stock-events` перед публикацией, чтобы сохранить
события до подключения Catalog.

## Чтение остатков в REST v2

`GET /api/v2/inventory/{product_id}` возвращает общий, зарезервированный и доступный остаток. Ответ поддерживает условные запросы по ETag. `POST /api/v2/inventory/{product_id}/adjustments` использует существующую аудируемую команду администратора. OpenAPI доступен по `/api/v2/inventory/openapi.json`.

Чтобы читать остатки с реплики PostgreSQL, задайте `INVENTORY_READ_DATABASE_URL` для HTTP-процесса. Без этой настройки запросы идут в основную БД. Реплика может отставать после изменения остатка. Решение о резервировании принимает воркер на основной БД.

## Слои сервиса

- [Ядро](src/core/README.md)
- [Прикладной слой](src/core/application/README.md)
- [Доменный слой](src/core/domain/README.md)
- [Контракты](src/contracts/README.md)
- [Хосты](src/hosts/README.md)
- [Инфраструктура](src/infrastructure/README.md)

### Доставка outbox

Inventory забирает пакеты с короткой арендой PostgreSQL, затем публикует
события в RabbitMQ и сохраняет результат по токену аренды. Параметры
`INVENTORY_OUTBOX_BATCH_SIZE`, `INVENTORY_OUTBOX_POLL_INTERVAL_SECONDS` и
`INVENTORY_OUTBOX_RECONNECT_DELAY_SECONDS` управляют размером пакета и паузами.

По умолчанию воркер каждые 15 минут удаляет опубликованные записи старше
7 дней. Очистку можно отключить через
`INVENTORY_OUTBOX_RETENTION__ENABLED=false`. Её объём и частоту регулируют
`INVENTORY_OUTBOX_RETENTION__RETENTION_DAYS`,
`INVENTORY_OUTBOX_RETENTION__BATCH_SIZE`,
`INVENTORY_OUTBOX_RETENTION__MAX_BATCHES` и
`INVENTORY_OUTBOX_RETENTION__INTERVAL_MINUTES`.

### Kafka и MongoDB

Профиль `inventory-kafka` запускает отдельные воркеры доставки и чтения.
Для подключения задайте `INVENTORY_KAFKA_BOOTSTRAP_SERVERS` и
`INVENTORY_MONGO_URL`. По умолчанию воркеры используют топик
`productsflow.inventory.events.v1`, группу `inventory-read-model-projector`
и БД `productsflow_inventory_read`. Топик событий и его DLQ
`productsflow.inventory.events.v1.dlq.v1` должны существовать на брокере.
Для Kafka с частным центром сертификации укажите `INVENTORY_KAFKA_CA_FILE`.
Открытый протокол для локального брокера включается через
`INVENTORY_KAFKA_ALLOW_PLAINTEXT=true`.

Аутентифицированный запрос `POST /api/v1/inventory/{product_id}/initialize`
создаёт остаток или возвращает уже сохранённое количество при повторе.

Проекции читаются через `GET /api/v1/inventory/{product_id}` и
`GET /api/v1/inventory/reservations/{order_id}`. Карточка резерва требует
аутентификации. Успешный ответ содержит версию и возраст проекции.
`INVENTORY_PROJECTION_STRICT_FRESHNESS=true` включает отказ при превышении
`INVENTORY_PROJECTION_FRESHNESS_SECONDS`, по умолчанию 10 секунд.

Миграция ставит в очередь Kafka доступную историю и актуальные снимки из
PostgreSQL. Поэтому начальная загрузка восстанавливает документы и после
очистки старого outbox. Снимки остатков обновляются также при резервировании
и освобождении товара.

#### Локальный стенд

Существующие настройки PostgreSQL, RabbitMQ и Identity используются из
основного Compose-файла. Из каталога `backend/` запустите Inventory вместе
с локальными Kafka и MongoDB:

```sh
APP_ENV=dev docker compose -f docker-compose.yml \
  -f services/inventory-service/docker-compose.yml --profile inventory-kafka \
  up -d inventory-api inventory-kafka-outbox-worker inventory-read-model-worker
```

Инициализатор ждёт готовности Kafka и создаёт топик событий и DLQ. Локальные
порты Kafka и MongoDB доступны на loopback и настраиваются через
`INVENTORY_LOCAL_KAFKA_PORT` и `INVENTORY_LOCAL_MONGO_PORT`.
Для подключения к существующим защищённым кластерам используйте
основной Compose-файл и параметры из раздела выше.

Воркер саги публикует длительность и исходы команд, число позиций reserve
и результаты TTL-очистки. Настройка порта и состав метрик описаны в
[README воркера](src/hosts/saga_worker/README.md).

## Kubernetes

[Helm и Argo CD](helm/README.md) описывают миграции, API, сагу, оба outbox и проекцию MongoDB.
