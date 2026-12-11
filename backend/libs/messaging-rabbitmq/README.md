# messaging-rabbitmq

Python-пакет для области ответственности `ProductsFlow.Messaging.RabbitMq`.

Топология RabbitMQ, доставка событий и команд, retry/DLQ и отправка outbox.

Проверка из `backend/`

```bash
make check pkg=messaging-rabbitmq
make test pkg=messaging-rabbitmq
```

`RabbitMqOutboxTransport` публикует записи общего leased outbox. Транспорт
возвращает подтверждение только после RabbitMQ `Basic.Ack`. Обработчики
команд используют транзакционный процессор из `kernel-platform` и inbox
из `persistence-postgres`.
