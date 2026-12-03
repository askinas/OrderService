import asyncio
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models import Product
from app.schemas import ProductCreate, ProductRead

router = APIRouter(prefix="/products", tags=["products"])


@router.get("", response_model=list[ProductRead])
async def list_products(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Product).order_by(Product.id))
    return list(result.scalars().all())


@router.post("", response_model=ProductRead, status_code=status.HTTP_201_CREATED)
async def create_product(payload: ProductCreate, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(Product).where(Product.sku == payload.sku))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"SKU '{payload.sku}' already exists")
    product = Product(**payload.model_dump())
    db.add(product)
    await db.commit()
    await db.refresh(product)
    return product


@router.get("/{product_id}/validate")
async def validate_product_endpoint(
    product_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Simulates a slow product validation endpoint."""
    settings = get_settings()
    result = await db.execute(select(Product).where(Product.id == product_id))
    product = result.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    delay_ms = max(product.validation_latency_ms, settings.product_revalidate_delay_ms)
    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)

    return {
        "product_id": product.id,
        "sku": product.sku,
        "price_cents": product.price_cents,
        "stock": product.stock,
        "is_active": product.is_active,
        "validation_latency_ms": delay_ms,
    }
