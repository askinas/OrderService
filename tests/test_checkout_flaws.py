import asyncio
import os
import time

import httpx
import pytest

from load_tests.run_concurrency_tests import run_rate_tier


@pytest.fixture
async def client(tmp_path, monkeypatch):
    """
    Create an isolated test database & FastAPI client.
    Uses TEST_DATABASE_URL (e.g., MariaDB/MySQL) if provided, otherwise falls back
    to an isolated local SQLite async database for unit/concurrency verification.
    """
    db_url = os.environ.get(
        "TEST_DATABASE_URL",
        f"sqlite+aiosqlite:///{(tmp_path / 'test_checkout.db').as_posix()}",
    )
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("PRODUCT_REVALIDATE_DELAY_MS", "50")
    monkeypatch.setenv("VOUCHER_CHECK_TO_WRITE_DELAY_MS", "30")
    monkeypatch.setenv("CHECKOUT_PROCESSING_DELAY_MS", "20")

    from app.config import get_settings
    from app.database import configure_database, init_db
    from app.main import create_app

    get_settings.cache_clear()
    test_engine, _ = configure_database(db_url)
    await init_db(test_engine)

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=30.0
    ) as ac:
        resp = await ac.post(
            "/admin/reset",
            params={"product_revalidate_delay_ms": 50, "initial_stock": 50000},
        )
        assert resp.status_code == 200
        yield ac

    await test_engine.dispose()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_flaw1_duplicate_voucher_usage_under_concurrency(client: httpx.AsyncClient):
    """
    Single-use voucher PROMO100 (max_uses=1, max_uses_per_user=1) should allow only 1
    redemption, but due to the TOCTOU flaw, concurrent requests redeem it multiple times.
    """
    products = (await client.get("/products")).json()
    pid = products[0]["id"]

    async def place_order(i: int):
        return await client.post(
            "/checkout",
            json={
                "user_id": "same-user-1",
                "items": [{"product_id": pid, "quantity": 1}],
                "voucher_code": "PROMO100",
                "idempotency_key": f"voucher-race-{i}",
            },
        )

    responses = await asyncio.gather(*(place_order(i) for i in range(10)))
    successes = [r for r in responses if r.status_code == 201]
    assert len(successes) > 1, "Expected duplicate voucher redemptions under concurrency"

    anomalies = (await client.get("/orders/stats/anomalies")).json()
    promo_anomalies = [
        v for v in anomalies["over_redeemed_vouchers"] if v["code"] == "PROMO100"
    ]
    assert promo_anomalies, "Expected PROMO100 to be flagged as over-redeemed"
    assert promo_anomalies[0]["actual_redemption_rows"] == len(successes)
    assert len(anomalies["duplicate_user_voucher_redemptions"]) >= 1


@pytest.mark.asyncio
async def test_flaw2_slow_checkout_from_product_revalidation(client: httpx.AsyncClient):
    """
    Checkout revalidates each item sequentially with N+1 queries + delay,
    multiplying checkout latency by item count.
    """
    products = (await client.get("/products")).json()
    items = [{"product_id": p["id"], "quantity": 1} for p in products[:3]]

    started = time.perf_counter()
    resp = await client.post(
        "/checkout",
        json={
            "user_id": "slow-user",
            "items": items,
            "idempotency_key": "slow-checkout-1",
        },
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    assert resp.status_code == 201
    body = resp.json()
    # 3 items * 50ms delay = >= 150ms spent just in product revalidation
    assert body["validation_duration_ms"] >= 140
    assert elapsed_ms >= 150


@pytest.mark.asyncio
async def test_flaw3_duplicate_write_on_high_concurrency(client: httpx.AsyncClient):
    """
    Concurrent requests sharing the exact same idempotency_key bypass the naive
    SELECT pre-check and write duplicate orders.
    """
    products = (await client.get("/products")).json()
    pid = products[0]["id"]

    async def place_duplicate():
        return await client.post(
            "/checkout",
            json={
                "user_id": "retry-user",
                "items": [{"product_id": pid, "quantity": 1}],
                "idempotency_key": "shared-idem-key-123",
            },
        )

    responses = await asyncio.gather(*(place_duplicate() for _ in range(10)))
    created = [r.json() for r in responses if r.status_code == 201]
    distinct_order_ids = {o["id"] for o in created}
    assert len(distinct_order_ids) > 1, "Expected duplicate order writes for same idempotency_key"

    anomalies = (await client.get("/orders/stats/anomalies")).json()
    assert anomalies["duplicate_idempotency_keys"] >= 1
    assert anomalies["extra_duplicate_orders"] >= 1


@pytest.mark.asyncio
async def test_concurrency_tiers_10_100_1000_rps_harness(client: httpx.AsyncClient):
    """
    Verify the 10/s, 100/s, and 1000/s concurrency test runner executes cleanly
    across all three rate tiers and records flaw telemetry.
    """
    reports = []
    for rate, dur in [(10, 0.5), (100, 0.5), (1000, 0.3)]:
        report = await run_rate_tier(
            client,
            target_rps=rate,
            duration_sec=dur,
            revalidate_delay_ms=20,
        )
        reports.append(report)
        assert report.total_requests > 0
        assert report.achieved_rps > 0
        assert report.anomalies["total_orders"] > 0

    # At 100/s and 1000/s, duplicate orders and over-redeemed vouchers should appear
    assert reports[1].anomalies["extra_duplicate_orders"] > 0
    assert len(reports[2].anomalies["over_redeemed_vouchers"]) > 0
