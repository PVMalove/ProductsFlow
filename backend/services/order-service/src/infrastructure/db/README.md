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

В таблице `orders` связь `customer_id` допускает `NULL` вместе с `anonymized_at`. Миграция переименовывает существующий столбец `user_id` и сохраняет его данные. Отметка удаления хранит хеш UUID и служит барьером для checkout. PostgreSQL удерживает блокировку до конца транзакции. После анонимизации откат миграции к обязательному `user_id` PostgreSQL отклонит.

[Описание родительского слоя](../README.md)

Идентификатор новой доставки Kafka вычисляется из ID записи outbox, ID
агрегата и типа события по той же схеме SHA-256, что в C#. Миграция помечает
существующие доставки, чтобы при их повторе сохранился UUIDv5. При обновлении
сначала остановите старые Kafka-воркеры Order, затем примените миграцию и
запустите обновлённые процессы.
