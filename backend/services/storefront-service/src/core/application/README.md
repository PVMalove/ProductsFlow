# Storefront · Прикладной слой

Оркестрирует клиентские сценарии Web и iOS.

## Структура

- [`catalog.py`](catalog.py). Чтение публичной витрины через порт Catalog.
- [`profile.py`](profile.py). Получение активного профиля.
- [`order.py`](order.py). Входы для корзины и подтверждённого checkout.

## Границы

BFF собирает клиентские представления. Цены, резервирование и состояние заказа определяют доменные сервисы.

## Проверка

Из `backend/` выполните `make check pkg=storefront-service` и `make test pkg=storefront-service`.

[README сервиса](../../../README.md)
