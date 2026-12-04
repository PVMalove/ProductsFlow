# Payment · PostgreSQL

Хранит авторизации, статусы операций и идентификаторы для сверки.

## Состав

- [`alembic`](alembic)
- [`engine.py`](engine.py)
- [`entity_configurations`](entity_configurations)
- [`payment_repository.py`](payment_repository.py)
- [`unit_of_work.py`](unit_of_work.py)

## Правило слоя

ORM и миграции описывают локальную схему сервиса. Репозитории фиксируют изменения через Unit of Work. Прикладные сценарии используют порты.

[Описание родительского слоя](../README.md)
