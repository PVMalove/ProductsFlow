# Архитектура

`hosts/http_api` содержит HTTP-точки входа, схемы и корень композиции FastAPI.
HTTP-обработчики товара (`hosts/http_api/endpoints/products.py`,
`hosts/http_api/endpoints/product_images.py`) только транслируют запрос и ответ.
Команды товара лежат по одной на операцию в `src/core/application/commands/`,
запросы — по одному на операцию в `src/core/application/queries/`; у каждой
операции — неизменяемый DTO и выделенный handler с точкой входа `handle()`.
Вызывающий код использует публичные фасады пакетов команд и запросов
напрямую.

Application-код зависит от явных command/query-портов доступа к `Product` и
от портов read-модели владельца, поиска identity, хранилища картинок и
audit-чтений. Command-handler'ы владеют мутациями, query-handler'ы — видимостью,
пагинацией, audit'ом и чтением картинок.

Command-handler'ы загружают агрегат через command-порт `Product`, когда им
нужно авторизовать или провалидировать мутацию; они не приводят репозиторий к
query-порту — query-порты зарезервированы за query-handler'ами.
`ProductVisibilityPolicy` (ADR 0008) остаётся в `core/domain`. SQLAlchemy-реализации
собираются только в `hosts/http_api/dependencies.py`, а HTTP-хост маппит application-ошибки
на неизменный HTTP-статус и контракт ответа.

## Запуск

`catalog-migrator` применяет Alembic-миграции. Воркеры начинают работу после
успешной миграции. Затем `catalog-bootstrap` готовит MinIO и при включённом сиде
дожидается проекции администратора в `OwnerReadModel`. HTTP API запускается после
bootstrap. Dockerfile задаёт отдельные точки входа для API, мигратора, проекции
владельца, outbox, поиска и периодической сверки индекса.

## Фоновые процессы: проекция владельцев, outbox и поиск (ADR 0011)

`hosts/owner_worker.py` запускает отдельный процесс Catalog (ADR 0010). Он объявляет топологию
`catalog.user-events` через `kernel-platform`, потребляет пять
поддерживаемых события `user.*.v1` (включая разреженные payload'ы текущей
доменной модели identity) и применяет каждый снепшот владельца через
inbox/version-guard'ы `owner_read_model` (ADR 0011): не read-then-write —
конкурентные писатели (событийный консьюмер и синхронный добор при холодном
промахе) разрешаются атомарным upsert с проверкой версии по
`last_applied_outbox_id`. Событие `user.deleted.v1` выключает владельца в
этой же проекции, поэтому чтение товара и котировка видят удаление. После
обновления воркера ранее отклонённые `user.deleted.v1` из `catalog.user-events.dlq`
можно повторно доставить в `catalog.user-events` с исходным идентификатором.

`hosts/outbox_worker.py` публикует строки Catalog transactional outbox в topic
exchange RabbitMQ. Индексируемые мутации `Product` несут полный
`product.*.v2` snapshot и монотонный `search_revision`, сохранённые в той же
транзакции, что и модель Товара; удаление несёт только versioned tombstone
`{product_id, user_id, search_revision}`. `hosts/search_worker.py` потребляет
снимки и tombstone через quorum-очередь с ограниченной retry-лестницей и DLQ,
поэтому poison-сообщение не блокирует последующие Товары. OpenSearch применяет
external versioning: устаревшие snapshots и tombstone подтверждаются как уже
превзойдённые и не могут изменить более свежий документ.

`hosts/search_reindex.py` строит новое поколение индекса из PostgreSQL keyset
snapshot'ов, дважды throttled-reconcile'ит их, а затем атомарно переключает
публичный alias. Пока идёт bootstrap, worker зеркалирует Product, tombstone и
Owner visibility updates в старое и новое поколения; это закрывает окно между
снимком и alias switch. `--reconcile-only` подходит для ночной сверки, а
`--product-id` — для точечного reindex после устранения причины DLQ; удалённый
Товар вместо этого безопасно replay'ится его tombstone из DLQ. Публичный query
handler зависит только от порта поисковой read-model; его OpenSearch-адаптер
фильтрует деактивированные Товары.

## Кэш первой страницы и наблюдаемость поиска (issue #293)

`infrastructure/search/cache.py`'s `CachedProductSearch` — декоратор над
`ProductSearchPort`, а не отдельная реализация: `hosts/http_api/main.py` оборачивает
`OpenSearchProductSearch` им же, так что `SearchProductsQueryHandler` и HTTP-
слой вообще не знают о существовании Redis. Кэшируется только страница без
курсора, ключ — нормализованные `q`/`category`/`min_price`/`max_price`/
`sort`/`limit`; протухание чисто по TTL, адресной инвалидации на Product-
мутации нет. Сбой Redis (get/set) не роняет поиск — декоратор считает это
промахом и логирует warning.

`infrastructure/metrics/search_metrics.py` держит Prometheus-метрики
для `catalog-api` (`GET /metrics`) и `catalog-search-worker` (свой
`prometheus_client`-HTTP-сервер, т.к. это не FastAPI-процесс — порт
`Settings.catalog_search_worker_metrics_port`). `PendingEventTracker`
отслеживает возраст сообщений, которые воркер сейчас активно обрабатывает
(RabbitMQ не даёт неразрушающе заглянуть в голову очереди); DLQ depth
опрашивается через RabbitMQ Management API по имени `{queue}.dlq` — та же
конвенция, что `messaging_rabbitmq.topology.declare_topology` использует для
остальных consumer'ов платформы. `catalog.search-events.dlq` создаётся вместе
с основной очередью; до старта worker метрика корректно остаётся на нуле (404
от Management API).

## Изображения товара (ADR 0002, ADR 0003)

`hosts/http_api/endpoints/product_images.py` устроен так же, как `products.py`: модели
запроса `api/schemas.py` (`ProductImageGetRequest`, `ProductImageUploadRequest`,
`ProductImageDeleteRequest`) владеют всей транспортной валидацией — включая
проверку content-type и размера в `ProductImageUploadRequest.to_command()`,
которая теперь бросает `ProductImageUnsupportedMediaTypeError`/
`ProductImageTooLargeError` (`application/errors.py`) вместо сырого
`HTTPException` в роутере. Три обработчика картинки возвращают
`Result[ProductImageView]`/`Result[ProductImageMutation]`/`Result[None]`,
разворачиваемые `match_result` точно так же, как `get_product`/`activate_product`.
`GetProductImageQueryHandler` и оба handler'а мутации сохраняют существующие
короткие пути `raise ProductNotFoundError`/`ProductImageNotFoundError` для
случаев «не найден»/«не виден» — та же гибридная форма (raise для отсутствия,
`Result` для успеха), что уже использует `get_product.py`. `DELETE` возвращает
`200` с `data: null`.

Эндпоинт загрузки вызывает `UpsertProductImageCommandHandler`, а затем
`GetProductImageQueryHandler` — два отдельных вызова handler'а, а не
роутер-оркестрацию, которую ADR 0002 запрещает в остальных местах: это
исключение оправдано тем, что `ProductImageMutation` намеренно несёт только
`replaced: bool` и никогда query-side View (command/query-разделение, которое
кодовая база явно тестирует). Небольшой хелпер `_unwrap()` в
`product_images.py` существует только потому, что ответ загрузки должен
выбрать статус-код по флагу `replaced` мутации до второго вызова — форма, в
которую `match_result` не вписывается.

## Проекция продаж

`catalog-sales-worker` применяет `order.completed.v1` из долговечной подписки
`catalog.sales-events`. Идентификатор заказа защищает счётчики от повторной
доставки, в том числе при новом AMQP ID. Счётчики товаров и отметка о заказе
фиксируются в одной транзакции. Поздние события увеличивают объём продаж,
сохраняя максимальную дату продажи. Проекция хранится в `catalog_product_sales`
и допускает продажу до появления товара в остальных проекциях.

Миграция Order дополняет ещё не отправленные события из строк заказа. Старый
формат без позиций принимается как факт завершения без данных для счётчика.
Опубликованная историческая статистика требует отдельного восстановления
из Order.

## Проекция остатков

Тот же воркер потребляет `inventory.stock_updated.v1` из отдельной
долговечной очереди `catalog.stock-events`. `catalog_product_stock` хранит
доступное и зарезервированное количество по товару. Запись обновляется только
событием с большим числовым `message_id` Inventory, поэтому повторная и
запоздалая доставка не возвращают старый остаток.

## Внутренние котировки gRPC

Профиль Compose `grpc` запускает `catalog-grpc` на внутреннем порту 8081.
Сервис поддерживает одиночный запрос и до ста уникальных позиций в пакете.
Он проверяет JWT покупателя через JWKS Identity и читает цены и активность
владельцев одним SQL-запросом. Ответ сохраняет порядок запроса. Если хотя бы
одна позиция недоступна, весь запрос котировки завершается отказом.

В `APP_ENV=prod` задайте `CATALOG_GRPC_TLS_CERT_PATH` и
`CATALOG_GRPC_TLS_KEY_PATH` внутри тома `/run/catalog-grpc-tls`.
Контракт совместим с `productsflow.catalog.v1.CatalogQuoteService` из C#.
После правки протокола сгенерируйте Python-модули из каталога backend.

```bash
uv run --with grpcio-tools==1.86.0 python -m grpc_tools.protoc \
  -I libs/kernel-platform/src \
  --python_out=libs/kernel-platform/src \
  --pyi_out=libs/kernel-platform/src \
  --grpc_python_out=libs/kernel-platform/src \
  libs/kernel-platform/src/kernel_platform/grpc_contracts/catalog_quote.proto
```

### Чтение витрины по gRPC

`CatalogReadService` включается через `CATALOG_GRPC_READ_TOKEN_FILE` в
профиле `grpc`. BFF передаёт выделенный служебный токен, без токена
покупателя. Production-профиль использует TLS. List, Get и Batch читают
публичные карточки, проекции остатков и продаж. Search сверяет видимость
найденных товаров с PostgreSQL, поэтому устаревший индекс не возвращает
скрытую карточку. Отсутствующий снимок остатков отображается как отсутствие
доступного остатка.

### Kafka для событий продаж

`CATALOG_KAFKA_BOOTSTRAP_SERVERS` подключает Catalog к топику `productsflow.order.events.v1` параллельно с RabbitMQ на время миграции. Оба транспорта обновляют одну PostgreSQL-проекцию. Дедупликация выполняется по идентификатору заказа внутри транзакции. Kafka-offset фиксируется после успешной записи проекции. Для повреждённого сообщения offset фиксируется после подтверждения публикации в `productsflow.order.events.v1.dlq.v1`.

Перед включением создайте оба топика и предоставьте доступ брокеру от Order и Catalog. TLS включён по умолчанию. Для частного центра сертификации укажите `CATALOG_KAFKA_CA_FILE` под `/run/catalog-kafka-ca`. Локальный тест с отдельным Kafka запускается с `PRODUCTSFLOW_TEST_KAFKA_BROKER`.

### Делегированные котировки для Order

Пара `CATALOG_CHECKOUT_KEYCLOAK_ISSUER` и `CATALOG_CHECKOUT_KEYCLOAK_JWKS_URL` включает проверку делегированных токенов для gRPC-котировок. Требуются аудитория `catalog-checkout`, клиент `order-api` и scope `checkout-quote`. Текущие вызовы котировок с токеном Identity продолжают использовать существующие ключи Identity.
