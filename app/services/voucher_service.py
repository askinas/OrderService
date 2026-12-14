from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Voucher, VoucherRedemption


def compute_discount_cents(voucher: Voucher, subtotal_cents: int) -> int:
    if voucher.discount_type == "PERCENT":
        discount = (subtotal_cents * voucher.discount_value) // 100
    else:
        discount = voucher.discount_value
    return min(discount, subtotal_cents)


async def check_voucher_for_checkout(
    db: AsyncSession,
    code: str,
    user_id: str,
    subtotal_cents: int,
) -> tuple[Voucher, int]:
    """Validate voucher eligibility and calculate the promo discount."""
    result = await db.execute(select(Voucher).where(Voucher.code == code))
    voucher = result.scalar_one_or_none()
    if voucher is None or not voucher.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Voucher '{code}' is invalid or inactive",
        )

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if voucher.starts_at and now < voucher.starts_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Voucher '{code}' is not active yet",
        )
    if voucher.expires_at and now > voucher.expires_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Voucher '{code}' has expired",
        )

    if subtotal_cents < voucher.min_order_cents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Order subtotal {subtotal_cents} is below minimum {voucher.min_order_cents} for voucher '{code}'",
        )

    if voucher.used_count >= voucher.max_uses:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Voucher '{code}' usage limit reached",
        )

    user_redemptions_res = await db.execute(
        select(func.count(VoucherRedemption.id)).where(
            VoucherRedemption.voucher_id == voucher.id,
            VoucherRedemption.user_id == user_id,
        )
    )
    user_redemptions = user_redemptions_res.scalar_one()
    if user_redemptions >= voucher.max_uses_per_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"User '{user_id}' has already reached redemption limit for '{code}'",
        )

    discount_cents = compute_discount_cents(voucher, subtotal_cents)
    return voucher, discount_cents


async def apply_voucher_redemption(
    db: AsyncSession,
    voucher: Voucher,
    user_id: str,
    order_id: int,
    discount_cents: int,
) -> VoucherRedemption:
    """Increment voucher usage count and record the redemption."""
    voucher.used_count = voucher.used_count + 1
    redemption = VoucherRedemption(
        voucher_id=voucher.id,
        user_id=user_id,
        order_id=order_id,
        discount_cents=discount_cents,
    )
    db.add(redemption)
    return redemption
