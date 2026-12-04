# Catalog · Прикладной слой

Обрабатывает каталог, витрину и коммерческие снимки для Order.

## Структура

- [`commands/create_product.py`](commands/create_product.py). Создание карточки и добор владельца на холодном кеше.
- [`queries/search_products.py`](queries/search_products.py). Поиск, пагинация и сборка карточек.
- [`queries/batch_checkout_quotes.py`](queries/batch_checkout_quotes.py). Текущая цена, видимость и доступность для checkout.
- [`public_cards.py`](public_cards.py). Чтение и сборка публичного представления.

## Границы

Команды управляют транзакциями через Unit of Work. Запросы возвращают представления и проверяют видимость. Источник цены для Order остаётся в Catalog.

## Проверка

Из `backend/` выполните `make check pkg=catalog-service` и `make test pkg=catalog-service`.

[README сервиса](../../../README.md)
