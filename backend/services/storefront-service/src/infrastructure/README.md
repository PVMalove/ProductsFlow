# Storefront · Инфраструктура

Подключает внутренние gRPC-клиенты и хранилище Web-сессий.

## Структура

- [`catalog_rpc.py`](catalog_rpc.py). Публичное чтение Catalog.
- [`profile_rpc.py`](profile_rpc.py). Identity Profile и состояние аккаунта.
- [`order_rpc.py`](order_rpc.py). Order Customer и token exchange.
- [`web_sessions.py`](web_sessions.py). Redis, шифрование, ротация и блокировка refresh.
- [`settings.py`](settings.py). Настройки соединений и путей секретов.

## Границы

Web-сессии хранятся в Redis. Собственной БД товаров, пользователей или заказов у BFF нет.

## Проверка

Из `backend/` выполните `make check pkg=storefront-service` и `make test pkg=storefront-service`.

[README сервиса](../../README.md)

Проверка готовности Web-сессий отправляет Redis `PING` через рабочий пул.
Проба ограничена тремя секундами.

`grpc_resilience.py` держит отдельный Circuit Breaker для Catalog, Identity
и Order. Web и iOS используют общий бюджет каждой зависимости. Повтор
выполняется один раз после `UNAVAILABLE` для идемпотентных чтений.
Мутации корзины, checkout, котировка и отмена выполняют один RPC.
В gRPC-метаданные передаётся текущий W3C trace context.
