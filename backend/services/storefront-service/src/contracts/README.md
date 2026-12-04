# Storefront · Контракты

Определяет данные на границе клиентской витрины.

## Структура

- [`catalog.py`](catalog.py). Карточки, пагинация и результаты поиска.
- [`order.py`](order.py). Клиентские представления корзины и заказа.

## Границы

У моделей нет зависимости от Redis или gRPC-клиентов.

## Проверка

Из `backend/` выполните `make check pkg=storefront-service` и `make test pkg=storefront-service`.

[README сервиса](../../README.md)
