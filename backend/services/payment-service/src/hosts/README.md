# Payment · Хосты

Запускает HTTP, обработчик команд Order, outbox и миграции.

## Структура

- [`http_api/main.py`](http_api/main.py). FastAPI для внутренних операций Payment.
- [`saga_worker`](saga_worker/README.md). Исполнение команд саги и доставка результатов.
- [`outbox_worker.py`](outbox_worker.py). Публикация подтверждённых локальных событий.
- [`migrator.py`](migrator.py). Миграции PostgreSQL.

- [Описание пакета http_api](http_api/README.md)

## Границы

Тестовый PSP требует явно заданный непроизводственный `APP_ENV`. Фоновый обработчик разделяет состояние локальной операции и результат внешнего вызова.

## Проверка

Из `backend/` выполните `make check pkg=payment-service` и `make test pkg=payment-service`.

[README сервиса](../../README.md)

## Композиция и ресурсы

REST открывает PostgreSQL, клиент Identity и PSP. Saga Worker использует PostgreSQL, RabbitMQ и PSP. Outbox открывает собственную подписку PostgreSQL на уведомления и соединение RabbitMQ. Bootstrap проверяет PostgreSQL. Подробнее в [ADR 0017](../../../../../docs/adr/0017-dependency-injector-composition-roots.md).
