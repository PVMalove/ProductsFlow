# Payment · Доменный слой

Определяет правила авторизации и допустимые переходы платежа.

## Структура

- [`entities/payment_authorization.py`](entities/payment_authorization.py). Состояния авторизации, списания и отмены.
- [`repositories.py`](repositories.py). Порты хранения операций.
- [`unit_of_work.py`](unit_of_work.py). Граница согласованной записи.

## Границы

Переходы используют сумму и ключ операции. Интеграция с провайдером находится за портом приложения.

## Проверка

Из `backend/` выполните `make check pkg=payment-service` и `make test pkg=payment-service`.

[README сервиса](../../../README.md)
