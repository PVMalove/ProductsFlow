# Inventory · Прикладной слой

Изменяет остаток, создаёт и освобождает резервы и отвечает на запросы чтения.

## Структура

- [`commands/adjust_inventory_stock.py`](commands/adjust_inventory_stock.py). Аудируемая корректировка.
- [`commands/reserve_inventory_lines.py`](commands/reserve_inventory_lines.py). Резерв по строкам одного заказа.
- [`commands/allocate_inventory_reservation.py`](commands/allocate_inventory_reservation.py). Распределение зарезервированного остатка.
- [`commands/release_inventory_reservation.py`](commands/release_inventory_reservation.py). Освобождение резерва или распределения.
- [`queries/get_stock.py`](queries/get_stock.py). Представление общего, доступного и зарезервированного количества.

## Границы

Запрос чтения допускает реплику. Решения о резервировании, выделении и корректировке выполняются по данным основной БД.

## Проверка

Из `backend/` выполните `make check pkg=inventory-service` и `make test pkg=inventory-service`.

[README сервиса](../../../README.md)

`inventory_projection.py` преобразует события в документы остатков и резервов.
Здесь же проверяются идентификаторы, инварианты количества и версия проекции.
Код сохраняет проекции через порт, который реализует MongoDB-адаптер.
