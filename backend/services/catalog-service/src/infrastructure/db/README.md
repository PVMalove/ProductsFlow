# Catalog · PostgreSQL

Хранит состояние Catalog, модель владельца, снимки витрины и дедупликацию событий.

## Состав

- [`alembic`](alembic)
- [`audit.py`](audit.py)
- [`engine.py`](engine.py)
- [`entity_configurations`](entity_configurations)
- [`owner_read_model.py`](owner_read_model.py)
- [`processed_messages.py`](processed_messages.py)
- [`product_repository.py`](product_repository.py)
- [`product_sales.py`](product_sales.py)
- [`product_stock.py`](product_stock.py)
- [`public_cards.py`](public_cards.py)
- [`search_owner_state.py`](search_owner_state.py)
- [`unit_of_work.py`](unit_of_work.py)

Модель владельца принимает событие и фиксирует идентификатор inbox в одной SQL-транзакции. Обе проекции сравнивают версию с текущей внутри атомарного PostgreSQL upsert. Поисковая модель открывает отдельную транзакцию на событие и фиксирует принятую версию после успешного обновления индекса.

Мутации картинки блокируют строку товара через `FOR UPDATE`. Записи метаданных и явного аудита фиксируются одним Unit of Work.

## Правило слоя

ORM и миграции описывают локальную схему сервиса. Репозитории фиксируют изменения через Unit of Work. Прикладные сценарии используют порты.

[Описание родительского слоя](../README.md)
