# Identity · Хосты

Запускает HTTP, gRPC-профиль и фоновые процессы Identity.

## Структура

- [`http_api/main.py`](http_api/main.py). FastAPI, авторизация, REST v2 и локальный JWT.
- [`grpc_profile.py`](grpc_profile.py). Профиль по делегированному токену Keycloak.
- [`keycloak_worker.py`](keycloak_worker.py). Сверка аккаунта и отзыв сессий.
- [`bind_keycloak_profile.py`](bind_keycloak_profile.py). Операторская привязка subject к пользователю.
- [`outbox_worker.py`](outbox_worker.py). Доставка событий потребителям.
- [`workers`](workers/README.md). Фоновые команды и периодическая сверка по локальным задачам.
- [`migrator.py`](migrator.py). Миграции PostgreSQL.

- [Описание пакета http_api](http_api/README.md)

## Границы

Профиль учитывает активность в основной БД. Пока операция Keycloak ожидает выполнения, профиль закрыт для вызывающего.

## Проверка

Из `backend/` выполните `make check pkg=identity-service` и `make test pkg=identity-service`.

[README сервиса](../../README.md)
