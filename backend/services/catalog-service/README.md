# Catalog Service

Независимо разворачиваемый микросервис, отвечающий за **управление товарами и каталогом**.

Сервис построен по принципам гексагональной архитектуры со строгим разделением слоев. Реализован паттерн **CQRS**, а логика роутеров сведена к "Тонким эндпоинтам", которые занимаются исключительно трансляцией HTTP-протокола. Разделяемые примитивы импортируются из `backend/libs/`.

## Ключевые обязанности
- **Лента товаров**: Курсорная (keyset) пагинация списков, публичная видимость (три независимых правила: `is_active` товара, `is_active` владельца, наличие валидного токена), жизненный цикл товара (создание, `PATCH`-обновление, активация/деактивация, удаление).
- **Управление медиа**: Картинка товара — MinIO, приватный bucket, стабильный ключ `products/{id}/image`; клиенту отдаётся временная presigned-ссылка, не публичный URL объекта.
- **Проверка JWT и синхронный fallback**: Подпись токена проверяется через JWKS-кэш (`IdentityClient`, `kernel-platform`). На холодном старте локальной read-модели и на админской ветке catalog делает единственный синхронный HTTP-вызов к `identity-service` (`GET /api/v1/users/me`); при недоступности identity админские действия отвечают `503`, обычные пользователи не затронуты.
- **Асинхронная хореография**: Локальный воркер (`catalog-worker`) слушает RabbitMQ на события `user.*.v1` от `identity-service` и версионированным upsert обновляет `owner_read_model`. Отдельный поисковый воркер применяет изменения жизненного цикла товара и видимости владельца к OpenSearch.

## Архитектурные особенности
- **Идентификаторы** используют `UUIDv4`. Доступ проверяется по правилам владения и видимости.
- **BFF Контракты**: Ответы API строго следуют унифицированной структуре оболочки `data`/`meta`/`error`.
- **Запуск** начинается с `catalog-migrator`. После миграций воркеры могут начать работу. `catalog-bootstrap` создаёт bucket в MinIO и при включённом сиде ожидает локальную проекцию администратора Identity. API ждёт завершения bootstrap.

## Команды разработчика

Все задачи выполняются через глобальный `Makefile` (Polyrepo), чтобы гарантировать использование правильного виртуального окружения (`uv.lock`):

```bash
# Запуск линтеров, форматтеров и статической типизации
make check pkg=catalog-service

# Запуск децентрализованных локальных юнит- и интеграционных тестов
make test pkg=catalog-service

# Автогенерация новой миграции БД
make db-revision pkg=catalog-service msg="add products table"
```

## Запуск

### Запуск через Docker (Production/Full Stack)
Весь стек (БД, брокеры, S3, все сервисы) поднимается единой командой из корня backend/:
```bash
make up_prod
```

### Локальный запуск (Разработка)
Для локальной отладки без Docker необходима инфраструктура и запущенный identity-service, откуда Catalog скачивает JWKS публичные ключи при старте.

1. Из корня backend/ запустите PostgreSQL, RabbitMQ и MinIO:
   ```bash
   make up_dev
   ```
2. Скопируйте .env.example в .env внутри директории catalog-service.
3. **Важно:** измените адрес Identity в .env, чтобы локальный процесс мог скачать ключи (так как имя identity-api в локальной сети недоступно):
   ```env
   CATALOG_IDENTITY_BASE_URL=http://localhost:8001
   ```
4. Убедитесь, что identity-service уже запущен на порту 8001.
5. Находясь в директории catalog-service, примените миграции базы данных:
   ```bash
   PYTHONPATH=src uv run python -m hosts.migrator --migrate-only
   ```
6. Запустите сервис локально на порту 8002:
   ```bash
   PYTHONPATH=src uv run uvicorn hosts.http_api.main:app --port 8002 --reload
   ```
Swagger сервиса будет доступен по адресу: [http://localhost:8002/docs](http://localhost:8002/docs)

## Слои сервиса

- [Ядро](src/core/README.md)
- [Прикладной слой](src/core/application/README.md)
- [Доменный слой](src/core/domain/README.md)
- [Контракты](src/contracts/README.md)
- [Хосты](src/hosts/README.md)
- [Инфраструктура](src/infrastructure/README.md)

## Барьер записи для деактивации владельца

Воркер владельцев принимает запрос из очереди `catalog.owner-barrier-requests`, фиксирует запрещённую запись в проекции и добавляет подписанное подтверждение в outbox в той же транзакции. Версия события защищает от запоздалой доставки после активации. Отдельный outbox-воркер доставляет ответ в Identity.

Чтобы запустить обработчик, задайте `CATALOG_OWNER_BARRIER_KEY_FILE` с путём под `/run/owner-barrier`. `CATALOG_OWNER_BARRIER_KEY_DIR` указывает каталог, содержащий тот же 32-байтный ключ в Base64, который использует воркер Identity.

## Изоляция tenant

`CATALOG_TENANT_REQUIRED=true` включает проверку `X-Catalog-Tenant` в HTTP
и gRPC. Перед включением заполните доверенный реестр
`catalog_tenant_memberships`, сопоставьте существующие строки с tenant,
пересоберите OpenSearch и настройте клиентов передавать заголовок.
В переходном режиме клиенты видят товары без назначенного tenant.

[README PostgreSQL](src/infrastructure/db/README.md) · [README HTTP API](src/hosts/http_api/README.md)

### Выделенная PostgreSQL-проекция карточек

`CATALOG_READ_MODEL_DATABASE_URL` подключает gRPC карточек к выделенной
проекции. Этим же пулом проверяется видимость результатов поиска.
Checkout Quote продолжает читать основную базу Catalog.

Для новой базы примените миграцию из `backend/`. Затем запустите
проектор с настроенными PostgreSQL и RabbitMQ.

```bash
docker compose --profile catalog-read-model run --rm --build catalog-card-migrator
docker compose --profile catalog-read-model up -d --build catalog-card-projector
```

Порядок заполнения и гарантии описаны в [README PostgreSQL Read Model](src/infrastructure/read_model/README.md).

`CATALOG_READ_MODEL_SHARDING` позволяет разнести данные tenant по нескольким
базам. Квота переключения на основной сервер защищает шарды при сбое
реплики. Настройки приведены в [README PostgreSQL Read Model](src/infrastructure/read_model/README.md#шарды-и-реплики).

Для отдельной PostgreSQL-проекции доступен Redis-кэш публичных карточек
и первой страницы. Настройки описаны в [README PostgreSQL Read Model](src/infrastructure/read_model/README.md#кэш-карточек).

### Outbox SQL Server

Создайте выделенную базу SQL Server и задайте
`CATALOG_SQLSERVER_DATABASE_URL` в формате SQLAlchemy `mssql+aioodbc`.
Перед первым запуском примените миграции из `backend/`.

```bash
docker compose --profile catalog-sqlserver-migrate run --rm --build catalog-sqlserver-migrator
```

Для отдельного пользователя с правами DDL задайте
`CATALOG_SQLSERVER_MIGRATION_DATABASE_URL`. Мигратор использует историю
`dbo.__EFMigrationsHistory` и применяет только отсутствующие миграции
Catalog.
Образ включает Microsoft ODBC Driver 18. В сети с частным центром
сертификации используйте доверенный сертификат сервера.

```bash
docker compose --profile catalog-sqlserver up -d --build catalog-sqlserver-outbox-worker
```

Выделенный процесс доставляет сохранённые события из `dbo.outbox_messages`
в RabbitMQ через короткие аренды и Publisher Confirms. При переключении
источника завершите публикацию старого outbox и сохраните уникальность
идентификаторов сообщений для существующих inbox потребителей.

Для подключения gRPC-котировок к этой базе добавьте
`services/catalog-service/docker-compose.sqlserver.yml` к Compose из
`backend/`.

```bash
docker compose -f docker-compose.yml -f services/catalog-service/docker-compose.sqlserver.yml \
  --profile grpc up -d --build catalog-grpc
```

Если gRPC также обслуживает карточки, укажите отдельную PostgreSQL-проекцию
в `CATALOG_READ_MODEL_DATABASE_URL` или настройте реестр шардов.

### HTTP и воркеры с базой записи SQL Server

Добавьте второй overlay, чтобы HTTP, проекция владельцев, поиск и ночная
сверка использовали ту же мигрированную базу SQL Server. События оттуда
публикует `catalog-sqlserver-outbox-worker`.

```bash
docker compose -f docker-compose.yml \
  -f services/catalog-service/docker-compose.sqlserver.yml \
  -f services/catalog-service/docker-compose.sqlserver-write.yml \
  --profile grpc --profile catalog-sqlserver up -d --build \
  catalog-api catalog-grpc catalog-worker catalog-sqlserver-outbox-worker \
  catalog-search-worker catalog-search-reconciler
```

Перед запуском подготовьте членство в tenant и состояние владельцев
в базе SQL Server. При переключении остановите прежние процессы записи
и потребления тех же очередей, перенесите состояние и синхронизируйте
поисковый индекс. Проекция карточек и агрегаты продаж используют
отдельные PostgreSQL-хранилища. Образ мигратора SQL Server входит в Compose.

## Kubernetes

[Helm и Argo CD](helm/README.md) описывают миграции и отдельные Deployment для хостов api, grpc, owner, outbox, search, cards.
