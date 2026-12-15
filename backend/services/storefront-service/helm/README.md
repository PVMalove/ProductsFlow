# Storefront · Helm и Argo CD

Chart разворачивает Python BFF с отдельными префиксами Ingress для Web и iOS,
HTTP-пробами и Service на порту 80. В dev работает одна реплика. В prod HPA
управляет числом реплик, PDB сохраняет доступность при плановых эвакуациях.
Для HPA нужен Metrics Server. NetworkPolicy требует поддержки со стороны CNI.

Соберите образ из `backend/` с помощью
`docker build -f services/storefront-service/Dockerfile -t <image>:<tag> .`.
Укажите опубликованные `image.repository` и `image.tag` в настройках окружения.
Задайте адреса Catalog, Identity, Order и Keycloak, HTTPS-origin браузера и
соответствующий хост Ingress. Production подключается к gRPC по TLS.

| Имя секрета по умолчанию | Ключи |
| --- | --- |
| `storefront-catalog-token` | `token` |
| `storefront-keycloak` | `bff-client-secret`, `web-client-secret` |
| `storefront-web` | `encryption-key` с 32 байтами в base64 |
| `storefront-redis` | `url` |
| Значение `secrets.grpcCA`, если задано | `catalog-ca.pem`, `identity-ca.pem`, `order-ca.pem` |
| `storefront-tls` | `tls.crt`, `tls.key` |

Подготовьте секреты в целевом namespace через менеджер секретов. После
изменения конфигурации подключения или ключей перезапустите поды.

Зонд `/health/ready` для Kubernetes сохраняет HTTP 200 при недоступности Redis.
iOS продолжает обслуживать запросы с Bearer JWT, тело пробы отражает
деградацию Web. Зонд `/health/live` проверяет процесс.

Укажите `observability.otlpEndpoint` для экспорта трасс и метрик через OTLP/gRPC.
Опциональный `PrometheusRule` требует Prometheus Operator и коллектора, который
передаёт атрибут ресурса `service.name` в метку `service_name`.
При включённой NetworkPolicy разрешите порт коллектора в `networkPolicy.upstreamPorts`.

Из папки `helm/` проверьте оба профиля.

```bash
helm lint storefront --strict -f storefront/values-dev.yaml
helm template storefront-dev storefront -f storefront/values-dev.yaml
helm lint storefront --strict -f storefront/values-prod.yaml
helm template storefront-prod storefront -f storefront/values-prod.yaml
```

Примеры в `argocd/` указывают на Python-репозиторий и отдельные пространства
имён. Перед подключением примеров задайте параметры образа и окружения.
Dev использует автоматическую синхронизацию, prod синхронизируется вручную.

Для доступа к Identity Profile поды Storefront получают метку
`app.kubernetes.io/part-of: productsflow`. Размещайте оба сервиса в одном
namespace, как в примерах Argo CD.
