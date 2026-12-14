# Support · PostgreSQL

Хранит обращения, пользовательскую проекцию, приём Telegram и очереди обработки.

## Состав

- [`alembic`](alembic)
- [`engine.py`](engine.py)
- [`entity_configurations`](entity_configurations)
- [`intakes.py`](intakes.py). Идемпотентное сохранение и очереди обработки.
- [`intake_gateway.py`](intake_gateway.py). Приём текста и аудио, чтение статуса по автору и сигнал Redis после коммита.
- [`telegram.py`](telegram.py)
- [`telegram_receipts.py`](telegram_receipts.py)
- [`ticket_repository.py`](ticket_repository.py)
- [`unit_of_work.py`](unit_of_work.py)
- [`user_projection.py`](user_projection.py)

## Правило слоя

ORM и миграции описывают локальную схему сервиса. Репозитории фиксируют изменения через Unit of Work. Прикладные сценарии используют порты.

[Описание родительского слоя](../README.md)

Приём голоса разделён на транскрипцию и создание тикета. Готовность
определяется наличием текста в строке заявки. Истёкшую аренду может
забрать другой воркер. Создание тикетов удерживает строку до коммита и
проверяет актуальную проекцию автора.
