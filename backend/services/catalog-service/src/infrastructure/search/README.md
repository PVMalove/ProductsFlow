# Catalog · Поиск

Адаптеры OpenSearch и Redis для индекса, курсоров, кеша и поисковой проекции Catalog.

## Состав

- [`cache.py`](cache.py)
- [`opensearch.py`](opensearch.py)
- [`snapshot_source.py`](snapshot_source.py)
- [`topology.py`](topology.py)

## Правило слоя

Публичное gRPC-чтение проверяет видимость найденных товаров по текущим данным Catalog. Кеш первой страницы не используется для произвольных курсоров.

[Описание родительского слоя](../README.md)
