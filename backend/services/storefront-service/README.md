# Storefront Service

FastAPI BFF для публичной витрины Web и iOS. Оба канала получают карточки товаров, список и поиск через внутренний CatalogReadService.

Маршруты относительно `/api/web/v1` и `/api/ios/v1`:

- `GET /catalog/products`
- `GET /catalog/products/{product_id}`
- `GET /catalog/search?q=...`

Для локального запуска задайте `COMPOSE_PROFILES=storefront` и укажите каталог с сервисным секретом в `CATALOG_GRPC_READ_DIR`. Укажите путь к файлу секрета внутри обоих контейнеров в `CATALOG_GRPC_READ_TOKEN_FILE`, например `/run/catalog-grpc-read/token`. Docker Compose использует один и тот же каталог для Catalog и Storefront. Storefront слушает на `127.0.0.1:8088` по умолчанию. Порт можно изменить переменной `STOREFRONT_PORT`.

В production Storefront подключается к Catalog по TLS. Используйте внутренний сертификат Catalog и задайте `STOREFRONT_CATALOG_CA_FILE`, если сертификат выдан частным центром сертификации.
