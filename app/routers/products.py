from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import CartItem, OrderItem, Product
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
    """Revalidate product state, historical order volume, and active cart demand."""
    result = await db.execute(select(Product).where(Product.id == product_id))
    product = result.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    ordered_qty = (
        await db.execute(
            select(func.coalesce(func.sum(OrderItem.quantity), 0)).where(
                OrderItem.product_id == product.id
            )
        )
    ).scalar_one()

    in_carts_qty = (
        await db.execute(
            select(func.coalesce(func.sum(CartItem.quantity), 0)).where(
                CartItem.product_id == product.id
            )
        )
    ).scalar_one()

    return {
        "product_id": product.id,
        "sku": product.sku,
        "price_cents": product.price_cents,
        "stock": product.stock,
        "is_active": product.is_active,
        "ordered_qty": int(ordered_qty),
        "in_carts_qty": int(in_carts_qty),
    }
