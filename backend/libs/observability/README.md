# Observability · Наблюдаемость

- [HTTP middleware](src/observability/middleware.py) связывает запросы с контекстом корреляции.
- [Логирование](src/observability/formatters.py) настраивает структурированные записи.
- [Метрики](src/observability/metrics.py) регистрируют HTTP-запросы и ошибки.
- [Метрики БД](src/observability/db_metrics.py) измеряют операции SQLAlchemy.
- [Трассировка](src/observability/tracing.py) настраивает инструментацию FastAPI, HTTPX и SQLAlchemy.

Инструментацию подключают HTTP-хосты и воркеры. Контекст асинхронной доставки переносит observability-core.

Из `backend/` выполните `make check pkg=observability` и `make test pkg=observability`.

`harden_web_app` подключает сжатие Brotli/Gzip, проверку доверенных
`X-Forwarded-For` и `X-Forwarded-Proto` и лимиты на IP с политиками
`strict-write`, `search`, `upload` и `webhook`. Лимиты действуют на один
процесс. Для публичных ответов `http_cache` задаёт ETag и условный 304,
а для авторизованных запросов может установить `private, no-store`.

### Потоковые HTTP-ответы

Контекст запроса и счётчик активных запросов работают через ASGI.
Обработчики передают части ответа сразу, без промежуточных очередей и задач.
X-Request-ID устанавливается при отправке заголовков. Контекст сохраняется
до завершения ASGI-приложения, включая потоковую передачу и фоновые задачи.
Поэтому длительность в журнале и время учёта активного запроса могут вырасти
для длинных потоков. При отмене запроса контекст и счётчик восстанавливаются.
