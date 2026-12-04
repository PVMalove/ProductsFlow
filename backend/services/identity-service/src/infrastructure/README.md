# Identity · Инфраструктура

Реализует хранение Identity, проверку токенов и внешнюю синхронизацию.

## Структура

- [`db`](db/README.md). PostgreSQL, репозитории, аудит, привязки Keycloak и очередь синхронизации.
- [`keycloak/admin.py`](keycloak/admin.py). Проверка subject и вызовы Keycloak Admin API.
- [`security`](security/README.md). Пароли и локальные JWT.

- [Описание пакета keycloak](keycloak/README.md)

## Границы

Статус аккаунта и задача синхронизации фиксируются вместе. Ошибки внешнего вызова оставляют задачу доступной для повторной попытки.

## Проверка

Из `backend/` выполните `make check pkg=identity-service` и `make test pkg=identity-service`.

[README сервиса](../../README.md)
