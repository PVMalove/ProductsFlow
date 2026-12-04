# Order · Контракты

Определяет корзину, заказ и публичное представление причин отказа.

## Структура

- [`cart.py`](cart.py). Снимок корзины и строк.
- [`order.py`](order.py). Публичный заказ, строки и поля checkout.

## Границы

Клиентское представление скрывает шаги саги. gRPC-адаптеры используют протофайлы kernel-platform.

## Проверка

Из `backend/` выполните `make check pkg=order-service` и `make test pkg=order-service`.

[README сервиса](../../README.md)
