# Identity · HTTP API

Композиция FastAPI, зависимости запроса, авторизация и преобразование результата в HTTP.

## Состав

- [`composition.py`](composition.py)
- [`endpoints`](endpoints)
- [`errors.py`](errors.py)
- [`main.py`](main.py)
- [`schemas.py`](schemas.py)
- [`security.py`](security.py)

Фабрика `create_app(container)` привязывает обработчики и авторизацию к контейнеру приложения. `Closing` завершает общую сессию после каждого HTTP-запроса.

## Правило слоя

Бизнес-правила размещаются в прикладных сценариях. Схемы запроса и коды ответа определяются на HTTP-границе.

[Описание родительского слоя](../README.md)

`GET /health/live` отвечает без обращения к БД. `GET /health/ready`
возвращает готовность после проверки PostgreSQL или `503` при сбое.
