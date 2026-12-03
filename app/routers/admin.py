from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.seed import reset_and_seed

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/reset")
async def reset_database_for_test(
    initial_stock: int = Query(default=10000, ge=1, le=10_000_000),
    db: AsyncSession = Depends(get_db),
):
    """Reset transactional data and re-seed baseline products, vouchers, and cart."""
    seeded = await reset_and_seed(db, initial_stock=initial_stock)
    return {"status": "reset_complete", "seeded": seeded}
