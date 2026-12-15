# Identity · Helm и Argo CD

Chart запускает HTTP API, внутренний gRPC Profile и отдельные воркеры
RabbitMQ и Keycloak. Перед запуском хостов Alembic Job применяет миграции к
PostgreSQL. Этот Job использует отдельный секрет с DDL-доступом, а хосты
подключаются с DML-правами. Создание администратора запускается отдельно
через штатный `hosts.migrator --seed-only` с настройками администратора.

Из каталога `backend/` соберите образ командой
`docker build --target runtime -f services/identity-service/Dockerfile -t <image>:<tag> .`.
Задайте опубликованный образ через `image.repository` и `image.tag`. Параметры
Keycloak, gRPC и Ingress задаются в values целевого окружения.

| Секрет | Ключи и назначение |
| --- | --- |
| `identity-db` | `url` PostgreSQL для хостов, с драйвером `postgresql+asyncpg` |
| `identity-db-migrator` | `url` PostgreSQL с правами применения миграций |
| `identity-jwt` | `jwt.pem` для выпуска токенов и публикации JWKS |
| `identity-rabbitmq` | `url` AMQP для outbox |
| `identity-owner-barrier` | `key`, общий с Catalog HMAC-ключ в base64 |
| `identity-keycloak` | `client-secret` клиента Keycloak Worker |
| `identity-profile-tls` | `tls.crt` и `tls.key` для gRPC Profile |
| `identity-tls` | `tls.crt` и `tls.key` для Ingress |

HTTP API публикует маршруты входа, пользователей и JWKS через Ingress.
Profile обслуживается через отдельный Service в namespace приложения. Его
сертификат должен покрывать имя, по которому к нему обращается BFF.
В production gRPC Profile требует TLS. При запуске API ошибка PostgreSQL
отражается в readiness, liveness проверяет сам процесс.

Метрики HTTP снимаются с `/metrics`. SLO-правила требуют Prometheus Operator.
Для автоскейлинга prod нужен Metrics Server. NetworkPolicy требует поддержки
CNI и разрешает вход в Profile приложениям ProductsFlow из того же namespace.

Из каталога `helm/` выполните проверки рендера.

```bash
helm lint identity --strict -f identity/values-dev.yaml
helm template identity-dev identity -f identity/values-dev.yaml
helm lint identity --strict -f identity/values-prod.yaml
helm template identity-prod identity -f identity/values-prod.yaml
```

Примеры Argo CD используют отдельные пространства имён Python. Укажите
свой образ и значения окружения перед добавлением приложений. Dev
синхронизируется автоматически, prod вручную.
