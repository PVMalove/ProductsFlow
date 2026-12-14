"""Конвертация рублей в целые копейки для контрактов Catalog (ADR 0016)."""

from decimal import ROUND_HALF_UP, Decimal


def rubles_to_kopecks(price: Decimal | float) -> int:
    """Переводит рубли в копейки с округлением половины вверх."""
    kopecks = (Decimal(str(price)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(kopecks)
