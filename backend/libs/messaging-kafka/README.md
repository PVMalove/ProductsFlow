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

`consume_cooperatively` использует тот же протокол кооперативной
ребалансировки `cooperative-sticky`, что и потребители C#. Приёмник читает
подтверждённые записи Kafka и фиксирует смещение после успешного возврата
обработчика. Успешная публикация в DLQ также считается завершённой обработкой.
