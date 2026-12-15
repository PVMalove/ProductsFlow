# Catalog · Хосты

Запускает HTTP и gRPC, миграции и подписчиков каталога.

## Структура

- [`http_api/main.py`](http_api/main.py). Композиция REST v1 и v2.
- [`grpc_api.py`](grpc_api.py). Авторизованный коммерческий снимок для Order.
- [`grpc_read.py`](grpc_read.py). Чтение публичной витрины.
- [`owner_worker.py`](owner_worker.py). Локальная проекция аккаунтов Identity для доступа к товарам.
- [`owner_barrier_worker.py`](owner_barrier_worker.py). Транзакционный барьер записи и подписанное подтверждение Identity.
- [`search_worker.py`](search_worker.py). Индексация товаров и проекция активности владельцев для поиска.
- [`search_reindex.py`](search_reindex.py). Переиндексация поиска.
- [`read_model_worker.py`](read_model_worker.py). Остатки и продажи в основной базе.
- [`card_projector_migrator.py`](card_projector_migrator.py). Миграции отдельной базы карточек.
- [`card_projector_worker.py`](card_projector_worker.py). Отдельные карточки из событий Catalog, Identity, Inventory и Order.
- [`outbox_worker.py`](outbox_worker.py). Публикация событий Catalog.
- [`migrator.py`](migrator.py). Применение миграций.

- [Описание пакета http_api](http_api/README.md)

## Границы

У HTTP, gRPC и фоновых процессов отдельный запуск. RabbitMQ остаётся источником событий проекций, Kafka дополняет поток завершённых заказов.

HTTP-хост и заполнение демоданными собирают один прикладной модуль мутаций картинки. HTTP-обработчик отображает результат замены в статус 200 или 201 и читает представление картинки отдельным запросом.

## Проверка

Из `backend/` выполните `make check pkg=catalog-service` и `make test pkg=catalog-service`.

[README сервиса](../../README.md)

## Композиция и ресурсы

Хосты используют [контейнер Catalog](../core/container.py). HTTP открывает PostgreSQL, HTTP-клиент Identity, OpenSearch и Redis. Потребители событий отдельно открывают RabbitMQ. Reindex использует PostgreSQL и OpenSearch. Создание bucket выполняет bootstrap.

Воркер Catalog берёт короткую аренду записей PostgreSQL перед публикацией
в RabbitMQ. По умолчанию два издателя работают в отдельных каналах
с Publisher Confirms. `CATALOG_OUTBOX_PARALLEL_PUBLISHERS` задаёт их число.

При включённой изоляции gRPC требует метаданные `x-catalog-tenant`.
Checkout Quote проверяет членство по UUID пользователя из проверенного
токена. Внутреннее чтение карточек использует сервисный токен и область
данных выбранного tenant.

`CATALOG_READ_MODEL_DATABASE_URL` открывает отдельный пул для gRPC карточек.
Для проверки текущей видимости результатов OpenSearch хост читает тот же
контур карточек. Контракт и схема описаны в [README адаптера](../infrastructure/read_model/README.md).

Проектор карточек открывает основные пулы настроенных PostgreSQL-шардов и подписку RabbitMQ
`catalog.read-model-events`. Перед подпиской он проверяет таблицы проекции.
Потребитель подтверждает сообщение после записи в PostgreSQL и использует
общую очередь повторов и DLQ.

Один и тот же реестр `CATALOG_READ_MODEL_SHARDING` используется в gRPC,
проекторе и миграторе. Только gRPC открывает пулы реплик и проверяет их лаг.

При включённом `CATALOG_READ_MODEL_CACHE` gRPC открывает Redis для карточек
и первой страницы витрины. Поиск и пакетное чтение проверяют видимость в
выделенной PostgreSQL-проекции.

[`sqlserver_outbox_worker.py`](sqlserver_outbox_worker.py) читает
`dbo.outbox_messages` из базы записи Catalog. Короткую аренду и
подтверждение защищает токен SQL Server. RabbitMQ, повтор отправки и очистка
старых подтверждённых записей используют те же компоненты, что и PostgreSQL.

В профиле SQL Server gRPC читает checkout-котировки и проверяет членство
в базе записи SQL Server. Публичные карточки в этом профиле используют
выделенную PostgreSQL-проекцию.

В профиле записи SQL Server HTTP, воркер владельцев и воркеры поиска
выбирают SQL Server при заданном `CATALOG_SQLSERVER_DATABASE_URL`.
Обработчик барьера записывает неактивность владельца и подписанное
подтверждение для Identity в одной транзакции. Подтверждение доставляет
выделенный SQL Server outbox воркер. HTTP проверяет владельца и членство
в tenant в сессии команды.

`sqlserver_migrator.py` применяет схему записи Catalog в отдельном процессе
и завершает работу. Приложение и воркеры используют подготовленную БД.

## Kubernetes

[Helm и Argo CD](../../helm/README.md) описывают миграции и отдельные Deployment для хостов api, grpc, owner, outbox, search, cards.
