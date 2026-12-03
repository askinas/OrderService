import asyncio
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Cart, Order, OrderItem
from app.schemas import CheckoutRequest
from app.services.product_service import revalidate_products_for_checkout
from app.services.voucher_service import (
    apply_voucher_redemption_flawed,
    check_voucher_for_checkout,
)


async def execute_checkout(db: AsyncSession, payload: CheckoutRequest) -> Order:
    """
    Execute order checkout with voucher promo.

    Contains THREE intentional architectural & concurrency flaws:
    1. Duplicate Voucher Usage:
       Non-atomic check-then-increment on `vouchers.used_count` and no unique
       constraint on `voucher_redemptions(voucher_id, user_id)`.
    2. Slow Checkout (Product Revalidation):
       Revalidates every product sequentially via N+1 DB queries + slow per-item
       validation delay while holding the DB session/connection open.
    3. Duplicate Write on High Concurrency:
       Checks `idempotency_key` and `cart.status` with plain SELECTs (no UNIQUE
       constraint, no `FOR UPDATE` lock, no atomic `UPDATE ... WHERE status='OPEN'`),
       and updates product stock with Python read-modify-write. Concurrent requests
       or retries create duplicate orders, duplicate order_items, and stock drift.
    """
    settings = get_settings()

    # FLAW 3: Naive non-atomic idempotency check (no UNIQUE key or lock)
    if payload.idempotency_key:
        existing_res = await db.execute(
            select(Order).where(Order.idempotency_key == payload.idempotency_key)
        )
        existing_order = existing_res.scalars().first()
        if existing_order is not None:
            return existing_order

    cart: Cart | None = None
    requested_items: list[tuple[int, int]] = []

    if payload.cart_id is not None:
        cart_res = await db.execute(select(Cart).where(Cart.id == payload.cart_id))
        cart = cart_res.scalar_one_or_none()
        if cart is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Cart {payload.cart_id} not found",
            )
        # FLAW 3: Unprotected status check; concurrent checkouts for same cart all see OPEN
        if cart.status != "OPEN":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cart {cart.id} is already {cart.status}",
            )
        if not cart.items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cart {cart.id} has no items",
            )
        requested_items = [(item.product_id, item.quantity) for item in cart.items]
    elif payload.items:
        requested_items = [(item.product_id, item.quantity) for item in payload.items]

    # FLAW 2: Slow sequential N+1 product revalidation inside the active DB transaction/session
    validated_items, validation_duration_ms = await revalidate_products_for_checkout(
        db, requested_items
    )

    subtotal_cents = sum(item.line_total_cents for item in validated_items)

    # FLAW 1: Non-atomic voucher validation (TOCTOU race)
    voucher = None
    discount_cents = 0
    if payload.voucher_code:
        voucher, discount_cents = await check_voucher_for_checkout(
            db,
            code=payload.voucher_code,
            user_id=payload.user_id,
            subtotal_cents=subtotal_cents,
        )

    # FLAW 3 (amplified): Simulate payment/order-prep delay before writing order rows
    if settings.checkout_processing_delay_ms > 0:
        await asyncio.sleep(settings.checkout_processing_delay_ms / 1000.0)

    total_cents = max(0, subtotal_cents - discount_cents)
    order = Order(
        order_number=f"ORD-{uuid.uuid4().hex[:12].upper()}",
        user_id=payload.user_id,
        cart_id=cart.id if cart else None,
        idempotency_key=payload.idempotency_key,
        status="CONFIRMED",
        subtotal_cents=subtotal_cents,
        discount_cents=discount_cents,
        total_cents=total_cents,
        voucher_code=voucher.code if voucher else None,
        validation_duration_ms=validation_duration_ms,
    )
    db.add(order)
    await db.flush()  # Obtain order.id

    for line in validated_items:
        db.add(
            OrderItem(
                order_id=order.id,
                product_id=line.product.id,
                sku=line.product.sku,
                quantity=line.quantity,
                unit_price_cents=line.unit_price_cents,
                line_total_cents=line.line_total_cents,
            )
        )
        # FLAW 3: Non-atomic stock decrement (lost updates & overselling under concurrency)
        line.product.stock = line.product.stock - line.quantity

    if voucher is not None:
        await apply_voucher_redemption_flawed(
            db,
            voucher=voucher,
            user_id=payload.user_id,
            order_id=order.id,
            discount_cents=discount_cents,
        )

    if cart is not None:
        cart.status = "CHECKED_OUT"

    await db.commit()
    await db.refresh(order)
    return order
