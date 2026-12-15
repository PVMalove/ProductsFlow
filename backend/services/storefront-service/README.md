# Storefront Service

FastAPI BFF для публичной витрины Web и iOS. Оба канала получают карточки товаров, список и поиск через внутренний CatalogReadService.

Маршруты относительно `/api/web/v1` и `/api/ios/v1`:

- `GET /catalog/products`
- `GET /catalog/products/{product_id}`
- `GET /catalog/search?q=...`

Для локального запуска задайте `COMPOSE_PROFILES=storefront` и укажите каталог с сервисным секретом в `CATALOG_GRPC_READ_DIR`. Укажите путь к файлу секрета внутри обоих контейнеров в `CATALOG_GRPC_READ_TOKEN_FILE`, например `/run/catalog-grpc-read/token`. Docker Compose использует один и тот же каталог для Catalog и Storefront. Storefront слушает на `127.0.0.1:8088` по умолчанию. Порт можно изменить переменной `STOREFRONT_PORT`.

В production Storefront подключается к Catalog по TLS. Используйте внутренний сертификат Catalog и задайте `STOREFRONT_CATALOG_CA_FILE`, если сертификат выдан частным центром сертификации.

## Профиль iOS

`GET /api/ios/v1/me` принимает access token клиента `productsflow-ios` с аудиторией `productsflow-bff`. Storefront запрашивает через Standard Token Exchange V2 токен для `identity-profile` и получает профиль по gRPC.

Чтобы включить маршрут, запустите профиль Compose `identity-profile` и задайте `STOREFRONT_KEYCLOAK_ISSUER`, `STOREFRONT_KEYCLOAK_JWKS_URL` и `STOREFRONT_KEYCLOAK_SECRET_FILE`. Секрет конфиденциального клиента `productsflow-bff` монтируется из `STOREFRONT_KEYCLOAK_SECRET_DIR` в `/run/storefront-keycloak`. При частном центре сертификации для Identity задайте `STOREFRONT_PROFILE_CA_FILE` внутри `/run/identity-profile-ca`.

В realm задайте клиенту `productsflow-bff` отдельный короткий срок жизни access token. Storefront проверяет, что срок делегированного токена укладывается в срок исходного. Для запроса с истекающим исходным токеном iOS обновляет токен перед повтором.

### Корзина и заказы iOS

Параметр `STOREFRONT_ORDER_GRPC_TARGET=order-customer:8081` подключает Order Customer. Запускайте его вместе с профилями `storefront`, `identity-profile` и `order-customer`. Storefront проверяет актуальную активность пользователя через отдельный токен профиля, а команды и запросы Order вызывает с аудиторией `order-api`. При частном центре сертификации задайте `STOREFRONT_ORDER_CA_FILE`.

iOS выполняет `GET /cart`, операции со строками корзины, `GET /orders/checkout-quote` и `POST /orders/checkout` под префиксом `/api/ios/v1`. Если ответ на оформление потерян, `GET /orders/checkout-result` восстанавливает заказ по заголовку `Idempotency-Key`. Все ответы профиля и заказов передаются с `Cache-Control: no-store`.

## Web-сессии

Настройте `STOREFRONT_WEB_PUBLIC_ORIGIN` как HTTPS-origin, совпадающий с callback клиента `productsflow-web` в Keycloak. Задайте `STOREFRONT_WEB_REDIS_URL`, `STOREFRONT_WEB_SECRET_FILE` и `STOREFRONT_WEB_CIPHER_FILE`. Файл ключа содержит 32 байта в base64. Для ротации добавьте прежние ключи в `STOREFRONT_WEB_PREVIOUS_CIPHER_FILES` через запятую. Все файлы Web монтируются из `STOREFRONT_WEB_SECRET_DIR` в `/run/storefront-web`.

Вход начинается с `GET /api/web/v1/auth/login`. После callback `GET /api/web/v1/auth/session` возвращает CSRF-токен. Передавайте его в `X-CSRF-Token` для изменений корзины, оформления заказа, отмены и выхода. Запросы изменений также проверяют `Origin`. Web использует те же маршруты профиля и заказов под `/api/web/v1`, а состояние входа и токены хранятся в Redis.

## Слои сервиса

- [Ядро](src/core/README.md)
- [Прикладной слой](src/core/application/README.md)
- [Контракты](src/contracts/README.md)
- [Хосты](src/hosts/README.md)
- [Инфраструктура](src/infrastructure/README.md)

## Дедлайны gRPC

Быстрые чтения имеют дедлайн 220 мс, поиск и профиль 300 мс,
котировка и мутации корзины 450 мс, checkout 750 мс. Значения можно
переопределить переменными `STOREFRONT_*_TIMEOUT_SECONDS` из Compose.
Keycloak использует отдельную настройку
`STOREFRONT_KEYCLOAK_TIMEOUT_SECONDS`.

## Kubernetes

[Helm и Argo CD](helm/README.md) описывают развёртывание Python BFF, настройки
dev и prod, секреты и экспорт метрик.
