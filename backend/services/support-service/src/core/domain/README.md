# Support · Доменный слой

Определяет состояния обращения и инварианты переписки.

## Структура

- [`entities/ticket.py`](entities/ticket.py). Агрегат обращения и операции над сообщениями.
- [`entities/ticket_message.py`](entities/ticket_message.py). Сообщение и правила редактирования.
- [`events`](events). Доменные события обращения.
- [`repositories.py`](repositories.py). Порты хранения и чтения.

## Границы

Домену неизвестны HTML, Telegram, Redis и распознавание аудио. Все каналы используют правила Ticket.

Обычный конструктор инициализирует состояние. Именованные фабрики сохраняют правила сценария создания и выпуск событий, а `reconstitute()` восстанавливает состояние из хранилища.

## Проверка

Из `backend/` выполните `make check pkg=support-service` и `make test pkg=support-service`.

[README сервиса](../../../README.md)
