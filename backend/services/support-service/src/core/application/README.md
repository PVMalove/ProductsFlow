# Support · Прикладной слой

Управляет обращениями, сообщениями и доступом операторов.

## Структура

- [`commands/accept_intake.py`](commands/accept_intake.py). Приём текста или аудио с идемпотентным ключом.
- [`queries/get_intake.py`](queries/get_intake.py). Статус приёма для автора.
- [`commands/issue_telegram_grant.py`](commands/issue_telegram_grant.py). Одноразовый код привязки Telegram.
- [`commands/create_ticket.py`](commands/create_ticket.py). Создание обращения.
- [`commands/change_ticket_status.py`](commands/change_ticket_status.py). Изменение статуса.
- [`commands/process_user_deletion.py`](commands/process_user_deletion.py). Очистка после удаления пользователя.
- [`queries/list_admin_tickets.py`](queries/list_admin_tickets.py). Список оператора.
- [`queries/get_ticket_detail.py`](queries/get_ticket_detail.py). Обращение и постраничная история сообщений.

## Границы

Обращения и права проверяются в приложении. Отдельные запросы списков могут использовать реплику.

## Проверка

Из `backend/` выполните `make check pkg=support-service` и `make test pkg=support-service`.

[README сервиса](../../../README.md)

Команды и запросы Ticket, приёма обращений и выдачи кода Telegram
подключаются через декоратор метрик в контейнере.
Обработчики сохраняют исходные результаты и исключения.
