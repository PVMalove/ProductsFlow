# Catalog · HTTP API

Композиция FastAPI, зависимости запроса, авторизация и преобразование результата в HTTP.

## Состав

- [`auth.py`](auth.py)
- [`dependencies.py`](dependencies.py)
- [`endpoints`](endpoints)
- [`main.py`](main.py)
- [`schemas.py`](schemas.py)
- [`session.py`](session.py)

## Правило слоя

Бизнес-правила размещаются в прикладных сценариях. Схемы запроса и коды ответа определяются на HTTP-границе.

[Описание родительского слоя](../README.md)

Приложение создаётся через `create_app(container)`. Каждый экземпляр
регистрирует свои HTTP-обработчики, чтобы overrides провайдеров
не влияли на соседнее ASGI-приложение. Адаптер запроса закрывает
`ContextLocalResource` через `Closing` после завершения ответа.
