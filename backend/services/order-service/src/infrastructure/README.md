# Order · Инфраструктура

Реализует хранение саги, локальные транзакции и связь с Catalog.

## Структура

- [`db/cart_repository.py`](db/cart_repository.py). Версия корзины и блокировки изменений.
- [`db/order_repository.py`](db/order_repository.py). Снимок заказа, ключ повтора и состояния.
- [`amqp`](amqp/README.md). Контракты сообщений Inventory и Payment.
- [`http/catalog_client.py`](http/catalog_client.py). Совместимый Catalog HTTP-адаптер.
- [`rpc/delegating_catalog.py`](rpc/delegating_catalog.py). Token exchange и gRPC quote.

- [Описание пакета db](db/README.md)

- [Описание пакета http](http/README.md)

- [Описание пакета rpc](rpc/README.md)

## Границы

Outbox и изменения заказа сохраняются в одной транзакции. Опубликованное событие допускает повтор доставки.

## Проверка

Из `backend/` выполните `make check pkg=order-service` и `make test pkg=order-service`.

[README сервиса](../../README.md)
