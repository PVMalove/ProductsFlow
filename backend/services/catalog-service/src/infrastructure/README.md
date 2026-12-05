# Catalog · Инфраструктура

Реализует хранилище Catalog и клиентские адаптеры.

## Структура

- [`db`](db/README.md). PostgreSQL, Unit of Work, карточки, владелец и журнал событий.
- [`identity_gateway.py`](identity_gateway.py). Дополнительные сведения о вызывающем из Identity.
- [`search`](search/README.md). Индекс OpenSearch, кеш поиска и обработка проекций.
- [`storage.py`](storage.py). S3 и ограниченный кеш подписанных ссылок.
- [`kafka/sales.py`](kafka/sales.py). Kafka consumer для завершённых заказов.
- [`sales_projection.py`](sales_projection.py). Идемпотентная статистика продаж.

- [Описание пакета kafka](kafka/README.md)

## Границы

В одной транзакции сохраняются состояние и outbox. Индекс поиска и проекции обновляются асинхронно. Дедупликация продаж использует идентификатор заказа.

S3-адаптер читает прежний объект порциями с ограничением размера. Эту копию прикладной слой использует для компенсации при замене картинки по стабильному ключу.

## Проверка

Из `backend/` выполните `make check pkg=catalog-service` и `make test pkg=catalog-service`.

[README сервиса](../../README.md)
