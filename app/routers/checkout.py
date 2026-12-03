from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Order, OrderItem, Product, Voucher, VoucherRedemption
from app.schemas import AnomalyStats, CheckoutRequest, OrderRead
from app.services.checkout_service import execute_checkout

router = APIRouter(tags=["checkout-orders"])


@router.post("/checkout", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def checkout(payload: CheckoutRequest, db: AsyncSession = Depends(get_db)):
    return await execute_checkout(db, payload)


@router.get("/orders", response_model=list[OrderRead])
async def list_orders(
    limit: int = 100,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Order).order_by(Order.id.desc()).offset(offset).limit(limit)
    )
    return list(result.scalars().all())


@router.get("/orders/stats/anomalies", response_model=AnomalyStats)
async def get_anomaly_stats(db: AsyncSession = Depends(get_db)):
    """
    Inspect the database for concurrency anomalies caused by the intentional flaws:
    - Duplicate writes (duplicate idempotency_key or duplicate cart_id checkouts)
    - Duplicate / over-redeemed voucher usages & lost used_count updates
    - Stock anomalies (negative stock or stock drift)
    """
    total_orders = (await db.execute(select(func.count(Order.id)))).scalar_one()

    dup_idem_rows = (
        await db.execute(
            select(Order.idempotency_key, func.count(Order.id).label("cnt"))
            .where(Order.idempotency_key.is_not(None))
            .group_by(Order.idempotency_key)
            .having(func.count(Order.id) > 1)
        )
    ).all()
    duplicate_idempotency_keys = len(dup_idem_rows)
    extra_duplicate_orders = sum(row.cnt - 1 for row in dup_idem_rows)

    dup_cart_rows = (
        await db.execute(
            select(Order.cart_id, func.count(Order.id).label("cnt"))
            .where(Order.cart_id.is_not(None))
            .group_by(Order.cart_id)
            .having(func.count(Order.id) > 1)
        )
    ).all()
    duplicate_cart_checkouts = len(dup_cart_rows)

    # Voucher redemptions vs limits
    vouchers = list((await db.execute(select(Voucher).order_by(Voucher.id))).scalars().all())
    redemption_counts = dict(
        (
            await db.execute(
                select(
                    VoucherRedemption.voucher_id,
                    func.count(VoucherRedemption.id),
                ).group_by(VoucherRedemption.voucher_id)
            )
        ).all()
    )

    over_redeemed_vouchers = []
    for v in vouchers:
        actual_redemptions = redemption_counts.get(v.id, 0)
        if actual_redemptions > v.max_uses or v.used_count != actual_redemptions:
            over_redeemed_vouchers.append(
                {
                    "voucher_id": v.id,
                    "code": v.code,
                    "max_uses": v.max_uses,
                    "recorded_used_count": v.used_count,
                    "actual_redemption_rows": actual_redemptions,
                    "over_redeemed_by": max(0, actual_redemptions - v.max_uses),
                    "lost_counter_updates": actual_redemptions - v.used_count,
                }
            )

    dup_user_voucher_rows = (
        await db.execute(
            select(
                VoucherRedemption.voucher_id,
                Voucher.code,
                Voucher.max_uses_per_user,
                VoucherRedemption.user_id,
                func.count(VoucherRedemption.id).label("cnt"),
            )
            .join(Voucher, Voucher.id == VoucherRedemption.voucher_id)
            .group_by(
                VoucherRedemption.voucher_id,
                Voucher.code,
                Voucher.max_uses_per_user,
                VoucherRedemption.user_id,
            )
            .having(func.count(VoucherRedemption.id) > Voucher.max_uses_per_user)
        )
    ).all()

    duplicate_user_voucher_redemptions = [
        {
            "voucher_id": r.voucher_id,
            "code": r.code,
            "user_id": r.user_id,
            "redemptions": r.cnt,
            "max_uses_per_user": r.max_uses_per_user,
        }
        for r in dup_user_voucher_rows
    ]

    # Stock summary
    products = list((await db.execute(select(Product).order_by(Product.id))).scalars().all())
    ordered_qty_map = dict(
        (
            await db.execute(
                select(
                    OrderItem.product_id,
                    func.coalesce(func.sum(OrderItem.quantity), 0),
                ).group_by(OrderItem.product_id)
            )
        ).all()
    )
    products_stock_summary = [
        {
            "product_id": p.id,
            "sku": p.sku,
            "remaining_stock": p.stock,
            "total_ordered_qty": int(ordered_qty_map.get(p.id, 0)),
            "oversold_negative_stock": p.stock < 0,
        }
        for p in products
    ]

    return AnomalyStats(
        total_orders=total_orders,
        duplicate_idempotency_keys=duplicate_idempotency_keys,
        extra_duplicate_orders=extra_duplicate_orders,
        duplicate_cart_checkouts=duplicate_cart_checkouts,
        over_redeemed_vouchers=over_redeemed_vouchers,
        duplicate_user_voucher_redemptions=duplicate_user_voucher_redemptions,
        products_stock_summary=products_stock_summary,
    )


@router.get("/orders/{order_id}", response_model=OrderRead)
async def get_order(order_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Order).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order
