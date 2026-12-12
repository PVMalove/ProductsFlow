# Support · HTTP API

Композиция FastAPI, зависимости запроса, авторизация и преобразование результата в HTTP.

## Состав

- [`auth.py`](auth.py)
- [`composition.py`](composition.py)
- [`endpoints`](endpoints)
- [`main.py`](main.py)
- [`problem_route.py`](problem_route.py)
- [`schemas.py`](schemas.py)
- [`support_credentials.py`](support_credentials.py)

## Правило слоя

Бизнес-правила размещаются в прикладных сценариях. Схемы запроса и коды ответа определяются на HTTP-границе.

[Описание родительского слоя](../README.md)

`create_app(container)` привязывает маршруты к контейнеру приложения. Авторизация, репозитории и обработчики HTTP разделяют одну сессию. WebSocket открывает короткую сессию для каждой проверки доступа.

`GET /health/live` и `GET /healthz` возвращают состояние HTTP-процесса.
`GET /health/ready` проверяет PostgreSQL и Redis, если задан
`SUPPORT_REDIS_URL`. При недоступности зависимости API возвращает
`503` со статусом каждой проверки.
