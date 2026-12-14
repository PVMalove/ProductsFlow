# Support · Инфраструктура

Реализует хранилище обращения, очереди, оповещения и внешние клиенты.

## Структура

- [`db`](db/README.md). Основная БД, реплика списков, Telegram inbox и очереди приёма.
- [`db/telegram_receipts.py`](db/telegram_receipts.py). Устойчивые подтверждения с арендой и повторами.
- [`board_signals.py`](board_signals.py). Сигналы панели оператора через Redis.
- [`telegram_bot.py`](telegram_bot.py). Ограниченная загрузка и отправка через Telegram Bot API.
- [`audio`](audio/README.md). S3 для аудио витрины и клиент Whisper.
- [`security`](security/README.md). Проверка токенов и границ авторизации.

## Границы

Перед уведомлением проверяется действующая привязка чата. Временное аудио витрины удаляется после обработки.

## Проверка

Из `backend/` выполните `make check pkg=support-service` и `make test pkg=support-service`.

[README сервиса](../../README.md)

`cqrs_metrics.py` регистрирует исходы и длительность команд и запросов
Ticket. HTTP-хост публикует счётчик `support_cqrs_requests_total` и
гистограмму `support_cqrs_duration_ms` через существующий `/metrics`.
Метки содержат тип операции и категорию исхода. Идентификаторы, тексты
обращений и данные авторизации в метрики не попадают.

`worker_metrics.py` содержит OTLP-инструменты с именами C# Support для
TicketWorker, VoiceWorker и TelegramWorker. `cqrs_metrics.py` также
экспортирует `support.cqrs.requests` и `support.cqrs.duration_ms` с тегами
`handler`, `kind`, `outcome` и `error_type`.

Миграция `0012_outbox_leases` добавляет к существующему outbox токен
аренды, индексы попыток и очистки, а также триггер `NOTIFY`.
Репозиторий продолжает складывать события в одной транзакции с тикетом.
