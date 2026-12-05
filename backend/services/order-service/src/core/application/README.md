# Order · Прикладной слой

Управляет корзиной, подтверждением checkout и переходами саги.

## Структура

- [`commands/confirmed_checkout.py`](commands/confirmed_checkout.py). Сверка версии корзины и ожидаемой суммы.
- [`commands/checkout.py`](commands/checkout.py). Создание заказа и сохранение коммерческих данных.
- [`commands/cancel_order.py`](commands/cancel_order.py). Отмена до списания.
- [`commands/reconcile_capture.py`](commands/reconcile_capture.py). Сверка неоднозначного списания.
- [`queries/confirmed_checkout.py`](queries/confirmed_checkout.py). Расчёт quote и результат по ключу checkout.

## Границы

Снимок Catalog получаем до блокировки корзины. Перед записью проверяем версию корзины в транзакции. Повтор использует зафиксированный заказ.

`ApplyCustomerDeletionCommandHandler` обрабатывает удаление покупателя в одном Unit of Work. Он сохраняет анонимизацию, команды компенсации и удаляет ключи повтора checkout. Checkout проверяет удаление до чтения повтора и перед записью после quote. Администратор может читать заказ без данных покупателя.

## Проверка

Из `backend/` выполните `make check pkg=order-service` и `make test pkg=order-service`.

[README сервиса](../../../README.md)
