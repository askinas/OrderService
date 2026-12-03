from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Voucher, VoucherRedemption
from app.schemas import (
    VoucherCreate,
    VoucherRead,
    VoucherValidateRequest,
    VoucherValidateResponse,
)
from app.services.voucher_service import compute_discount_cents

router = APIRouter(prefix="/vouchers", tags=["vouchers"])


@router.get("", response_model=list[VoucherRead])
async def list_vouchers(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Voucher).order_by(Voucher.id))
    return list(result.scalars().all())


@router.post("", response_model=VoucherRead, status_code=status.HTTP_201_CREATED)
async def create_voucher(payload: VoucherCreate, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(Voucher).where(Voucher.code == payload.code))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"Voucher '{payload.code}' already exists")
    voucher = Voucher(**payload.model_dump())
    db.add(voucher)
    await db.commit()
    await db.refresh(voucher)
    return voucher


@router.post("/validate", response_model=VoucherValidateResponse)
async def validate_voucher(
    payload: VoucherValidateRequest,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Voucher).where(Voucher.code == payload.code))
    voucher = result.scalar_one_or_none()
    if voucher is None or not voucher.is_active:
        return VoucherValidateResponse(
            valid=False, code=payload.code, discount_cents=0, reason="Invalid or inactive voucher"
        )
    if payload.subtotal_cents < voucher.min_order_cents:
        return VoucherValidateResponse(
            valid=False, code=payload.code, discount_cents=0, reason="Subtotal below minimum"
        )
    if voucher.used_count >= voucher.max_uses:
        return VoucherValidateResponse(
            valid=False, code=payload.code, discount_cents=0, reason="Usage limit reached"
        )

    user_cnt_res = await db.execute(
        select(func.count(VoucherRedemption.id)).where(
            VoucherRedemption.voucher_id == voucher.id,
            VoucherRedemption.user_id == payload.user_id,
        )
    )
    if user_cnt_res.scalar_one() >= voucher.max_uses_per_user:
        return VoucherValidateResponse(
            valid=False, code=payload.code, discount_cents=0, reason="Per-user limit reached"
        )

    return VoucherValidateResponse(
        valid=True,
        code=voucher.code,
        discount_cents=compute_discount_cents(voucher, payload.subtotal_cents),
    )
