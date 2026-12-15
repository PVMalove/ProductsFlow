# Support · Хосты

Поднимает HTTP, WebSocket операторов и асинхронный приём обращений.

## Структура

- [`http_api/main.py`](http_api/main.py). Композиция REST v1/v2, webhook и WebSocket.
- [`http_api/endpoints/intakes.py`](http_api/endpoints/intakes.py). Текстовый и голосовой приём с ключом повторов.
- [`ticket_worker.py`](ticket_worker.py). Проекция пользователей, удаление аккаунтов и создание тикетов из готовых заявок.
- [`telegram_worker.py`](telegram_worker.py). Входящий inbox и доставка подтверждений.
- [`intake_worker.py`](intake_worker.py). Получение аудио, вызов Whisper и фиксация транскрипта.
- [`migrator.py`](migrator.py). Миграции Support.

- [Описание пакета http_api](http_api/README.md)

## Границы

HTTP подтверждает приём до фонового создания обращения. Панель оператора получает сигнал об изменении и заново читает авторизованное состояние.

## Проверка

Из `backend/` выполните `make check pkg=support-service` и `make test pkg=support-service`.

[README сервиса](../../README.md)

## Композиция и ресурсы

HTTP использует PostgreSQL, Redis и настроенное хранилище аудио. RabbitMQ открывает обработчик проекций и outbox. Воркеры обращений и Telegram открывают свои HTTP-клиенты, а bootstrap проверяет PostgreSQL. Подробнее в [ADR 0017](../../../../../docs/adr/0017-dependency-injector-composition-roots.md).

Воркер тикетов создаёт обращения из текста и готовых транскриптов.
Голосовой воркер берёт только заявки, которым нужно распознавание, и
сохраняет транскрипт по токену аренды. Обработка текста доступна при
отключённом Whisper. Тикет, отметка о завершении и уведомление Telegram
фиксируются одной транзакцией.

HTTP, TicketWorker, VoiceWorker и TelegramWorker экспортируют метрики
OpenTelemetry через `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT`. TicketWorker
считает подтверждённые публикации и отложенные повторные попытки после
фиксации пакета outbox. VoiceWorker измеряет операции с действующей
арендой. TelegramWorker считает обработанные обновления и подтверждённые
отправки уведомлений.

TicketWorker забирает пакеты outbox короткими арендами PostgreSQL,
освобождает транзакцию и публикует с RabbitMQ Publisher Confirms.
`LISTEN/NOTIFY` будит издателей после записи пакета, периодический опрос
подбирает пропущенные уведомления и просроченные аренды. Старый токен
аренды теряет право завершить отправку. Очистка опубликованных сообщений
включается отдельно через `SUPPORT_OUTBOX_RETENTION__ENABLED`.

## Kubernetes

[Helm и Argo CD](../../helm/README.md) описывают миграции и отдельные Deployment для хостов api, ticket, telegram, voice.
