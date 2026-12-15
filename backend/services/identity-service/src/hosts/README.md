# Identity · Хосты

Запускает HTTP, gRPC-профиль и фоновые процессы Identity.

## Структура

- [`http_api/main.py`](http_api/main.py). FastAPI, авторизация, REST v2 и локальный JWT.
- [`grpc_profile.py`](grpc_profile.py). Профиль по делегированному токену Keycloak.
- [`keycloak_worker.py`](keycloak_worker.py). Сверка аккаунта и отзыв сессий.
- [`bind_keycloak_profile.py`](bind_keycloak_profile.py). Операторская привязка subject к пользователю.
- [`outbox_worker.py`](outbox_worker.py). Доставка событий потребителям.
- [`workers`](workers/README.md). Обработчик подтверждения барьера деактивации.
- [`migrator.py`](migrator.py). Миграции PostgreSQL.

- [Описание пакета http_api](http_api/README.md)
- [`http_api/endpoints/keycloak_reconciliations.py`](http_api/endpoints/keycloak_reconciliations.py). Административная постановка исторических сверок и чтение статуса.

## Границы

Профиль учитывает активность в основной БД. Пока операция Keycloak ожидает выполнения, профиль закрыт для вызывающего.

## Проверка

Из `backend/` выполните `make check pkg=identity-service` и `make test pkg=identity-service`.

[README сервиса](../../README.md)

## Композиция и ресурсы

`create_app(container)` привязывает маршруты к отдельному контейнеру. HTTP использует PostgreSQL и локальные JWT. RabbitMQ открывает outbox-воркер, а клиенты Keycloak и JWKS принадлежат своим процессам. Bootstrap и операторская команда используют только PostgreSQL. Подробнее в [ADR 0017](../../../../../docs/adr/0017-dependency-injector-composition-roots.md).

Воркер Identity арендует строки outbox короткой транзакцией PostgreSQL,
затем ждёт подтверждения RabbitMQ без удержания блокировок. Обновить запись
может только воркер с действующим токеном аренды.

Воркер Keycloak обрабатывает отдельную очередь реактивации. Временная ошибка
или несовпадение привязки фиксируются в статусе операции, а очередная
попытка планируется с задержкой. Локальная активация публикуется после
подтверждённого включения профиля в Keycloak.

В Kubernetes API, Profile gRPC и оба воркера используют отдельные Deployment.
Job применяет миграции с отдельным доступом к PostgreSQL перед запуском хостов.
[Helm и Argo CD](../../helm/README.md)
