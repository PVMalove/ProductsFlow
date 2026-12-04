# Support · HTTP API

Композиция FastAPI, зависимости запроса, авторизация и преобразование результата в HTTP.

## Состав

- [`auth.py`](auth.py)
- [`dependencies.py`](dependencies.py)
- [`endpoints`](endpoints)
- [`main.py`](main.py)
- [`problem_route.py`](problem_route.py)
- [`schemas.py`](schemas.py)
- [`session.py`](session.py)
- [`support_credentials.py`](support_credentials.py)

## Правило слоя

Бизнес-правила размещаются в прикладных сценариях. Схемы запроса и коды ответа определяются на HTTP-границе.

[Описание родительского слоя](../README.md)
