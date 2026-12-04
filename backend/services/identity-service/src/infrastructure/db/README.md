# Identity · PostgreSQL

Хранит пользователей, аудит, привязки Keycloak и задачи синхронизации.

## Состав

- [`alembic`](alembic)
- [`audit.py`](audit.py)
- [`engine.py`](engine.py)
- [`entity_configurations`](entity_configurations)
- [`keycloak_links.py`](keycloak_links.py)
- [`unit_of_work.py`](unit_of_work.py)
- [`user_repository.py`](user_repository.py)

## Правило слоя

ORM и миграции описывают локальную схему сервиса. Репозитории фиксируют изменения через Unit of Work. Прикладные сценарии используют порты.

[Описание родительского слоя](../README.md)
