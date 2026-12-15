from contracts.checkout_quote import CheckoutQuoteView
from contracts.money import rubles_to_kopecks
from contracts.product import ProductView
from core.domain.entities.product import Product


def product_view(product: Product) -> ProductView:
    return ProductView(
        id=product.id.value,
        name=product.name,
        description=product.description,
        price=float(product.price),
        category=product.category,
        user_id=product.user_id,
        is_active=product.is_active,
    )


def checkout_quote_view(
    product: Product, quantity: int, *, unit_price_kopecks: int | None = None
) -> CheckoutQuoteView:
    return CheckoutQuoteView(
        product_id=product.id.value,
        description=product.description,
        unit_price_kopecks=(
            rubles_to_kopecks(product.price)
            if unit_price_kopecks is None
            else unit_price_kopecks
        ),
        quantity=quantity,
    )
