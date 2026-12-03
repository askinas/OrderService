import time
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CartItem, OrderItem, Product


@dataclass
class ValidatedLineItem:
    product: Product
    quantity: int
    unit_price_cents: int
    line_total_cents: int


async def revalidate_products_for_checkout(
    db: AsyncSession,
    requested_items: list[tuple[int, int]],
) -> tuple[list[ValidatedLineItem], int]:
    """
    Revalidate every product on checkout.

    FLAW 2 (Slow Checkout due to Product Revalidation):
    - Instead of batching with `WHERE id IN (...)` or trusting cached cart snapshots,
      this performs uncached sequential N+1 queries for every item in the order:
      1. SELECT Product by id
      2. SELECT SUM(quantity) from order_items for historical/audit stock reconciliation
      3. SELECT COUNT/SUM from cart_items for pending cart demand check
    - All queries run sequentially inside the active checkout DB session/transaction,
      multiplying DB roundtrips and holding pool connections open longer under load.
    """
    started = time.perf_counter()
    validated: list[ValidatedLineItem] = []

    for product_id, quantity in requested_items:
        # N+1 query 1: fetch product row individually (no batching / no cache)
        result = await db.execute(select(Product).where(Product.id == product_id))
        product = result.scalar_one_or_none()
        if product is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Product {product_id} not found during checkout revalidation",
            )
        if not product.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Product {product.sku} is inactive",
            )

        # N+1 query 2: redundant per-item order history aggregation during checkout
        await db.execute(
            select(func.coalesce(func.sum(OrderItem.quantity), 0)).where(
                OrderItem.product_id == product.id
            )
        )

        # N+1 query 3: redundant per-item active cart demand check during checkout
        await db.execute(
            select(func.coalesce(func.sum(CartItem.quantity), 0)).where(
                CartItem.product_id == product.id
            )
        )

        if product.stock < quantity:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock for {product.sku}: requested {quantity}, available {product.stock}",
            )

        line_total = product.price_cents * quantity
        validated.append(
            ValidatedLineItem(
                product=product,
                quantity=quantity,
                unit_price_cents=product.price_cents,
                line_total_cents=line_total,
            )
        )

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return validated, elapsed_ms
