# Order · Helm и Argo CD

Соберите образ из каталога backend командой
`docker build --target runtime -f services/order-service/Dockerfile -t <image>:<tag> .`.
Укажите опубликованный образ через image.repository и image.tag. Замените адреса примеров в hosts и ingress значениями окружения.

## Доступы хостов

Каждая ссылка вида `имя/ключ` указывает на существующий Kubernetes Secret. Параметры files монтируются только в соответствующий под.

| Хост | Секреты |
| --- | --- |
| Миграции | order-db-migrator/url |
| api | order-catalog/ca.pem, order-db/url |
| customer | order-catalog/ca.pem, order-customer-tls/tls.crt, order-customer-tls/tls.key, order-db/url, order-exchange/client-secret |
| saga | order-db/url, order-kafka/ca.pem, order-payment/token, order-rabbitmq/url |
| outbox | order-db/url, order-rabbitmq/url |
| kafka-outbox | order-db/url, order-kafka/ca.pem |

Мигратор выполняется перед установкой и обновлением. Dev использует одну реплику. В prod API масштабирует HPA. Сетевые политики требуют поддержки CNI. Для TLS Ingress подготовьте сертификат из ingress.tls.

Из каталога helm выполните
`helm lint order --strict -f order/values-prod.yaml` и
`helm template order order -f order/values-dev.yaml`.
Примеры Argo CD синхронизируют dev автоматически, prod вручную.
