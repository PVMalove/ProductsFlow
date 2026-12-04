# Order · PostgreSQL

Хранит корзины, заказы, дедлайны и ключи checkout.

## Состав

- [`alembic`](alembic)
- [`cart_repository.py`](cart_repository.py)
- [`engine.py`](engine.py)
- [`entity_configurations`](entity_configurations)
- [`idempotency_key_repository.py`](idempotency_key_repository.py)
- [`order_repository.py`](order_repository.py)
- [`saga_command_outbox_repository.py`](saga_command_outbox_repository.py)
- [`unit_of_work.py`](unit_of_work.py)

- [`kafka_outbox.py`](kafka_outbox.py). Ведёт отдельное состояние публикации завершённых заказов в Kafka.

## Правило слоя

ORM и миграции описывают локальную схему сервиса. Репозитории фиксируют изменения через Unit of Work. Прикладные сценарии используют порты.

[Описание родительского слоя](../README.md)
