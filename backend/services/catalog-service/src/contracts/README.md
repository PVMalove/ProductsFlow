# Catalog · Контракты

Определяет представления товара, фотографии и коммерческого снимка.

## Структура

- [`product.py`](product.py). Карточка и представление товара.
- [`product_image.py`](product_image.py). Данные изображения.
- [`checkout_quote.py`](checkout_quote.py). Снимок для расчёта заказа.
- [`money.py`](money.py). Сумма и валюта в контракте.

## Границы

Поля денежных контрактов передаются в минимальных единицах. Внутренние gRPC сообщения определяет общий пакет kernel-platform.

## Проверка

Из `backend/` выполните `make check pkg=catalog-service` и `make test pkg=catalog-service`.

[README сервиса](../../README.md)

### ProductView.price

Агрегат передаёт цену в `Decimal`. Адаптеры поиска также могут вернуть
`float`. Для расчёта стоимости в копейках используйте `rubles_to_kopecks`.
