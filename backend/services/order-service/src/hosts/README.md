# Order · Хосты

Запускает HTTP, покупательский gRPC и оркестрацию checkout.

## Структура

- [`http_api/main.py`](http_api/main.py). Composition root REST v1/v2.
- [`grpc_customer.py`](grpc_customer.py). Операции корзины и заказа с делегированной авторизацией.
- [`saga_worker`](saga_worker/README.md). Приём результатов Inventory и Payment, таймауты и восстановление.
- [`outbox_worker.py`](outbox_worker.py). Доставка RabbitMQ и Kafka-публикация завершённых заказов.
- [`migrator.py`](migrator.py). Миграции Order.

- [Описание пакета http_api](http_api/README.md)

## Границы

Команды и ответы основной саги используют RabbitMQ. Пилот Kafka добавляет вторую доставку события order.completed.v1.

## Проверка

Из `backend/` выполните `make check pkg=order-service` и `make test pkg=order-service`.

[README сервиса](../../README.md)

## Композиция и ресурсы

REST использует PostgreSQL, Identity и Catalog. gRPC использует PostgreSQL, отдельный HTTP-клиент Keycloak и gRPC-клиент Catalog. Saga и outbox открывают RabbitMQ отдельно, а outbox также владеет подписками PostgreSQL на уведомления. Bootstrap проверяет PostgreSQL. Подробнее в [ADR 0017](../../../../../docs/adr/0017-dependency-injector-composition-roots.md).
