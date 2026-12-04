# Payment · Прикладной слой

Оркестрирует вызовы провайдера и меняет состояние авторизации.

## Структура

- [`commands/authorize_payment.py`](commands/authorize_payment.py). Идемпотентная авторизация.
- [`commands/capture_payment.py`](commands/capture_payment.py). Списание по авторизации.
- [`commands/void_payment.py`](commands/void_payment.py). Отмена авторизации.
- [`commands/reconcile_capture.py`](commands/reconcile_capture.py). Уточнение неоднозначного списания.
- [`queries/lookup_payment.py`](queries/lookup_payment.py). Чтение известного результата операции.

## Границы

Действия выполняются через порт PSP. При сетевой неопределённости сверка устанавливает исход операции перед повтором.

## Проверка

Из `backend/` выполните `make check pkg=payment-service` и `make test pkg=payment-service`.

[README сервиса](../../../README.md)
