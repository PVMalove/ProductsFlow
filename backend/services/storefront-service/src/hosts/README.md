# Storefront · Хосты

Собирает HTTP-маршруты витрины и подключает канал пользователя.

## Структура

- [`http_api.py`](http_api.py). FastAPI, публичный каталог и профиль.
- [`order_routes.py`](order_routes.py). Маршруты checkout и восстановления результата.
- [`web_auth.py`](web_auth.py). Web login, callback и logout.

## Границы

Web использует защищённую cookie-сессию, проверку Origin и CSRF для изменений. iOS предъявляет access token. Оба канала обращаются в Order через делегирование.

## Проверка

Из `backend/` выполните `make check pkg=storefront-service` и `make test pkg=storefront-service`.

[README сервиса](../../README.md)

`GET /health/live` проверяет доступность HTTP-процесса. `GET /health/ready`
показывает доступность Redis для Web-сессий и наличие настроенного
канала iOS. Если Redis недоступен, зонд возвращает HTTP `200` и статус
`degraded`, чтобы iOS продолжал обслуживать запросы.

Дедлайны gRPC задаются отдельно для быстрых чтений, поиска и профиля,
котировки и мутаций, а также checkout. HTTP-обмен токенов Keycloak
использует свой таймаут. При разомкнутом Circuit Breaker хост сохраняет
контракт ошибок недоступности соответствующей зависимости.

В Kubernetes Deployment использует эти же пробы и даёт до четырёх секунд
на запрос к Redis. [Helm и Argo CD](../../helm/README.md)
