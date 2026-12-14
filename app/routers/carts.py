from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Cart, CartItem, Product
from app.schemas import CartCreate, CartItemAdd, CartRead

router = APIRouter(prefix="/carts", tags=["carts"])


@router.post("", response_model=CartRead, status_code=status.HTTP_201_CREATED)
async def create_cart(payload: CartCreate, db: AsyncSession = Depends(get_db)):
    cart = Cart(user_id=payload.user_id, status="OPEN")
    db.add(cart)
    await db.commit()
    await db.refresh(cart)
    return cart


@router.get("/{cart_id}", response_model=CartRead)
async def get_cart(cart_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Cart).where(Cart.id == cart_id))
    cart = result.scalar_one_or_none()
    if cart is None:
        raise HTTPException(status_code=404, detail="Cart not found")
    return cart


@router.post("/{cart_id}/items", response_model=CartRead)
async def add_cart_item(
    cart_id: int,
    payload: CartItemAdd,
    db: AsyncSession = Depends(get_db),
):
    cart_res = await db.execute(select(Cart).where(Cart.id == cart_id))
    cart = cart_res.scalar_one_or_none()
    if cart is None:
        raise HTTPException(status_code=404, detail="Cart not found")
    if cart.status != "OPEN":
        raise HTTPException(status_code=409, detail=f"Cart is {cart.status}")

    prod_res = await db.execute(select(Product).where(Product.id == payload.product_id))
    product = prod_res.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    item = CartItem(
        cart_id=cart.id,
        product_id=product.id,
        quantity=payload.quantity,
        cached_price_cents=product.price_cents,
    )
    db.add(item)
    await db.commit()
    await db.refresh(cart)
    return cart
