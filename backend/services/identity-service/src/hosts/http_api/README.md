# Identity · HTTP API

Композиция FastAPI, зависимости запроса, авторизация и преобразование результата в HTTP.

## Состав

- [`dependencies.py`](dependencies.py)
- [`endpoints`](endpoints)
- [`errors.py`](errors.py)
- [`main.py`](main.py)
- [`schemas.py`](schemas.py)
- [`security.py`](security.py)
- [`session.py`](session.py)

## Правило слоя

Бизнес-правила размещаются в прикладных сценариях. Схемы запроса и коды ответа определяются на HTTP-границе.

[Описание родительского слоя](../README.md)
