import asyncio
import time
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Product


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

    INTENTIONAL FLAW 2 (Slow Checkout due to Product Revalidation):
    1. Performs an N+1 unbatched SELECT per item instead of a single WHERE id IN (...)
       or reading from a fast cache / validated cart snapshot.
    2. Simulates a synchronous/sequential upstream product/pricing/inventory
       revalidation RPC per item (e.g. 150ms each) WHILE holding the active DB
       session/connection from the pool. Under 100/s and 1000/s load, this causes
       severe latency multiplication and MySQL/MariaDB connection pool exhaustion.
    """
    settings = get_settings()
    started = time.perf_counter()
    validated: list[ValidatedLineItem] = []

    for product_id, quantity in requested_items:
        # N+1 query per line item, without caching or batching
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

        # Simulate slow remote product/catalog/inventory revalidation check per item
        delay_ms = max(product.validation_latency_ms, settings.product_revalidate_delay_ms)
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)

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
