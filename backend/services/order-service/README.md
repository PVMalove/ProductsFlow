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

## Подтверждение заказа в REST v2

Получите `cart_version` через `GET /api/v2/cart` и сумму через `GET /api/v2/orders/checkout-quote?cart_version=UUID`. Передайте версию, ожидаемую сумму и метод оплаты в `POST /api/v2/orders` с заголовком `Idempotency-Key` формата UUID. Первый запрос возвращает `201` и `Location`, точный повтор возвращает сохранённый заказ с `200`. После сбоя ответа `GET /api/v2/orders/checkout-result` с тем же ключом возвращает текущий статус заказа владельцу.

В этом пилоте `POST` доступен в локальном и тестовом окружении. Он передаёт выбранный сценарий оплаты тестовому PSP. OpenAPI доступен по `/api/v2/order/openapi.json`.

## Пилот Kafka для завершённых заказов

`ORDER_KAFKA_BOOTSTRAP_SERVERS` включает доставку `order.completed.v1` в Kafka-топик `productsflow.order.events.v1`. PostgreSQL ставит задание Kafka в той же транзакции, где сохраняется новое событие outbox. Миграция ставит в очередь ещё не опубликованные на момент обновления завершения.

Команды и события RabbitMQ доставляет `order-outbox-worker`. Для Kafka
запускается отдельный `order-kafka-outbox-worker` с собственным пулом
PostgreSQL. Воркер публикует событие после фиксации аренды, поэтому медленный
брокер не держит транзакцию PostgreSQL. Повтор Kafka сохраняет идентификатор
события и ключ партиции заказа.

Для TLS с частным центром сертификации укажите `ORDER_KAFKA_CA_FILE` под `/run/order-kafka-ca`. Для изолированной локальной проверки разрешён `ORDER_KAFKA_ALLOW_PLAINTEXT=true`.

Из `backend/` запустите локальный Kafka и его издателя:

```bash
docker compose -f docker-compose.yml -f services/order-service/docker-compose.kafka.yml \
  --profile order-kafka up -d --build order-kafka-outbox-worker
```

Брокер доступен с хоста на `localhost:9094`. Инициализатор создаёт топики
событий, команд и ответов саги, а также по одному DLQ на каждый топик.
Для приёма ответов на том же брокере запустите `order-worker` с этим
Compose-файлом. Команды основной саги доставляются через RabbitMQ.

## Внутренний gRPC для Storefront

Профиль Compose `order-customer` запускает `OrderCustomerService`. Order принимает делегированный токен с аудиторией `order-api`, клиентом `productsflow-bff` и scope `order-access`. Для котировки Order обменивает его на токен с аудиторией `catalog-checkout` и scope `checkout-quote`. Перед вызовом Catalog проверяются совпадение покупателя и срок делегированного токена.

Укажите `ORDER_CUSTOMER_KEYCLOAK_ISSUER`, `ORDER_CUSTOMER_KEYCLOAK_JWKS_URL` и файл секрета клиента `order-api` через `ORDER_CATALOG_EXCHANGE_SECRET_FILE`. В production требуется TLS, а оформление включается после подключения платёжного провайдера. Локальные проверки используют тестовый PSP.

## Слои сервиса

- [Ядро](src/core/README.md)
- [Прикладной слой](src/core/application/README.md)
- [Доменный слой](src/core/domain/README.md)
- [Контракты](src/contracts/README.md)
- [Хосты](src/hosts/README.md)
- [Инфраструктура](src/infrastructure/README.md)

## Проверки состояния API

`GET /health/live` и `GET /health/ready` доступны без авторизации.
Готовность подтверждает доступность PostgreSQL Order.
Формат проверок описан в [README HTTP API](src/hosts/http_api/README.md).

## Kubernetes

[Helm и Argo CD](helm/README.md) описывают миграции и отдельные Deployment для хостов api, customer, saga, outbox, kafka-outbox.
