# Identity · Прикладной слой

Управляет регистрацией, входом, учётной записью и аудитом.

## Структура

- [`commands/register_user.py`](commands/register_user.py). Регистрация пользователя.
- [`commands/login.py`](commands/login.py). Вход и выпуск токена Identity.
- [`commands/deactivate_user.py`](commands/deactivate_user.py). Деактивация с проверкой вызывающего.
- [`commands/delete_account.py`](commands/delete_account.py). Удаление аккаунта.
- [`queries/get_current_user.py`](queries/get_current_user.py). Данные текущего аккаунта.
- [`commands/enqueue_historical_reconciliations.py`](commands/enqueue_historical_reconciliations.py). Ограничивает размер пакета и выполняет запись в рамках Unit of Work.

## Границы

Команды используют Unit of Work. Прикладные запросы используют порты проекций. Адаптер Keycloak исполняет внешнюю часть жизненного цикла в отдельном процессе.

## Проверка

Из `backend/` выполните `make check pkg=identity-service` и `make test pkg=identity-service`.

[README сервиса](../../../README.md)
