# Inventory · Инфраструктура

Реализует Unit of Work, конкурентные изменения остатков и аудит.

## Структура

- [`db/inventory_repository.py`](db/inventory_repository.py). Репозиторий с блокировкой строки и снимками outbox.
- [`db/entity_configurations/models.py`](db/entity_configurations/models.py). ORM и ограничения PostgreSQL.
- [`db/audit.py`](db/audit.py). Журнал корректировок.
- [`db/alembic`](db/alembic). История схемы.

- [Реестр метрик саги](metrics/README.md)
- [Описание пакета db](db/README.md)

## Границы

Резерв и изменение счётчика фиксируются атомарно. Реплика используется только для чтения REST v2.

## Проверка

Из `backend/` выполните `make check pkg=inventory-service` и `make test pkg=inventory-service`.

[README сервиса](../../README.md)
