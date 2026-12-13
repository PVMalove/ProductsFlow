# Support · Прикладной слой

Управляет обращениями, сообщениями и доступом операторов.

## Структура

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

Команды и запросы Ticket подключаются через декоратор метрик в контейнере.
Обработчики сохраняют исходные результаты и исключения.
