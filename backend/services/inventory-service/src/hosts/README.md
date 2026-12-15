# Inventory · Хосты

Поднимает HTTP Inventory, обработку саги и фоновые процессы.

## Структура

- [`http_api/main.py`](http_api/main.py). FastAPI и авторизация.
- [`http_api/endpoints/inventory_v2.py`](http_api/endpoints/inventory_v2.py). Чтение с ETag и аудируемая команда корректировки.
- [`saga_worker`](saga_worker/README.md). Приём событий товара, резервирование, выделение и освобождение.
- [`outbox_worker.py`](outbox_worker.py). Отправка результатов Order и снимков Catalog.
- [`migrator.py`](migrator.py). Миграции.

- [Описание пакета http_api](http_api/README.md)

## Границы

Проверка роли администратора выполняется на входе. Доменная проверка остатков выполняется на сервисе Inventory и действует для всех вызывающих.

## Проверка

Из `backend/` выполните `make check pkg=inventory-service` и `make test pkg=inventory-service`.

[README сервиса](../../README.md)

## Композиция и ресурсы

REST открывает PostgreSQL, настроенную реплику и клиент Identity. Saga и outbox открывают RabbitMQ, а outbox также подписывается на уведомления PostgreSQL. Bootstrap использует только PostgreSQL. Подробнее в [ADR 0017](../../../../../docs/adr/0017-dependency-injector-composition-roots.md).

`outbox_worker` публикует события Inventory с подтверждением RabbitMQ.
База выдаёт аренду пакета короткой транзакцией. После публикации воркер
фиксирует результаты по токену аренды. При пустом outbox он ждёт PostgreSQL
`NOTIFY` или очередной опрос.

`kafka_outbox_worker` арендует записи в отдельной очереди и фиксирует доставку
после подтверждения Kafka. `read_model_worker` сохраняет документ MongoDB или
отправляет невалидное сообщение в DLQ, затем фиксирует offset. Сбой MongoDB
или DLQ оставляет offset на прежнем месте.

HTTP API отвечает на `/health/live` без обращения к БД. Зонд
`/health/ready` проверяет PostgreSQL и MongoDB, если последняя настроена.

Kafka-проектор использует `cooperative-sticky`. Перед заменой старых
Python-проекторов с `roundrobin` остановите их, затем запустите новую версию
с тем же идентификатором группы.

`OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` подключает метрики API, саги,
издателей и Kafka/MongoDB-проекции к OTLP gRPC. Сага продолжает отдавать
Prometheus-метрики на `INVENTORY_SAGA_METRICS_PORT`.

HTTP-сессия SQLAlchemy закрывается в конце запроса. Пулы PostgreSQL
и MongoDB и клиент Identity завершают работу вместе с HTTP-хостом.

В Kubernetes API и четыре воркера запускаются отдельными Deployment.
Мигратор выполняется до запуска хостов. [Helm и Argo CD](../../helm/README.md)
