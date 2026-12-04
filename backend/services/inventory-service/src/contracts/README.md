# Inventory · Контракты

Хранит типы HTTP-представлений и имена событий остатков.

## Структура

- [`inventory.py`](inventory.py). Результат команды и представление для чтения.
- [`stock_events.py`](stock_events.py). Контракт обновления остатка для Catalog.

## Границы

Остатки выражены целым числом единиц. Контракты не импортируют адаптеры хранения.

## Проверка

Из `backend/` выполните `make check pkg=inventory-service` и `make test pkg=inventory-service`.

[README сервиса](../../README.md)
