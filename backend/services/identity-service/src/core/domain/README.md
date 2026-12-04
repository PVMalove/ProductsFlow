# Identity · Доменный слой

Определяет состояние пользователя и переходы его учётной записи.

## Структура

- [`entities/user.py`](entities/user.py). Пользователь, активация, деактивация и удаление.
- [`events`](events). Доменные факты жизненного цикла.
- [`value_objects`](value_objects). Типизированные идентификаторы и реквизиты.
- [`repositories.py`](repositories.py). Порты чтения и записи пользователя.

## Границы

В домене нет зависимости от JWT, Keycloak и PostgreSQL. Смена состояния проходит через методы User.

## Проверка

Из `backend/` выполните `make check pkg=identity-service` и `make test pkg=identity-service`.

[README сервиса](../../../README.md)
