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
