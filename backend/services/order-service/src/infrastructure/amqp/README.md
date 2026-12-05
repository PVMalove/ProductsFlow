# Order · AMQP

Адаптер сообщений Order для команд и результатов саги.

## Состав

- [`reply_topology.py`](reply_topology.py)
- [`reservation_outbox_publisher.py`](reservation_outbox_publisher.py)

## Правило слоя

Корреляция связывает результат с заказом и шагом саги. Повтор отвечает тем же результатом или применяется идемпотентно.

Очередь `order.customer-events` подписана на `user.deleted.v1`. События Product не меняют уже сохранённый Order. Catalog отфильтровывает скрытые и удалённые товары при новом quote.

[Описание родительского слоя](../README.md)
