# order-contracts

Python-пакет для области ответственности `ProductsFlow.Order.Contracts`.

Контракты gRPC для взаимодействия Order и Storefront.

Проверка из `backend/`

```bash
make check pkg=order-contracts
make test pkg=order-contracts
```

`saga_messages` содержит DTO саги с теми же полями и значениями перечислений,
что в C#. Ключи идемпотентности учитывают версию освобождения резерва. Токен
оплаты скрыт из `repr`. Действующие Python-воркеры используют ключи
маршрутизации из `saga` и свой транспортный конверт.

### Совместимость с MassTransit

`masstransit` кодирует и читает JSON-конверты 13 сообщений саги.
Используются URN из пространства имён C#, camelCase и числовые значения
перечислений. Потребитель RabbitMQ передаёт в `decode_envelope` тело и
`Content-Type`, а отправитель устанавливает `MASS_TRANSIT_JSON`. Действующие
Python-воркеры продолжают пользоваться своим конвертом. [Формат MassTransit](https://masstransit.massient.com/configuration/serialization#message-envelope)
