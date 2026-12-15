# Order · Хосты

Запускает HTTP, покупательский gRPC и оркестрацию checkout.

## Структура

- [`http_api/main.py`](http_api/main.py). Composition root REST v1/v2.
- [`grpc_customer.py`](grpc_customer.py). Операции корзины и заказа с делегированной авторизацией.
- [`saga_worker`](saga_worker/README.md). Приём результатов Inventory и Payment, таймауты и восстановление.
- [`outbox_worker.py`](outbox_worker.py). Доставка команд и событий RabbitMQ.
- [`kafka_outbox_worker.py`](kafka_outbox_worker.py). Самостоятельная Kafka-публикация из PostgreSQL.
- [`migrator.py`](migrator.py). Миграции Order.

- [Описание пакета http_api](http_api/README.md)

## Границы

Команды и ответы основной саги используют RabbitMQ. Пилот Kafka добавляет вторую доставку события order.completed.v1.

## Проверка

Из `backend/` выполните `make check pkg=order-service` и `make test pkg=order-service`.

[README сервиса](../../README.md)

## Композиция и ресурсы

REST использует PostgreSQL, Identity и Catalog. gRPC использует PostgreSQL, отдельный HTTP-клиент Keycloak и gRPC-клиент Catalog. Saga и outbox открывают RabbitMQ отдельно, а outbox также владеет подписками PostgreSQL на уведомления. Bootstrap проверяет PostgreSQL. Подробнее в [ADR 0017](../../../../../docs/adr/0017-dependency-injector-composition-roots.md).

Kafka outbox открывает собственный пул PostgreSQL и Kafka-продюсер. Каждый
воркер фиксирует аренду записи перед отправкой. Другой экземпляр может
повторить доставку после истечения аренды.

Хосты Kafka экспортируют метрики через `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT`
или общий `OTEL_EXPORTER_OTLP_ENDPOINT`. Издатель регистрирует исход и
длительность отправки `order.completed.v1`, воркер саги регистрирует
обработанные ответы и подтверждённые записи DLQ.

## Kubernetes

[Helm и Argo CD](../../helm/README.md) описывают миграции и отдельные Deployment для хостов api, customer, saga, outbox, kafka-outbox.
