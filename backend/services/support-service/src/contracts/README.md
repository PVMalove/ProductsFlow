# Support · Контракты

Определяет представления обращения и сообщения.

## Структура

- [`intake.py`](intake.py). Статус принятого обращения.
- [`ticket.py`](ticket.py). Карточки обращений, сообщения и история.
- [`ticket_status.py`](ticket_status.py). Публичный статус обращения.

## Границы

Данные хранятся на границе как стабильные типы, которые сериализуют HTTP-хосты.

## Проверка

Из `backend/` выполните `make check pkg=support-service` и `make test pkg=support-service`.

[README сервиса](../../README.md)
