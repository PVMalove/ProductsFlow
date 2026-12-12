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
- [`historical_reconciliation.py`](historical_reconciliation.py). Выбирает исторические деактивации, сохраняет статус проверки и пишет аудит.

## Правило слоя

ORM и миграции описывают локальную схему сервиса. Репозитории фиксируют изменения через Unit of Work. Прикладные сценарии используют порты.

[Описание родительского слоя](../README.md)

Опубликованные записи outbox удаляются пачками через семь дней.
Срок задаёт `IDENTITY_OUTBOX_RETENTION__RETENTION_DAYS`, очистку отключает
`IDENTITY_OUTBOX_RETENTION__ENABLED=false`.

Аренда реактивации сохраняется до запроса в Keycloak. Успешное завершение
проверяет токен аренды и фиксирует новую активность, состояние операции
и событие исходящего outbox в одной транзакции.
