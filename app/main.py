from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app.config import get_settings
from app.database import get_engine, get_session_factory, init_db
from app.models import Product
from app.routers import admin, carts, checkout, products, vouchers
from app.seed import reset_and_seed


@asynccontextmanager
async def lifespan(_: FastAPI):
    engine = get_engine()
    await init_db(engine)
    session_factory = get_session_factory()
    async with session_factory() as session:
        count = (await session.execute(select(func.count(Product.id)))).scalar_one()
        if count == 0:
            settings = get_settings()
            await reset_and_seed(
                session,
                product_revalidate_delay_ms=settings.product_revalidate_delay_ms,
            )
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "E-commerce Order & Checkout Service with Voucher Promo (FastAPI + MySQL/MariaDB). "
            "Includes intentional flaws: duplicate voucher usage, slow checkout from product "
            "revalidation, and duplicate writes under high concurrency."
        ),
        lifespan=lifespan,
    )

    @app.exception_handler(SQLAlchemyTimeoutError)
    async def db_pool_timeout_handler(_: Request, exc: SQLAlchemyTimeoutError):
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Database connection pool exhausted due to slow checkout transactions",
                "error": str(exc),
            },
        )

    @app.get("/health")
    async def health():
        session_factory = get_session_factory()
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}

    app.include_router(products.router)
    app.include_router(carts.router)
    app.include_router(vouchers.router)
    app.include_router(checkout.router)
    app.include_router(admin.router)

    return app


app = create_app()
