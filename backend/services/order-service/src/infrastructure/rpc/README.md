# Order · gRPC-клиент

Адаптер пакетного RPC Catalog и делегирование токена от Order.

## Состав

- [`catalog_client.py`](catalog_client.py)
- [`delegating_catalog.py`](delegating_catalog.py)

## Правило слоя

Клиент запрашивает ограниченную аудиторию catalog-checkout и использует доверенный TLS в production.

[Описание родительского слоя](../README.md)
