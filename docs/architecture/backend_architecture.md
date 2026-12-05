# Архитектура backend-приложения

## Статус и область действия

Этот документ — описательный компаньон к [ADR-базе](../adr/README.md), а не источник решений: он объясняет и иллюстрирует диаграммами то, что уже зафиксировано в ADR, но не заменяет и не дополняет их. При расхождении между этим документом и конкретным ADR побеждает ADR — актуализируйте здесь.

Основные ссылки: топология и границы контекстов — [ADR 0001](../adr/0001-platform-topology-and-bounded-contexts.md); внутренняя структура сервиса, CQRS, Unit of Work — [ADR 0006](../adr/0006-service-internal-architecture-baseline.md); доменные модели сервисов — [ADR 0007](../adr/0007-identity-service-domain-model.md)–[0009](../adr/0009-support-service-domain-model.md); событийная интеграция — [ADR 0010](../adr/0010-identity-service-event-integration.md)–[0012](../adr/0012-support-service-event-integration.md); BFF-конверт и обработка ошибок — [ADR 0002](../adr/0002-bff-response-envelope.md)/[0003](../adr/0003-centralized-error-handling.md); безопасность — [ADR 0005](../adr/0005-security-auth-actor-contract.md).

Сервисы используют DDD, событийную интеграцию и Ports & Adapters. Межсервисные команды и события основной саги передаются через RabbitMQ. Storefront использует gRPC для Catalog, Identity и Order. Redis хранит Web-сессии и служит для доставки сигналов Support. Kafka используется для пилотной доставки событий завершения заказов.

---

## 1. Глоссарий

- **Polyrepo (в рамках Monorepo).** Независимые сервисы лежат в одном репозитории; каждый пакет объявляет свои зависимости в собственном `pyproject.toml`. Резолвятся они, однако, в один общий `backend/uv.lock`/`backend/.venv` (`[tool.uv.workspace]` в `backend/pyproject.toml`) — см. ниже, раздел 2.
- **DDD (Domain-Driven Design).** Проектирование, отталкивающееся от бизнес-процессов; бизнес-логика ядра не зависит от фреймворков и баз данных.
- **Clean / Hexagonal Architecture (Ports & Adapters).** Разделение на слои, где зависимости направлены исключительно внутрь (к Domain). Внешние системы (БД, брокер, HTTP-клиенты) общаются с ядром через заданные интерфейсы (порты).
- **Aggregate / Entity.** Сущность, инкапсулирующая бизнес-инварианты; использует обычный конструктор Python для инициализации состояния. Именованные фабрики выражают сценарий создания и выпускают его события ([ADR 0006](../adr/0006-service-internal-architecture-baseline.md)).
- **Outbox Pattern.** Решение проблемы "двойной записи" (dual write): доменные события сохраняются в таблицу `outbox_messages` в одной транзакции с бизнес-данными явным вызовом `drain_events_to_outbox()`, а фоновый воркер асинхронно доставляет их в брокер ([ADR 0010](../adr/0010-identity-service-event-integration.md)).
- **Идемпотентность.** Способность обработчика событий безопасно принимать одно и то же сообщение несколько раз без дублирования эффектов — необходимо из-за гарантии доставки At-Least-Once в RabbitMQ.
- **API Gateway.** Единый Nginx-шлюз (`backend/infra/gateway/nginx.conf`, Compose-сервис `gateway`) — единственная публично открытая точка входа и в dev (`8080:80`), и в prod (`80:80`); `identity-api`/`catalog-api`/`support-api` порты на хост не пробрасывают ни в одном из профилей. Отдельно от него — изолированная E2E-тестовая инфраструктура (свой Nginx-Gateway), поднимаемая и уничтожаемая pytest-фикстурой на время прогона ([ADR 0001](../adr/0001-platform-topology-and-bounded-contexts.md), [ADR 0004](../adr/0004-api-gateway-and-routing.md)).

---

## 2. Топология workspace-репозитория

```text
backend/
├── Makefile                     # Task runner: pkg=<lib|service> для сборки/тестов, service=<compose-service> для образов/стека
├── pyproject.toml               # Общий [tool.ruff]/[tool.mypy]-конфиг + [tool.uv.workspace] (members = libs/*, services/*) → один backend/uv.lock
├── docker-compose.yml           # База: *-db, *-bootstrap, *-api, *-worker, minio, rabbitmq
├── docker-compose.dev.yml       # Override: gateway публикует 8080:80 (единственный порт), APP_ENV=dev
├── docker-compose.prod.yml      # Override: gateway публикует 80:80 (единственный порт), APP_ENV=prod, restart: unless-stopped
├── docker-compose.e2e.yml       # Override: Nginx Gateway, только для E2E-фикстуры (не для dev/prod)
├── docker-compose.monitoring.yml # Opt-in overlay: Prometheus/Loki/Promtail/Tempo/Grafana (ADR 0015)
├── infra/
│   ├── gateway/                  # nginx.conf прод/dev Gateway'я + смоук-тест
│   └── monitoring/               # Конфиги Prometheus/Loki/Tempo/Promtail/Grafana-провижининга
├── tests/e2e/                   # Межсервисные black-box сценарии + nginx.conf Gateway'я
│
├── libs/                        # Shared Kernel — path-зависимости, HEAD, без semver
│   ├── kernel-domain/            # Только stdlib: Result/Error, Entity, DomainEvent, VisibilityPolicy
│   ├── kernel-platform/          # FastAPI/httpx/SQLAlchemy/OTEL: HTTP-конверт, Actor, IdentityClient, Outbox/UnitOfWork, pagination
│   ├── observability/            # Structured logging, RequestContextMiddleware — выделен из kernel-platform
│   └── test-support/             # Dev-only: testcontainers-фикстуры, FakeUnitOfWork
│
└── services/                    # Независимые микросервисы, каждый — свой pyproject.toml, свой Dockerfile
    ├── identity-service/         # Аккаунты, JWT, Keycloak Profile и жизненный цикл сессий
    ├── catalog-service/          # Товары, изображения, поиск и проекции
    ├── inventory-service/        # Остатки, резервы и распределение
    ├── payment-service/          # Авторизация, списание, отмена и сверка платежа
    ├── order-service/            # Корзина, заказ и оркестрация checkout
    ├── storefront-service/       # Web/iOS BFF, Web-сессии и адаптеры gRPC
    └── support-service/          # Обращения, панель операторов и приём голосовых сообщений
```

`backend/infra/` содержит только статические конфиги для Compose-сервисов (`gateway/nginx.conf`, `monitoring/*`) — сами compose-файлы лежат в корне `backend/`. Nginx для E2E — отдельно, в `backend/tests/e2e/`.

Памятки общих пакетов.

- [Kernel Domain](../../backend/libs/kernel-domain/README.md) описывает доменные примитивы.
- [Kernel Platform](../../backend/libs/kernel-platform/README.md) описывает транспорт и транзакции.
- [Observability](../../backend/libs/observability/README.md) описывает инструментацию.
- [Test Support](../../backend/libs/test-support/README.md) описывает тестовые контейнеры и фикстуры.

**Окружение — общий workspace-lock, не изоляция по пакету.** Каждый пакет (`libs/*`, `services/*`) объявляет свои зависимости и `[dependency-groups] dev` в собственном `pyproject.toml`, но резолвятся они в один `backend/uv.lock`/`backend/.venv` — отдельных `uv.lock` внутри `libs/*`/`services/*` нет. Это реинтегрированный workspace (`[tool.uv.workspace] members = ["libs/*", "services/*"]` в `backend/pyproject.toml`), понадобившийся для `backend/tests/e2e/` — межсервисного набора тестов, не принадлежащего ни одному пакету и которому нужно одно связное окружение (`httpx`, `pytest`, `pytest-asyncio`). `make check`/`test`/`format pkg=<member>` делают `cd libs/<member>|services/<member> && uv sync --all-packages` — `cd` только выбирает, какой пакет линтуется/тестируется, а не какое окружение резолвится: оно всегда одно на весь `backend/`. Editable path-зависимость на kernel-пакеты — в dev; `--no-editable` — в production-образе каждого сервиса (у Dockerfile своя, изолированная сборка). Ломающее изменение в любом kernel-пакете красит CI-матрицу у всех потребителей сразу — это и есть защитный механизм вместо версионирования kernel semver'ом.

**Раскладка одного сервиса** ([ADR 0006](../adr/0006-service-internal-architecture-baseline.md)):

```text
backend/services/<service>/
  src/
    core/
      domain/         # Сущности, значения, события и порты
      application/    # Команды, запросы и прикладные порты
    infrastructure/   # PostgreSQL, брокеры и клиентские адаптеры
    hosts/            # FastAPI, gRPC и отдельные воркеры
    contracts/        # Модели данных на границе сервиса
  tests/
```

Storefront использует прикладное ядро без собственной доменной БД. Web-сессии хранятся в Redis. У каждого доменного сервиса собственная БД.

---

## 3. Макро-архитектура (межсервисное взаимодействие)

Клиентский трафик принимает Nginx. Web и iOS получают данные витрины через Storefront. Checkout проходит через Order, который запрашивает коммерческий снимок у Catalog и вызывает Inventory и Payment сообщениями с корреляцией. Внутренние gRPC-хосты запускаются отдельными процессами. Support читает локальную проекцию пользователей из событий Identity.

### Проверка при развёртывании

1. Примените миграции Identity, Order и Support. Дождитесь завершения bootstrap. Обновите базовые HTTP-сервисы и воркеры до включения клиентских маршрутов.
2. Запустите профили `grpc`, `identity-profile`, `order-customer` и `storefront` с TLS и заранее подготовленным realm Keycloak. Включите `identity-keycloak` одновременно с настройкой клиента для Admin API. Проверьте вход и выход Web, профиль iOS, отказ для отключённого аккаунта и повтор checkout по одному ключу.
3. Включите Kafka сначала для публикации Order, сохраняя RabbitMQ. Сверьте подтверждённые события и отставание потребителя, затем подключите Kafka-потребитель к sales-проекции Catalog. Catalog продолжает потреблять RabbitMQ и обрабатывает повтор по идентификатору заказа. Чтобы отключить пилот, снимите конфигурацию Kafka у обоих воркеров и проверьте очередь RabbitMQ.
4. Включайте реплики Support и Inventory отдельно через `SUPPORT_READ_DATABASE_URL` и `INVENTORY_READ_DATABASE_URL`. Проверьте чтение после обновления и отставание. При откате очистите соответствующий URL и перезапустите HTTP-процесс.
5. Для приёма обращений запустите `support-telegram` и `support-voice` с секретами, приватным хранилищем и локальной моделью Whisper. Проверьте повторную доставку webhook, создание одного тикета и очистку исходного аудио.
6. На тестовом стеке из `backend/` выполните `uv run --package catalog-service pytest tests/e2e -q` и `uv run --package catalog-service python loadtests/storefront_public.py --base-url http://127.0.0.1:8088`. Порог p95/p99 для каталога 100/200 мс, для поиска 150/300 мс при 30 запросах в секунду. Для отката клиентского трафика снимите новые маршруты на входе и дождитесь завершения активных checkout. Не удаляйте таблицы состояний, ключи повтора и записи outbox.

Платёжный адаптер тестового стенда имитирует внешний PSP. `payment-api` отклоняет запуск с этим адаптером в `APP_ENV=prod`.

---

## 4. Микро-архитектура (устройство отдельного сервиса)

![Микро-архитектура одного сервиса: FastAPI Routers/RabbitMQ Consumer → Command/Query Handlers → Entities/Repository Ports → SQL Repository, направление зависимостей строго внутрь](diagrams/micro-architecture.png)

[Открыть интерактивную схему](diagrams/micro-architecture.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

Направление зависимостей — `api → application → domain`; `infrastructure` реализует порты `domain`/`application`. Это проверяется автоматически `python backend/scripts/check_architecture.py --strict` (тот же gate — `make -C backend architecture-check`, и в CI), а не только код-ревью.

### Доменная модель: базовые абстракции и события

![Базовые абстракции kernel-domain (Entity, DomainEvent, Result/Error, VisibilityPolicy): User и Product наследуют буфер событий Entity и генерируют DomainEvent, drain_events_to_outbox() переносит их в OutboxMessage](diagrams/domain-model.png)

[Открыть интерактивную схему](diagrams/domain-model.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

`kernel-platform` не содержит SQLAlchemy-миксина, автоматически перехватывающего мутации ORM-модели: `drain_events_to_outbox(session, entity)` — explicit-вызов в точке мутации repository-метода (`save()`/`delete()`), не автоматический сбор из `session.new`/`session.dirty` ([ADR 0006](../adr/0006-service-internal-architecture-baseline.md), [ADR 0010](../adr/0010-identity-service-event-integration.md)).

---

## 5. Потоки данных

### 5.1. Проверка JWT — расходится по сервисам

`identity-service` подписывает токены RS256 и публикует `GET /.well-known/jwks.json`. Дальше механизм проверки **не одинаков** для двух других сервисов ([ADR 0005](../adr/0005-security-auth-actor-contract.md)):

![Проверка JWT: login у identity-service, catalog проверяет подпись через JWKS-кэш (промах — сеть к identity), support — статическим публичным ключом локально, без сети к identity](diagrams/jwt-verification.png)

[Открыть интерактивную схему](diagrams/jwt-verification.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

`catalog-service` дополнительно делает синхронный вызов `IdentityClient.fetch_current_user()` на холодном старте read-модели и на админской ветке; `support-service` не делает ни одного синхронного вызова к identity — deny-by-default вместо этого ([ADR 0011](../adr/0011-catalog-service-event-integration.md), [ADR 0012](../adr/0012-support-service-event-integration.md)).

### 5.2. Публикация событий (Transactional Outbox)

Гарантирует, что система не окажется в неконсистентном состоянии, если после записи в БД RabbitMQ временно недоступен ([ADR 0010](../adr/0010-identity-service-event-integration.md)).

![Transactional Outbox: Command Handler пишет бизнес-таблицу и outbox_messages в одной транзакции, Outbox Publisher вычитывает через LISTEN/NOTIFY и публикует в RabbitMQ, catalog-worker/support-worker потребляют идемпотентно](diagrams/outbox.png)

[Открыть интерактивную схему](diagrams/outbox.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

### 5.3. Наблюдаемость (LGTM overlay)

Opt-in Compose overlay (`backend/docker-compose.monitoring.yml`, [ADR 0015](../adr/0015-observability-and-asynchronous-trace-propagation.md)) — три независимых пути данных из одних и тех же процессов, сходящихся в Grafana:

![Схема LGTM-оверлея: три независимых потока (метрики/логи/трейсы) от identity/catalog/support сходятся в Grafana](diagrams/observability-lgtm-overlay.png)

[Открыть интерактивную схему](diagrams/observability-lgtm-overlay.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

- Метрики, логи и трейсы — три отдельных, не зависящих друг от друга канала: падение Tempo не мешает сбору логов, недоступность Loki не рвёт трейсинг (best-effort экспорт, ADR 0015).
- `trace_id` — единственная связка между Loki и Tempo, и появляется он только в JSON-логах трёх `*-api` (только их `main.py` вызывает `configure_logging`, см. `backend/libs/observability`); `*-worker`-процессы пишут неструктурированный лог и в Loki отдельным трейсом не кликабельны — их спаны (`publish_message`/`consume_message`) видны через сам трейс в Tempo, а не через связку из Loki.
- Наружу (`localhost:3300`) опубликована только Grafana; Prometheus/Loki/Tempo/MinIO/`monitoring-redis` — только во внутренней `backend-network`.

---

## 6. DevOps и CI/CD

### 6.1. Изолированные миграции БД (Alembic)

Каждому сервису — своя база и своя таблица `alembic_version`; никакой сервис не мигрирует другой.

![Изолированные миграции Alembic: разработчик запускает make db-upgrade, Alembic в изолированном окружении пакета читает/обновляет alembic_version своего сервиса](diagrams/migrations.png)

[Открыть интерактивную схему](diagrams/migrations.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

В production/dev-профилях миграции не выполняются внутри `lifespan` FastAPI — они идут через one-off `*-bootstrap`-сервисы Compose, до старта `*-api`/`*-worker` ([ADR 0001](../adr/0001-platform-topology-and-bounded-contexts.md), раздел «Безопасный старт»).

### 6.2. CI/CD: матричное тестирование

![CI/CD: push/PR → checkout → setup uv, затем параллельная матрица (backend-lint/backend-test/architecture-check по каждому пакету), все три обязательны перед backend-build](diagrams/ci-matrix.png)

[Открыть интерактивную схему](diagrams/ci-matrix.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

---

## 7. Прикладные паттерны

### 7.1. CQRS и тонкие роутеры

Разделение команд и запросов **обязательно** для активного кода `backend` и закреплено в [ADR 0006](../adr/0006-service-internal-architecture-baseline.md); соблюдение проверяется `check_architecture.py`, который блокирует смешанные command/query-модули и нарушения направления зависимостей.

`kernel-domain` **не** определяет общий `ICommand`/`IQuery`/handler-интерфейс, dispatcher или реестр — такая инфраструктура сознательно отклонена как избыточная для трёх сервисов с небольшим числом сценариев каждый. Command/query — локальное соглашение о форме DTO внутри `application/commands/`|`application/queries/` каждого сервиса.

Роутеры в `api/` — три строки: собрать command/query из зависимости, вызвать handler, вернуть `match_result`/`match_created`. Repository-порты (`UserRepository`, `ProductRepository`, `TicketRepository`) — `Protocol` в `domain/repositories.py` каждого сервиса.

![CQRS: тонкий FastAPI Router разводит запись в Command Handler (мутирует Entity через UnitOfWork/Repository Port) и чтение в Query Handler (читает read model напрямую через SQLAlchemy Repository)](diagrams/cqrs.png)

[Открыть интерактивную схему](diagrams/cqrs.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

### 7.2. Идентификаторы агрегатов — GUID

Все PK агрегатов — `uuid.UUID` (Postgres `UUID`), без исключений ([ADR 0006](../adr/0006-service-internal-architecture-baseline.md)):

| Сущность | Тип ключа | Обоснование |
|---|---|---|
| `User.id` | `UUID` | Единый формат для событий и внешних ссылок между сервисами |
| `Product.id` | `UUID` | Скрытие бизнес-метрик (объём продаж), защита от IDOR |
| `OutboxMessage.aggregate_id` | `UUID` | Один тип поля для любого агрегата-источника события |

### 7.3. Картинка товара: presigned URL, не публичный бакет

`catalog-service` хранит не более одной картинки на товар в MinIO ([ADR 0008](../adr/0008-catalog-service-domain-model.md)). Бакет — **приватный**; клиент получает временную подписанную ссылку, не прямой публичный URL объекта.

![Картинка товара: PutObject в приватный MinIO по стабильному ключу, затем один Unit of Work (upsert + audit + outbox) и presigned URL в ответе клиенту](diagrams/product-image.png)

[Открыть интерактивную схему](diagrams/product-image.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

### 7.4. Тикеты (support-service)

Жизненный цикл `Ticket`: `OPEN` → `IN_PROGRESS` → `RESOLVED` → `CLOSED` ([ADR 0009](../adr/0009-support-service-domain-model.md)). `CLOSED` — терминальный статус: обычная переписка и переходы статуса недоступны; в него автоматически переходит любой активный тикет при удалении его автора (см. 8.2). Мутации тикета/сообщения переводятся в `outbox_messages` явным вызовом в `SqlTicketRepository`, собственным, не через общий `drain_events_to_outbox` ([ADR 0009](../adr/0009-support-service-domain-model.md)).

---

## 8. Shared Kernel и хореография

### 8.1. Разделяемые библиотеки (`libs/`)

Пакеты в `libs/` подключаются в сервисы как path-зависимости `uv` (editable в dev, `--no-editable` в production-образе). Admission-правило: элемент попадает в kernel, только когда минимум два сервиса **подтверждённо** нуждаются в нём (принятым решением или фактом использования в коде) — не «понадобится потом».

1. **`kernel-domain`** — без сторонних зависимостей (только stdlib). Здесь — чистые Python-абстракции:
   - `Result`/`Error`/`ErrorType` — замена исключениям для бизнес-правил.
   - `Entity` (буфер доменных событий, `pull_events()`) и `DomainEvent` (контракт `aggregate_id()`/`to_payload()`).
   - `VisibilityPolicy` — форма политики видимости (протокол), не готовая реализация.
2. **`kernel-platform`** — зависит от FastAPI/httpx/SQLAlchemy/OTEL. Инкапсулирует инфраструктурную сложность:
   - `http` — BFF-конверт, `match_result`/`match_created`, глобальные exception handlers ([ADR 0002](../adr/0002-bff-response-envelope.md), [ADR 0003](../adr/0003-centralized-error-handling.md)).
   - `security` — `Actor`/`ActorRole`, `IdentityClient` (JWKS-кэш + `fetch_current_user`) ([ADR 0005](../adr/0005-security-auth-actor-contract.md)).
   - `outbox` — `OutboxMessage`, `drain_events_to_outbox()`, generic `UnitOfWork` Protocol ([ADR 0006](../adr/0006-service-internal-architecture-baseline.md), [ADR 0010](../adr/0010-identity-service-event-integration.md)).
   - `pagination` — общий keyset-контракт (`Cursor`, `PageInfo`, `encode_cursor`/`decode_cursor`).
3. **`observability`** — выделен из `kernel-platform`: `RequestContextMiddleware`, JSON/цветной форматтер логов, `actor_id_var`/`request_id_var`.

![Shared Kernel: domain/ импортирует kernel-domain (pure Python), infrastructure/+api/ импортируют kernel-platform и observability; kernel-platform зависит от контракта DomainEvent из kernel-domain](diagrams/shared-kernel.png)

[Открыть интерактивную схему](diagrams/shared-kernel.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

### 8.2. Межсервисная хореография

Сервисы общаются между собой асинхронно через доменные события — паттерн Choreography, без центрального оркестратора. Самый показательный сквозной поток — удаление пользователя ([ADR 0007](../adr/0007-identity-service-domain-model.md), [ADR 0010](../adr/0010-identity-service-event-integration.md)–[0012](../adr/0012-support-service-event-integration.md)):

![Межсервисная хореография на удаление пользователя: identity анонимизирует и публикует user.deleted.v1, RabbitMQ доставляет fan-out'ом в catalog-worker (скрыть товары) и support-worker (анонимизировать тикеты)](diagrams/choreography.png)

[Открыть интерактивную схему](diagrams/choreography.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

Если `catalog-worker`/`support-worker` в момент удаления недоступен, событие остаётся в очереди RabbitMQ (quorum, с retry-лестницей и DLQ, [ADR 0010](../adr/0010-identity-service-event-integration.md)) — как только воркер поднимется, он прочитает событие и применит эффект. Eventual consistency без риска каскадного отказа, ценой окна рассинхронизации в секунды.

---

## 9. Unit of Work

Транзакционная граница command handler'а — `UnitOfWork` Protocol в `kernel-platform`, расширяемый каждым сервисом собственным набором репозиториев ([ADR 0006](../adr/0006-service-internal-architecture-baseline.md)).

### 9.1. Классовая структура

![Классовая структура Unit of Work: CatalogUnitOfWork расширяет протокол UnitOfWork, SqlAlchemyUnitOfWork/SqlCatalogUnitOfWork — их конкретные SQLAlchemy-реализации](diagrams/uow-classes.png)

[Открыть интерактивную схему](diagrams/uow-classes.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

### 9.2. Жизненный цикл в Command Handler

![Жизненный цикл Unit of Work (успешный путь): Command Handler открывает UoW, Repository мутирует и дренирует Outbox, затем один commit() фиксирует обе записи](diagrams/uow-lifecycle.png)

[Открыть интерактивную схему](diagrams/uow-lifecycle.html) (pan/zoom, переключение темы, трассировка связей — открывать локально в браузере, GitHub не рендерит HTML из репозитория).

Rollback — поведение по умолчанию: если `commit()` не вызван явно на успешном пути, транзакция откатывается при выходе из `async with`. Repository-методы не вызывают `session.commit()` самостоятельно.
