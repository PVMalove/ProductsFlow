# Inventory · Хосты

Поднимает HTTP Inventory, обработку саги и фоновые процессы.

## Структура

- [`http_api/main.py`](http_api/main.py). FastAPI и авторизация.
- [`http_api/endpoints/inventory_v2.py`](http_api/endpoints/inventory_v2.py). Чтение с ETag и аудируемая команда корректировки.
- [`saga_worker`](saga_worker/README.md). Приём событий товара, резервирование, выделение и освобождение.
- [`outbox_worker.py`](outbox_worker.py). Отправка результатов Order и снимков Catalog.
- [`migrator.py`](migrator.py). Миграции.

- [Описание пакета http_api](http_api/README.md)

## Границы

Проверка роли администратора выполняется на входе. Доменная проверка остатков выполняется на сервисе Inventory и действует для всех вызывающих.

## Проверка

Из `backend/` выполните `make check pkg=inventory-service` и `make test pkg=inventory-service`.

[README сервиса](../../README.md)
