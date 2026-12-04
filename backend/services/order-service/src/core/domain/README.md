# Order · Доменный слой

Определяет корзину, заказ, ключи повторов и допустимые переходы.

## Структура

- [`entities/cart.py`](entities/cart.py). Корзина, версия и операции со строками.
- [`entities/order.py`](entities/order.py). Снимок покупки, состояние саги и шаги компенсации.
- [`entities/idempotency_key.py`](entities/idempotency_key.py). Ключ идемпотентности.
- [`repositories.py`](repositories.py). Порты персистентности.

## Границы

Заказ хранит снимок цены и количества. Неизвестный исход списания требует сверки. Компенсация освобождает выделение и авторизацию.

## Проверка

Из `backend/` выполните `make check pkg=order-service` и `make test pkg=order-service`.

[README сервиса](../../../README.md)
