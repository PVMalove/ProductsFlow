# Inventory · Доменный слой

Определяет остаток товара и состояние резерва заказа.

## Структура

- [`entities/inventory.py`](entities/inventory.py). Общее и зарезервированное количество.
- [`entities/reservation.py`](entities/reservation.py). Состояния и срок действия резерва.
- [`repositories.py`](repositories.py). Порты хранения.
- [`unit_of_work.py`](unit_of_work.py). Граница атомарности складских изменений.

## Границы

Доступный остаток вычисляется из количества и резерва. Существующее обязательство ограничивает уменьшение количества.

## Проверка

Из `backend/` выполните `make check pkg=inventory-service` и `make test pkg=inventory-service`.

[README сервиса](../../../README.md)
