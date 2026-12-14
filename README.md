# ProductsFlow

[![CI](https://github.com/PVMalove/ProductsFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/PVMalove/ProductsFlow/actions/workflows/ci.yml)
![Python 3.14](https://img.shields.io/badge/python-3.14-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

ProductsFlow — микросервисная платформа на Python для каталога, корзины, заказов, складских резервов, платежей и поддержки. Репозиторий объединяет семь сервисов, общие библиотеки backend и веб-клиент Next.js.

## Сервисы

| Сервис | Ответственность |
| --- | --- |
| [Identity](backend/services/identity-service/README.md) | Аккаунты, роли, JWT/JWKS, события жизненного цикла и интеграция с Keycloak. |
| [Catalog](backend/services/catalog-service/README.md) | Товары, видимость владельца, витрина, поиск OpenSearch, картинки в MinIO и цены для checkout. |
| [Order](backend/services/order-service/README.md) | Корзина, идемпотентный checkout, состояние заказа, оркестрация саги и анонимизация. |
| [Inventory](backend/services/inventory-service/README.md) | Остатки, аудит корректировок, резервы, выделение и освобождение товара. |
| [Payment](backend/services/payment-service/README.md) | Авторизация, списание, аннулирование и сверка платежей. В dev и тестах используется симулятор. Для production требуется реальный платёжный адаптер. |
| [Storefront](backend/services/storefront-service/README.md) | BFF для Web и iOS. Публичная витрина, а при настройке Keycloak — профиль и сценарии покупателя. |
| [Support](backend/services/support-service/README.md) | Тикеты, сообщения и уведомления. Опциональные профили принимают текст и голос из Telegram и обрабатывают аудио через Whisper. |

Общие пакеты backend и их соответствие C# описаны в [карте библиотек](backend/libs/README.md).

## Как взаимодействуют сервисы

```mermaid
flowchart LR
    Gateway["Nginx Gateway"] --> Identity
    Gateway --> Catalog
    Gateway --> Order
    Gateway --> Inventory
    Gateway --> Payment
    Gateway --> Support
    Clients["Web / iOS"] --> Storefront
    Storefront -->|"gRPC"| Catalog
    Storefront -.->|"gRPC с делегированным токеном"| Identity
    Storefront -.->|"gRPC с делегированным токеном"| Order
    Order -->|"Checkout quote"| Catalog
    Order <-->|"Команды и результаты саги"| RabbitMQ
    RabbitMQ <--> Inventory
    RabbitMQ <--> Payment
    Identity -->|"События аккаунтов"| RabbitMQ
    RabbitMQ --> Catalog
    RabbitMQ --> Support
```

- **Checkout.** Order получает цены из Catalog, сохраняет снимок заказа и отправляет команды резерва и оплаты через RabbitMQ. При отмене до списания сага освобождает резерв и аннулирует полученную авторизацию. Неизвестный результат списания переводит сагу в сверку. Деактивация или удаление товара блокирует новый checkout. Уже сохранённый заказ продолжает сагу по своему снимку.
- **Жизненный цикл аккаунта.** Catalog поддерживает отдельные проекции владельца для доступа и поиска. При удалении покупателя Support анонимизирует обращения, а Order очищает связь с покупателем и компенсирует заказ, если списание ещё не было запрошено.
- **Поиск и статистика.** Catalog поддерживает поисковую проекцию в OpenSearch и использует Redis для кэша. При настроенном Kafka завершённые заказы обновляют проекцию продаж Catalog.

## Архитектура и структура репозитория

У каждого сервиса свой Python-пакет. Сервисы с постоянным состоянием владеют собственными базами. Базовое
развёртывание использует PostgreSQL. Catalog также поддерживает
[базу записи SQL Server](backend/services/catalog-service/README.md#http-и-воркеры-с-базой-записи-sql-server)
с отдельной PostgreSQL-проекцией карточек. HTTP, gRPC, миграции и фоновые обработчики имеют отдельные точки запуска. Сервисы связываются через контракты и сообщения.

- `src/core/domain` — сущности, агрегаты, значения и инварианты. Обычный Python-конструктор проверяет состояние, именованная фабрика выполняет сценарий создания и ставит в очередь его события, а `reconstitute()` восстанавливает снимок без событий создания.
- `src/core/application` — команды, запросы, обработчики и прикладные порты. Unit of Work фиксирует изменения и записи Transactional Outbox в одной транзакции.
- `src/contracts` — DTO и контракты обмена. `src/infrastructure` — SQLAlchemy, Alembic и внешние адаптеры. `src/hosts` — сборка зависимостей и точки входа.
- `backend/libs` — [kernel-domain](backend/libs/kernel-domain/README.md), [kernel-platform](backend/libs/kernel-platform/README.md), [observability](backend/libs/observability/README.md) и [test-support](backend/libs/test-support/README.md). Python 3.14 и uv используют общий [lockfile](backend/uv.lock). Код веб-клиента находится в [frontend](frontend/README.md).

В README каждого сервиса есть ссылки на документацию его слоёв. Общие решения собраны в [ADR](docs/adr/README.md), описание компонентов — в [архитектуре backend](docs/architecture/backend_architecture.md), термины — в [карте предметной области](CONTEXT.md).

## Быстрый старт

Нужны Python 3.14, uv, Make и Docker Compose v2. В новой копии проекта выполните:

```bash
cd backend
cp .env.example .env
make keys
```

В `backend/.env` задайте `IDENTITY_JWT_PRIVATE_KEY_PATH=/srv/secrets/identity_jwt_private_key.pem`. Для демоданных укажите локальный пароль администратора в `ADMIN_PASSWORD`. Шаблон остальных настроек находится в [backend/.env.example](backend/.env.example).

```bash
make build
make setup
make up_dev
```

`make setup` поднимает инфраструктуру и применяет миграции. Для демоконтура выполните `make demo` вместо `make setup`. Чтобы собрать один образ, укажите имя Compose-сервиса, например `make build service=catalog-api`.

Dev Gateway слушает `localhost:8080`. Swagger UI доступен напрямую в dev-профиле:

| Identity | Catalog | Support | Inventory | Payment | Order |
| --- | --- | --- | --- | --- | --- |
| [9013](http://localhost:9013/docs) | [9014](http://localhost:9014/docs) | [9015](http://localhost:9015/docs) | [9016](http://localhost:9016/docs) | [9017](http://localhost:9017/docs) | [9018](http://localhost:9018/docs) |

Для Storefront включите Compose-профиль `storefront` и подготовьте сервисный секрет Catalog по [инструкции Storefront](backend/services/storefront-service/README.md). По умолчанию BFF слушает `127.0.0.1:8088`. Локальный веб-клиент запускается через `npm ci` и `npm run dev` из `frontend/` и использует dev Gateway для `/api` и `/media`.

## Проверки

```bash
make -C backend check pkg=order-service
make -C backend test pkg=order-service
make -C backend architecture-check
cd backend
uv run pytest tests/e2e -q
```

Подставьте имя сервиса или библиотеки в `pkg`. Статические проверки включают Ruff, mypy и vulture. Архитектурная проверка контролирует направление зависимостей и разделение команд и запросов.

Сквозной набор поднимает отдельное Compose-окружение через pytest и проверяет публичные API через тестовый Gateway. Он охватывает видимость и поиск, витрину, checkout, восстановление результата оплаты, барьер доступа владельца и распространение удаления аккаунта в Support и Order. [Тестовая стратегия](docs/adr/0013-testing-strategy.md) · [Сценарии E2E](backend/tests/e2e/)

## Наблюдаемость

API и фоновые процессы публикуют структурированные логи, метрики и трейсы. Для локальной диагностики выполните `make -C backend up_monitoring` и откройте [Grafana](http://localhost:3300). Compose-оверлей запускает Prometheus, Loki, Tempo и Grafana. Данные доступа задаются через `GRAFANA_ADMIN_USER` и `GRAFANA_ADMIN_PASSWORD`. [Наблюдаемость и передача контекста](docs/adr/0015-observability-and-asynchronous-trace-propagation.md)

## Лицензия

[MIT](LICENSE)
