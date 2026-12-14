import uuid

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Cart, Order, OrderItem, Product
from app.schemas import CheckoutRequest
from app.services.product_service import revalidate_products_for_checkout
from app.services.voucher_service import (
    apply_voucher_redemption,
    check_voucher_for_checkout,
)


async def execute_checkout(db: AsyncSession, payload: CheckoutRequest) -> Order:
    """Execute order checkout and apply optional voucher promotion."""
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

    validated_items, validation_duration_ms = await revalidate_products_for_checkout(
        db, requested_items
    )

    subtotal_cents = sum(item.line_total_cents for item in validated_items)

    voucher = None
    discount_cents = 0
    if payload.voucher_code:
        voucher, discount_cents = await check_voucher_for_checkout(
            db,
            code=payload.voucher_code,
            user_id=payload.user_id,
            subtotal_cents=subtotal_cents,
        )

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
    await db.flush()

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
        line.product.stock = line.product.stock - line.quantity

    if voucher is not None:
        await apply_voucher_redemption(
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


async def cancel_order(db: AsyncSession, order_id: int) -> Order:
    """Cancel a confirmed order and restore reserved product stock."""
    result = await db.execute(select(Order).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Order {order_id} not found",
        )

    upd = await db.execute(
        update(Order)
        .where(Order.id == order_id, Order.status == "CONFIRMED")
        .values(status="CANCELED")
    )
    if upd.rowcount != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order {order_id} is already {order.status}",
        )

    for item in order.items:
        await db.execute(
            update(Product)
            .where(Product.id == item.product_id)
            .values(stock=Product.stock + item.quantity)
        )

    await db.commit()
    await db.refresh(order)
    return order
