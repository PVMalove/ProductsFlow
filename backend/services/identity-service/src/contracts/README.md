# Identity · Контракты

Определяет представления пользователя для границ приложения.

## Структура

- [`user.py`](user.py). Поля UserView и аудита согласно сценариям Identity.

## Границы

Секреты и хеш пароля остаются внутри сервиса. Контракт gRPC Profile объявлен в kernel-platform.

## Проверка

Из `backend/` выполните `make check pkg=identity-service` и `make test pkg=identity-service`.

[README сервиса](../../README.md)
