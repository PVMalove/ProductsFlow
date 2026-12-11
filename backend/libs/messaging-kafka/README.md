# messaging-kafka

Python-пакет для области ответственности `ProductsFlow.Messaging.Kafka`.

Настройки Kafka, жизненный цикл producer и доставка событий из outbox.

Проверка из `backend/`

```bash
make check pkg=messaging-kafka
make test pkg=messaging-kafka
```

`codec` описывает заголовки Kafka, кодирует DLQ и вычисляет ID по алгоритму C#.
Действующий поток Order сохраняет прежний UUIDv5 и заголовок `order-id`.
