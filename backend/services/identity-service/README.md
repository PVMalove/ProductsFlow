# Identity Service

Независимо разворачиваемый микросервис, отвечающий за **Аутентификацию, Авторизацию и Учетные записи пользователей**.

Сервис построен по принципам гексагональной архитектуры (Ports & Adapters) со строгим разделением на слои (Домен, Приложение, Инфраструктура). Реализован паттерн **CQRS**, а логика роутеров сведена к "Тонким эндпоинтам", которые занимаются исключительно трансляцией HTTP-протокола. Разделяемые примитивы импортируются локально из `backend/libs/`.

## Структура процесса

- `src/core/domain` содержит доменные сущности и порты.
- `src/core/application` содержит CQRS-сценарии и преобразования в публичные DTO из `src/contracts`.
- `src/infrastructure` содержит PostgreSQL, подпись токенов и ключи.
- `src/hosts` запускает HTTP API, миграции с начальной настройкой и публикацию outbox.

Compose использует Docker-цели `http_api`, `migrator` и `outbox_worker`.
Из каталога сервиса локальный HTTP-хост запускается командой
`PYTHONPATH=src uv run uvicorn hosts.http_api.main:app`.

## Ключевые обязанности
- **Управление пользователями**: Регистрация, обновление профиля, (де)активация, самостоятельное необратимое удаление (`DELETE /api/v1/users/me` — учётная запись заменяется анонимизированным надгробием, не удаляется физически).
- **Stateless JWT Авторизация**: Генерирует JWT-токены, подписанные приватным ключом RS256, и публикует публичную половину на `GET /.well-known/jwks.json`. `catalog-service` проверяет подпись через этот JWKS-эндпоинт (с кэшем); `support-service` — статически сконфигурированным публичным ключом, без обращения к identity вовсе.
- **Публикация доменных событий**: Identity публикует факты жизненного цикла пользователя. При мутации пользователя (регистрация, (де)активация, смена роли, удаление) command handler в одной транзакции (Unit of Work) сохраняет строку в `outbox_messages` явным вызовом `drain_events_to_outbox()` — не через ORM-миксин. Локальный воркер (`identity-worker`) асинхронно вычитывает эти строки (`LISTEN/NOTIFY` + polling) и публикует их в RabbitMQ (`productsflow.events`, routing key `user.*.v1`).

## Архитектурные особенности
- **Фреймворк**: FastAPI (Async)
- **База данных**: PostgreSQL (Изолированная логическая БД с собственными миграциями Alembic)
- **Ключи**: Криптографические ключи для генерации токенов хранятся в `backend/secrets/`.

## Команды разработчика

Все задачи выполняются через глобальный `Makefile` (Polyrepo), чтобы гарантировать использование правильного виртуального окружения (`uv.lock`):

```bash
# Запуск линтеров, форматтеров и статической типизации
make check pkg=identity-service

# Запуск децентрализованных локальных юнит- и интеграционных тестов
make test pkg=identity-service

# Автогенерация новой миграции БД
make db-revision pkg=identity-service msg="add users table"
```

## Запуск

### Запуск через Docker (Production/Full Stack)
Весь стек (БД, брокеры, S3, все сервисы) поднимается единой командой из корня backend/:
```bash
make up_prod
```
Swagger будет доступен на порту самого сервиса (см. `docker-compose.yml`); production-стек Gateway не поднимает — он существует только для E2E-тестов (ADR 0004).

### Локальный запуск (Разработка)
Для локальной отладки без Docker необходима запущенная инфраструктура.

1. Из корня backend/ запустите PostgreSQL, RabbitMQ и MinIO:
   ```bash
   make up_dev
   ```
2. Сгенерируйте RSA-ключи (если они ещё не созданы), чтобы Identity мог подписывать JWT:
   ```bash
   make keys
   ```
3. Скопируйте .env.example в .env внутри директории identity-service (порты в нём уже настроены под make up_dev).
4. Находясь в директории identity-service, примените миграции базы данных:
   ```bash
   uv run alembic upgrade head
   ```
5. Запустите сервис локально на порту 8001:
   ```bash
   PYTHONPATH=src uv run uvicorn hosts.http_api.main:app --port 8001 --reload
   ```
Swagger сервиса будет доступен по адресу: [http://localhost:8001/docs](http://localhost:8001/docs)

## Профиль для Storefront

Опциональный Compose-профиль `identity-profile` поднимает внутренний gRPC-сервис `IdentityProfileService`. Клиент передаёт делегированный токен Keycloak с аудиторией `identity-profile`. Настройте `IDENTITY_PROFILE_KEYCLOAK_ISSUER`, `IDENTITY_PROFILE_KEYCLOAK_JWKS_URL` и `IDENTITY_PROFILE_KEYCLOAK_CLIENTS` (разрешённые значения `azp` через запятую). В production нужны HTTPS для Keycloak и TLS-ключ и сертификат сервиса.

После применения миграций администратор может связать проверенный Keycloak subject с доменным профилем через `python -m hosts.bind_keycloak_profile --user-id UUID --subject UUID` из окружения Identity. Команда использует настроенный issuer и допускает безопасный повтор той же операции. Привязка проверяется при каждом RPC вместе с подписью токена. Роль и активность берутся из базы Identity.

## REST v2

`GET /api/v2/users/me` возвращает представление текущего пользователя в корне JSON. Ошибки маршрута используют `application/problem+json`. Для запроса профиля действует существующая аутентификация Identity. OpenAPI опубликован по `/api/v2/identity/openapi.json`.

Для нового realm доступен шаблон [productsflow-realm.json](keycloak/productsflow-realm.json) с клиентами iOS, BFF и Identity Profile. Keycloak генерирует секрет BFF при импорте. Передайте сгенерированный секрет Storefront через файл. Шаблон требует HTTPS, включает PKCE S256 для iOS и разрешает редактировать `pf_user_id` только администратору Keycloak. Для уже существующего realm примените соответствующие настройки клиентов и scope при миграции конфигурации.

Тот же шаблон содержит `order-api` и `catalog-checkout` для двух последовательных обменов. Клиент BFF запрашивает scope `order-access`, затем Order использует свой сгенерированный секрет для получения scope `checkout-quote`. Сроки токенов клиентов ограничены 60 и 20 секундами соответственно.

Для Web realm включает отдельный конфиденциальный клиент `productsflow-web` с Authorization Code и PKCE S256. Замените адрес `storefront.example.test` на точный HTTPS-адрес витрины в redirect URI, Web Origins и post-logout URI. Сгенерированный секрет клиента передаётся Storefront отдельно от секрета клиента обмена.

Профиль Compose `identity-keycloak` запускает отдельный worker Admin REST. Укажите идентификатор сервисного клиента в `IDENTITY_KEYCLOAK_ADMIN_CLIENT` и путь к его секрету в `IDENTITY_KEYCLOAK_ADMIN_SECRET_FILE`. Secret монтируется из `IDENTITY_KEYCLOAK_ADMIN_SECRET_DIR` в `/run/identity-keycloak`. Шаблон realm добавляет клиент `identity-revocation` и scope `kc-admin-api`. Назначьте его сервисной учётной записи роль `realm-management/manage-users`. Шаблон включает эту роль в область доступа клиента. На существующем realm подключите тот же scope с mapper `oidc-admin-api-audience-mapper`.

Изменение активности привязанной учётной записи создаёт задачу PostgreSQL в той же транзакции. Воркер сверяет субъект и защищённый `pf_user_id`, отключает профиль, отзывает online и offline-сессии, затем фиксирует результат. При реактивации ожидающий отзыв выполняется до включения профиля. Пока синхронизация ожидает повтора, Storefront получает неактивный статус.

## Слои сервиса

- [Ядро](src/core/README.md)
- [Прикладной слой](src/core/application/README.md)
- [Доменный слой](src/core/domain/README.md)
- [Контракты](src/contracts/README.md)
- [Хосты](src/hosts/README.md)
- [Инфраструктура](src/infrastructure/README.md)

## Подтверждаемая деактивация

`PATCH /api/v2/users/{user_id}/deactivate` возвращает статус 202 и ссылку на административную операцию. Identity локально отключает аккаунт и публикует запрос Catalog в той же транзакции. Операция завершается после фиксации барьера записи Catalog и отзыва сессий Keycloak, если аккаунт связан с Keycloak. Активация прерывает ожидающую операцию.

Для включения задайте `IDENTITY_OWNER_BARRIER_KEY_FILE` в конфигурации HTTP и outbox-воркера. Воркер загружает ключ из тома `IDENTITY_OWNER_BARRIER_KEY_DIR` под `/run/owner-barrier`. Тот же 32-байтный ключ в Base64 должен быть доступен воркеру Catalog. Запускайте обновлённые воркеры до включения v2.

## Сверка исторических деактиваций Keycloak

Сверка подбирает связанные неактивные и удалённые аккаунты настроенного realm. Она использует существующий воркер Keycloak и сохраняет запрос оператора в аудите.

1. Настройте `IDENTITY_PROFILE_KEYCLOAK_ISSUER` и `IDENTITY_KEYCLOAK_ADMIN_CLIENT` для Identity API и воркера. Запустите профиль Compose `identity-keycloak` с уже настроенным `IDENTITY_KEYCLOAK_ADMIN_SECRET_FILE`.
2. С токеном активного администратора вызовите `POST /api/v2/keycloak/reconciliations/historical-deactivations?limit=100`. Запрос принимает от 1 до 500 аккаунтов и возвращает `202`, число новых сверок и их идентификаторы. Повторяйте запрос для следующих пакетов до нулевого результата.
3. Отслеживайте каждый идентификатор через `GET /api/v2/keycloak/reconciliations/{operation_id}`. Возможные статусы — `pending`, `retrying`, `revoked` и `superseded`. Повтор после временной ошибки планирует воркер. Активация отменяет историческую сверку и передаёт требование отзыва обычной задаче жизненного цикла.

Сверка учитывает уже поставленные и выполненные отзывы. При равной готовности к запуску обычные задачи жизненного цикла имеют приоритет над историческими. Фоновый воркер перед изменением проверяет защищённый атрибут `pf_user_id` в Keycloak.

## Kubernetes

[Helm и Argo CD](helm/README.md) описывают API, Profile gRPC, воркеры и
порядок запуска миграций.
