from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Cart,
    CartItem,
    Order,
    OrderItem,
    Product,
    Voucher,
    VoucherRedemption,
)


async def reset_and_seed(
    db: AsyncSession,
    *,
    product_revalidate_delay_ms: int = 150,
    initial_stock: int = 10000,
) -> dict:
    """Truncate/clear transactional tables and seed deterministic benchmark data."""
    await db.execute(delete(VoucherRedemption))
    await db.execute(delete(OrderItem))
    await db.execute(delete(Order))
    await db.execute(delete(CartItem))
    await db.execute(delete(Cart))
    await db.execute(delete(Voucher))
    await db.execute(delete(Product))
    await db.commit()

    products = [
        Product(
            sku="SKU-LAPTOP-01",
            name="Pro Ultrabook 14",
            price_cents=129900,
            stock=initial_stock,
            is_active=True,
            validation_latency_ms=product_revalidate_delay_ms,
        ),
        Product(
            sku="SKU-MOUSE-02",
            name="Wireless Ergonomic Mouse",
            price_cents=4900,
            stock=initial_stock,
            is_active=True,
            validation_latency_ms=product_revalidate_delay_ms,
        ),
        Product(
            sku="SKU-KB-03",
            name="Mechanical Keyboard 75%",
            price_cents=9900,
            stock=initial_stock,
            is_active=True,
            validation_latency_ms=product_revalidate_delay_ms,
        ),
        Product(
            sku="SKU-SCARCITY-04",
            name="Limited Collector GPU",
            price_cents=89900,
            stock=10,
            is_active=True,
            validation_latency_ms=product_revalidate_delay_ms,
        ),
    ]
    db.add_all(products)
    await db.flush()

    vouchers = [
        Voucher(
            code="PROMO100",
            discount_type="PERCENT",
            discount_value=50,
            min_order_cents=1000,
            max_uses=1,
            max_uses_per_user=1,
            used_count=0,
            is_active=True,
        ),
        Voucher(
            code="FLASH10",
            discount_type="FIXED",
            discount_value=2000,
            min_order_cents=1000,
            max_uses=5,
            max_uses_per_user=1,
            used_count=0,
            is_active=True,
        ),
        Voucher(
            code="UNLIMITED20",
            discount_type="PERCENT",
            discount_value=20,
            min_order_cents=1000,
            max_uses=1_000_000,
            max_uses_per_user=1_000_000,
            used_count=0,
            is_active=True,
        ),
    ]
    db.add_all(vouchers)

    cart = Cart(user_id="seed-user-1", status="OPEN")
    db.add(cart)
    await db.flush()

    db.add_all(
        [
            CartItem(
                cart_id=cart.id,
                product_id=products[0].id,
                quantity=1,
                cached_price_cents=products[0].price_cents,
            ),
            CartItem(
                cart_id=cart.id,
                product_id=products[1].id,
                quantity=1,
                cached_price_cents=products[1].price_cents,
            ),
        ]
    )

    await db.commit()

    return {
        "products": [{"id": p.id, "sku": p.sku, "stock": p.stock} for p in products],
        "vouchers": [
            {"id": v.id, "code": v.code, "max_uses": v.max_uses} for v in vouchers
        ],
        "sample_cart_id": cart.id,
    }
