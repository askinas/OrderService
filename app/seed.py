import asyncio

from sqlalchemy import delete, func, select, text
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
        ),
        Product(
            sku="SKU-MOUSE-02",
            name="Wireless Ergonomic Mouse",
            price_cents=4900,
            stock=initial_stock,
            is_active=True,
        ),
        Product(
            sku="SKU-KB-03",
            name="Mechanical Keyboard 75%",
            price_cents=9900,
            stock=initial_stock,
            is_active=True,
        ),
        Product(
            sku="SKU-SCARCITY-04",
            name="Limited Collector GPU",
            price_cents=89900,
            stock=10,
            is_active=True,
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


async def seed_if_empty(db: AsyncSession) -> None:
    """Safely seed initial data once across concurrent workers using a DB advisory lock."""
    count = (await db.execute(select(func.count(Product.id)))).scalar_one()
    if count > 0:
        return

    acquired = (
        await db.execute(text("SELECT GET_LOCK('order_checkout_seed', 15)"))
    ).scalar_one()
    try:
        if acquired == 1:
            count = (await db.execute(select(func.count(Product.id)))).scalar_one()
            if count == 0:
                await reset_and_seed(db)
    finally:
        if acquired == 1:
            await db.execute(text("SELECT RELEASE_LOCK('order_checkout_seed')"))


async def _main() -> None:
    from app.database import get_engine, get_session_factory

    engine = get_engine()
    try:
        session_factory = get_session_factory()
        async with session_factory() as session:
            await seed_if_empty(session)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(_main())
