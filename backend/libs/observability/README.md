# Observability · Наблюдаемость

- [HTTP middleware](src/observability/middleware.py) связывает запросы с контекстом корреляции.
- [Логирование](src/observability/formatters.py) настраивает структурированные записи.
- [Метрики](src/observability/metrics.py) регистрируют HTTP-запросы и ошибки.
- [Метрики БД](src/observability/db_metrics.py) измеряют операции SQLAlchemy.
- [Трассировка](src/observability/tracing.py) настраивает инструментацию FastAPI, HTTPX и SQLAlchemy.

Инструментацию подключают HTTP-хосты и воркеры. Контекст асинхронной доставки переносит kernel-platform.

Из `backend/` выполните `make check pkg=observability` и `make test pkg=observability`.
