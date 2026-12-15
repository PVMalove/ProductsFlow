# Inventory · Kubernetes

Соберите единый образ из backend командой
`docker build --target runtime -f services/inventory-service/Dockerfile -t <image>:<tag> .`.
Укажите опубликованные image.repository и image.tag, адрес Identity для
загрузки JWKS, хост Ingress и доступные брокеры Kafka в values окружения.

Мигратор запускается до установки и обновления через Helm hook или Argo CD
PreSync. Для PostgreSQL создайте секреты inventory-db-migrator с DDL-правами
и inventory-db с DML-правами. Оба содержат ключ url в формате postgresql+asyncpg.
Для чтения с реплики задайте имя секрета в secrets.readDatabase.

Saga Worker и RabbitMQ outbox читают url из inventory-rabbitmq. Для Kafka
outbox и проектора подготовьте топик событий и DLQ. Проектор и API получают
url из inventory-mongo. При частном CA Kafka задайте secrets.kafkaCA и ключ
ca.pem. Параметр kafka.enabled=false отключает оба хоста Kafka и чтение MongoDB.

В dev запускается по одной реплике. В prod API масштабируется по CPU через
Metrics Server. Сбор метрик использует HTTP API и порт 9101 Saga Worker.
Для PrometheusRule нужен Prometheus Operator. NetworkPolicy применяется
при поддержке CNI. Ingress использует сертификат из inventory-tls.

Из каталога helm выполните `helm lint inventory --strict -f inventory/values-prod.yaml`
и `helm template inventory inventory -f inventory/values-dev.yaml`.
Примеры Argo CD используют автоматическую синхронизацию dev и ручную для prod.
