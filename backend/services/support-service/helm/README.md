# Support · Helm и Argo CD

Соберите образ из каталога backend командой
`docker build --target runtime -f services/support-service/Dockerfile -t <image>:<tag> .`.
Укажите опубликованный образ через image.repository и image.tag. Замените адреса примеров в hosts и ingress значениями окружения.

## Доступы хостов

Каждая ссылка вида `имя/ключ` указывает на существующий Kubernetes Secret. Параметры files монтируются только в соответствующий под.

| Хост | Секреты |
| --- | --- |
| Миграции | support-db-migrator/url |
| api | support-audio/access, support-audio/secret, support-db/url, support-jwt/public.pem, support-redis/url, support-webhook/secret |
| ticket | support-db/url, support-jwt/public.pem, support-rabbitmq/url, support-redis/url |
| telegram | support-db/url, support-redis/url, support-telegram/bot-token |
| voice | support-audio/access, support-audio/secret, support-db/url, support-redis/url, support-telegram/bot-token |

Мигратор выполняется перед установкой и обновлением. Dev использует одну реплику. В prod API масштабирует HPA. Сетевые политики требуют поддержки CNI. Для TLS Ingress подготовьте сертификат из ingress.tls.

Из каталога helm выполните
`helm lint support --strict -f support/values-prod.yaml` и
`helm template support support -f support/values-dev.yaml`.
Примеры Argo CD синхронизируют dev автоматически, prod вручную.
