"""
High-concurrency test runner for Order & Checkout Service at 10/s, 100/s, and 1000/s.

Demonstrates all three intentional flaws under realistic load:
1. Duplicate voucher usage (single-use PROMO100 and limited FLASH10 over-redeemed)
2. Slow checkout from sequential per-item product revalidation (latency + DB pool saturation)
3. Duplicate writes under high concurrency (same idempotency_key creating multiple orders)

Usage:
    python -m load_tests.run_concurrency_tests --base-url http://127.0.0.1:8000 --rates 10,100,1000 --duration 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any

import httpx


@dataclass
class RequestResult:
    status_code: int
    latency_ms: float
    error: str | None = None


@dataclass
class TierReport:
    target_rps: int
    duration_sec: float
    total_requests: int
    wall_time_sec: float
    achieved_rps: float
    status_counts: dict[str, int]
    error_count: int
    min_ms: float
    avg_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    anomalies: dict[str, Any]


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = (len(sorted_values) - 1) * (pct / 100.0)
    low = math.floor(idx)
    high = math.ceil(idx)
    if low == high:
        return round(sorted_values[low], 2)
    weight = idx - low
    return round(sorted_values[low] * (1 - weight) + sorted_values[high] * weight, 2)


async def send_checkout(
    client: httpx.AsyncClient,
    payload: dict[str, Any],
) -> RequestResult:
    started = time.perf_counter()
    try:
        resp = await client.post("/checkout", json=payload)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return RequestResult(status_code=resp.status_code, latency_ms=elapsed_ms)
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return RequestResult(
            status_code=0,
            latency_ms=elapsed_ms,
            error=f"{type(exc).__name__}: {exc}",
        )


def build_payload_for_index(
    idx: int,
    product_ids: list[int],
    scarce_product_id: int | None,
) -> dict[str, Any]:
    """
    Craft requests that stress all three flaws:
    - Always includes 2 items so sequential product revalidation multiplies latency.
    - First 20 requests use PROMO100 (max_uses=1) and user-1 (max_uses_per_user=1)
      or FLASH10 (max_uses=5) to trigger duplicate voucher usage.
    - Every 5 requests shares a colliding idempotency_key bucket to trigger
      duplicate writes under concurrent retries.
    """
    p1 = product_ids[0]
    p2 = product_ids[1] if len(product_ids) > 1 else product_ids[0]

    # Collide idempotency keys across concurrent waves (e.g. burst retries)
    if idx % 5 == 0:
        idem_key = f"idem-burst-{idx // 25}"
    else:
        idem_key = f"idem-uniq-{idx}"

    if idx < 20:
        voucher_code = "PROMO100"
        user_id = "promo-hunter-1"
    elif idx < 60:
        voucher_code = "FLASH10"
        user_id = f"user-{idx % 5}"
    else:
        voucher_code = "UNLIMITED20" if idx % 3 == 0 else None
        user_id = f"user-{idx % 50}"

    items = [{"product_id": p1, "quantity": 1}]
    if idx % 4 == 0 and scarce_product_id is not None:
        items.append({"product_id": scarce_product_id, "quantity": 1})
    else:
        items.append({"product_id": p2, "quantity": 1})

    return {
        "user_id": user_id,
        "items": items,
        "voucher_code": voucher_code,
        "idempotency_key": idem_key,
    }


async def run_rate_tier(
    client: httpx.AsyncClient,
    target_rps: int,
    duration_sec: float,
    revalidate_delay_ms: int,
) -> TierReport:
    reset_resp = await client.post(
        "/admin/reset",
        params={"product_revalidate_delay_ms": revalidate_delay_ms, "initial_stock": 100000},
    )
    reset_resp.raise_for_status()
    seeded = reset_resp.json()["seeded"]
    product_ids = [p["id"] for p in seeded["products"]]
    scarce = next((p["id"] for p in seeded["products"] if p["sku"] == "SKU-SCARCITY-04"), None)

    total_requests = max(1, int(round(target_rps * duration_sec)))
    interval = 1.0 / target_rps

    tasks: list[asyncio.Task[RequestResult]] = []
    start_time = time.perf_counter()

    # Open-loop paced scheduler to accurately inject 10/s, 100/s, and 1000/s
    for idx in range(total_requests):
        scheduled_at = start_time + idx * interval
        now = time.perf_counter()
        if scheduled_at > now:
            await asyncio.sleep(scheduled_at - now)
        payload = build_payload_for_index(idx, product_ids, scarce)
        tasks.append(asyncio.create_task(send_checkout(client, payload)))

    results = await asyncio.gather(*tasks)
    wall_time_sec = time.perf_counter() - start_time

    anomalies_resp = await client.get("/orders/stats/anomalies")
    anomalies_resp.raise_for_status()
    anomalies = anomalies_resp.json()

    status_counter = Counter(str(r.status_code) for r in results)
    latencies = sorted(r.latency_ms for r in results)
    error_count = sum(1 for r in results if r.status_code == 0 or r.status_code >= 500)

    return TierReport(
        target_rps=target_rps,
        duration_sec=duration_sec,
        total_requests=total_requests,
        wall_time_sec=round(wall_time_sec, 3),
        achieved_rps=round(total_requests / wall_time_sec, 2) if wall_time_sec > 0 else 0.0,
        status_counts=dict(status_counter),
        error_count=error_count,
        min_ms=round(latencies[0], 2) if latencies else 0.0,
        avg_ms=round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        p50_ms=percentile(latencies, 50),
        p95_ms=percentile(latencies, 95),
        p99_ms=percentile(latencies, 99),
        max_ms=round(latencies[-1], 2) if latencies else 0.0,
        anomalies=anomalies,
    )


def print_report(reports: list[TierReport]) -> None:
    print("\n" + "=" * 96)
    print("ORDER & CHECKOUT HIGH-CONCURRENCY BENCHMARK (10/s, 100/s, 1000/s)")
    print("=" * 96)
    header = (
        f"{'Target RPS':>10} | {'Reqs':>6} | {'Achieved':>9} | {'201 OK':>7} | "
        f"{'5xx/Err':>7} | {'p50 ms':>8} | {'p95 ms':>8} | {'p99 ms':>8} | "
        f"{'DupOrders':>9} | {'OverVoucher':>11}"
    )
    print(header)
    print("-" * len(header))
    for r in reports:
        ok_count = r.status_counts.get("201", 0)
        dup_orders = r.anomalies.get("extra_duplicate_orders", 0)
        over_v = sum(
            v.get("over_redeemed_by", 0)
            for v in r.anomalies.get("over_redeemed_vouchers", [])
        )
        print(
            f"{r.target_rps:>10} | {r.total_requests:>6} | {r.achieved_rps:>7.1f}/s | "
            f"{ok_count:>7} | {r.error_count:>7} | {r.p50_ms:>8.1f} | {r.p95_ms:>8.1f} | "
            f"{r.p99_ms:>8.1f} | {dup_orders:>9} | {over_v:>11}"
        )
    print("=" * 96)

    for r in reports:
        print(f"\n--- Details for {r.target_rps} req/s ---")
        print(f"Status codes : {r.status_counts}")
        print(
            f"Latency (ms) : min={r.min_ms}, avg={r.avg_ms}, "
            f"p50={r.p50_ms}, p95={r.p95_ms}, p99={r.p99_ms}, max={r.max_ms}"
        )
        print(
            f"Duplicate writes : duplicate_idempotency_keys={r.anomalies['duplicate_idempotency_keys']}, "
            f"extra_duplicate_orders={r.anomalies['extra_duplicate_orders']}"
        )
        print(f"Over-redeemed vouchers: {r.anomalies['over_redeemed_vouchers']}")
        print(
            f"Duplicate user voucher redemptions: "
            f"{r.anomalies['duplicate_user_voucher_redemptions']}"
        )


async def run_suite(
    base_url: str | None,
    rates: list[int],
    duration_sec: float,
    revalidate_delay_ms: int,
    in_process: bool = False,
) -> list[TierReport]:
    limits = httpx.Limits(max_connections=2500, max_keepalive_connections=500)
    timeout = httpx.Timeout(30.0, connect=10.0)

    if in_process:
        from app.database import configure_database, get_engine, init_db
        from app.main import create_app

        configure_database()
        engine = get_engine()
        await init_db(engine)
        app = create_app()

        transport = httpx.ASGITransport(app=app)
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver", timeout=timeout
            ) as client:
                reports = []
                for rate in rates:
                    reports.append(
                        await run_rate_tier(client, rate, duration_sec, revalidate_delay_ms)
                    )
                return reports
        finally:
            await engine.dispose()

    assert base_url is not None
    async with httpx.AsyncClient(
        base_url=base_url, limits=limits, timeout=timeout
    ) as client:
        reports = []
        for rate in rates:
            reports.append(
                await run_rate_tier(client, rate, duration_sec, revalidate_delay_ms)
            )
        return reports


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run 10/s, 100/s, 1000/s concurrency tests against Order & Checkout Service"
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--rates", default="10,100,1000", help="Comma-separated RPS tiers")
    parser.add_argument("--duration", type=float, default=3.0, help="Seconds per rate tier")
    parser.add_argument(
        "--revalidate-delay-ms",
        type=int,
        default=150,
        help="Per-item product revalidation delay in ms",
    )
    parser.add_argument(
        "--in-process",
        action="store_true",
        help="Run directly against FastAPI ASGI app without an external server",
    )
    parser.add_argument("--report-json", default=None, help="Optional path to save JSON report")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    rates = [int(x.strip()) for x in args.rates.split(",") if x.strip()]
    reports = asyncio.run(
        run_suite(
            base_url=args.base_url,
            rates=rates,
            duration_sec=args.duration,
            revalidate_delay_ms=args.revalidate_delay_ms,
            in_process=args.in_process,
        )
    )
    print_report(reports)
    if args.report_json:
        with open(args.report_json, "w", encoding="utf-8") as fh:
            json.dump([asdict(r) for r in reports], fh, indent=2)
        print(f"\nSaved JSON report to {args.report_json}")


if __name__ == "__main__":
    main()
