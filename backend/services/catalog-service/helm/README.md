# Catalog · Helm и Argo CD

Соберите образ из каталога backend командой
`docker build --target sqlserver_runtime -f services/catalog-service/Dockerfile -t <image>:<tag> .`.
Укажите опубликованный образ через image.repository и image.tag. Замените адреса примеров в hosts и ingress значениями окружения.

## Доступы хостов

Каждая ссылка вида `имя/ключ` указывает на существующий Kubernetes Secret. Параметры files монтируются только в соответствующий под.

| Хост | Секреты |
| --- | --- |
| Миграции | catalog-db-migrator/url, catalog-cards-migrator/url |
| api | catalog-db/url, catalog-redis/url, catalog-search/url, catalog-storage/access, catalog-storage/secret |
| grpc | catalog-cards/url, catalog-db/url, catalog-grpc-tls/tls.crt, catalog-grpc-tls/tls.key, catalog-redis/url, catalog-search/url, catalog-storage/access, catalog-storage/secret, storefront-catalog-token/token |
| owner | catalog-db/url, catalog-rabbitmq/url, identity-owner-barrier/key |
| outbox | catalog-db/url, catalog-rabbitmq/url |
| search | catalog-db/url, catalog-management/password, catalog-management/username, catalog-rabbitmq/url, catalog-search/url |
| cards | catalog-cards/url, catalog-rabbitmq/url |

Мигратор выполняется перед установкой и обновлением. Dev использует одну реплику. В prod API масштабирует HPA. Сетевые политики требуют поддержки CNI. Для TLS Ingress подготовьте сертификат из ingress.tls.

Из каталога helm выполните
`helm lint catalog --strict -f catalog/values-prod.yaml` и
`helm template catalog catalog -f catalog/values-dev.yaml`.
Примеры Argo CD синхронизируют dev автоматически, prod вручную.
