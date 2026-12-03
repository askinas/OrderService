import asyncio
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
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
    """
    Validate voucher eligibility prior to creating the order.

    INTENTIONAL FLAW 1 (Duplicate Voucher Usage - TOCTOU Race Condition):
    - Uses a plain SELECT without `FOR UPDATE` row locking.
    - Checks `voucher.used_count < voucher.max_uses` and per-user redemption count
      in Python before any write occurs.
    - Yields while the rest of checkout proceeds, allowing concurrent requests
      for the same voucher (or same user) to all pass validation simultaneously.
    """
    settings = get_settings()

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

    # Non-atomic check: concurrent transactions all read the stale used_count here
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

    # Yield before committing redemption (widens the TOCTOU window)
    if settings.voucher_check_to_write_delay_ms > 0:
        await asyncio.sleep(settings.voucher_check_to_write_delay_ms / 1000.0)

    discount_cents = compute_discount_cents(voucher, subtotal_cents)
    return voucher, discount_cents


async def apply_voucher_redemption_flawed(
    db: AsyncSession,
    voucher: Voucher,
    user_id: str,
    order_id: int,
    discount_cents: int,
) -> VoucherRedemption:
    """
    Record voucher redemption using a non-atomic read-modify-write.

    INTENTIONAL FLAW 1 (continued):
    - Sets `voucher.used_count = voucher.used_count + 1` in Python rather than
      `UPDATE vouchers SET used_count = used_count + 1 WHERE id = :id AND used_count < max_uses`.
    - Inserts into `voucher_redemptions` which lacks a UNIQUE(voucher_id, user_id) constraint.
    """
    voucher.used_count = voucher.used_count + 1
    redemption = VoucherRedemption(
        voucher_id=voucher.id,
        user_id=user_id,
        order_id=order_id,
        discount_cents=discount_cents,
    )
    db.add(redemption)
    return redemption
