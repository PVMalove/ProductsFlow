# Inventory · PostgreSQL

Хранит складской пул, резервы, аудит корректировок и снимки остатков.

## Состав

- [`alembic`](alembic)
- [`audit.py`](audit.py)
- [`engine.py`](engine.py)
- [`entity_configurations`](entity_configurations)
- [`inventory_repository.py`](inventory_repository.py)
- [`processed_messages.py`](processed_messages.py)
- [`reservation_repository.py`](reservation_repository.py)
- [`unit_of_work.py`](unit_of_work.py)

## Правило слоя

ORM и миграции описывают локальную схему сервиса. Репозитории фиксируют изменения через Unit of Work. Прикладные сценарии используют порты.

[Описание родительского слоя](../README.md)

Репозиторий остатков может направлять запрос чтения в отдельный пул PostgreSQL через bind SQLAlchemy. Корректировки, резервы и аудит используют основной пул.

Миграция `48f2a917db60` добавляет токен аренды и частичный индекс для готовых
к публикации записей. Записи, созданные до миграции, доступны для обычной
доставки. Очистка обрабатывает только строки с `published_at` старше срока
хранения.

Миграция `e36ad057c410` создаёт независимый outbox Kafka и триггер копирования
событий Inventory и снимков склада в транзакции записи. Миграция также
ставит в очередь актуальные снимки существующих остатков и резервов.
Очистка исходного outbox RabbitMQ не удаляет задания Kafka.
