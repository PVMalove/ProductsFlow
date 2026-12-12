# Библиотеки ProductsFlow

Python workspace содержит по одному дистрибутиву на каждый проект из
`backend/libs` C# ProductsFlow. Для проверки пакета из `backend/` доступны
`make check pkg=<package>` и `make test pkg=<package>`.

| Проект C# | Пакет Python | Что перенесено |
|---|---|---|
| `ProductsFlow.Contracts.Grpc` | [contracts-grpc](contracts-grpc/) | Money, контракты Catalog и Identity, rich gRPC status |
| `ProductsFlow.Kernel.Domain` | [kernel-domain](kernel-domain/) | Сущности, value objects, события, Result, Smart Enum, event-sourced агрегат |
| `ProductsFlow.Kernel.Platform` | [kernel-platform](kernel-platform/) | HTTP и CQRS, Actor, пагинация, Command и обработка в транзакции, порты event store и outbox, публикация с арендой, HTTP retry и circuit breaker |
| `ProductsFlow.Messaging.Kafka` | [messaging-kafka](messaging-kafka/) | TLS и идемпотентный producer, Kafka envelope, DLQ, детерминированный ID, OTel и независимая доставка outbox Order и Inventory |
| `ProductsFlow.Messaging.RabbitMq` | [messaging-rabbitmq](messaging-rabbitmq/) | Топология, команды и события, retry/DLQ, публикация outbox с подтверждениями брокера |
| `ProductsFlow.Observability.Core` | [observability-core](observability-core/) | OTLP-трассировка, W3C trace context, фоновая очистка outbox |
| `ProductsFlow.Observability` | [observability](observability/) | ASGI-контекст запроса, логирование, HTTP/DB-метрики, ETag, Brotli/Gzip, IP-лимиты и доверенные прокси |
| `ProductsFlow.Order.Contracts` | [order-contracts](order-contracts/) | OrderCustomerService, DTO саги и ключи идемпотентности, общие RabbitMQ routing keys |
| `ProductsFlow.Persistence.Postgres` | [persistence-postgres](persistence-postgres/) | Unit of Work, inbox/outbox, LISTEN/NOTIFY, event store, аренда и retention outbox |
| `ProductsFlow.Persistence.SqlServer` | [persistence-sqlserver](persistence-sqlserver/) | Event store, inbox/outbox, аренда с блокировками и пакетный retention |
| `ProductsFlow.Security.Identity` | [security-identity](security-identity/) | Проверка JWT по JWKS, клиент Identity и обмен токенов Keycloak |
| `ProductsFlow.TestSupport` | [test-support](test-support/) | Testcontainers для PostgreSQL, SQL Server, RabbitMQ и Redis, фикстуры транзакций и fake Unit of Work |

Перенесены все шесть Smart Enum из C# со стабильными ID и именами. Среди них
`ImageContentType` и `ProductEventType` в Catalog, `UserEventType` в Identity,
`InventoryEventType` в Inventory, `OrderEventType` и `OrderFailureReason` в Order.

Действующие сервисы хранят данные в PostgreSQL. Inventory публикует события
с арендой и очищает опубликованные записи по сроку хранения. HTTP hardening
доступен для подключения в хостах. Команды и результаты саги публикуются в конверте MassTransit по действующим
маршрутам RabbitMQ. Потребители также разбирают прежний JSON и используют
те же ключи дедупликации для повторов. Новые записи Kafka Order используют SHA-256 по ID outbox, агрегату и типу
события. Записи, созданные до миграции, сохраняют прежний UUIDv5.
