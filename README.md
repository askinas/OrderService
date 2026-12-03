# E-Commerce Order & Checkout Service (with Intentional Flaws)

A Python **FastAPI** + **MySQL / MariaDB** e-commerce service focused on **Order & Checkout with Voucher Promotions**, built to demonstrate and benchmark three common production flaws under **10/s**, **100/s**, and **1000/s** concurrency—without any artificial `sleep()` delays:

1. **Duplicate Voucher Usage** (TOCTOU race condition & missing uniqueness constraints)
2. **Slow Checkout from Product Revalidation** (uncached sequential N+1 revalidation queries inside the active DB session)
3. **Duplicate Write on High Concurrency** (naive idempotency / cart-status pre-check without `UNIQUE` keys, `SELECT ... FOR UPDATE`, or atomic stock updates)

---

## Project Structure

- `app/main.py` — FastAPI application entrypoint, lifespan DB init/seed, `/health`, DB pool-timeout handler
- `app/config.py` — Settings (`DATABASE_URL`, pool size)
- `app/database.py` — Async SQLAlchemy engine & session management (`aiomysql`)
- `app/models.py` & `db/schema.sql` — MariaDB/MySQL schema (`products`, `carts`, `cart_items`, `vouchers`, `orders`, `order_items`, `voucher_redemptions`)
- `app/services/product_service.py` — **Flaw 2**: sequential N+1 product revalidation queries on checkout
- `app/services/voucher_service.py` — **Flaw 1**: non-atomic voucher check & read-modify-write redemption
- `app/services/checkout_service.py` — **Flaw 3**: non-atomic idempotency check, cart checkout race, and stock read-modify-write
- `app/routers/` — `products`, `carts`, `vouchers`, `checkout` (`/checkout`, `/orders`, `/orders/stats/anomalies`), `admin` (`/admin/reset`)
- `load_tests/run_concurrency_tests.py` — Paced async load runner for **10/s**, **100/s**, and **1000/s**
- `tests/test_checkout_flaws.py` — Automated pytest suite verifying all 3 flaws and the concurrency harness

---

## Intentional Flaws Explained

| Flaw | Where | Root Cause | Symptom Under Load |
|---|---|---|---|
| **1. Duplicate Voucher Usage** | `app/services/voucher_service.py`, `app/models.py` | Plain `SELECT` (no `FOR UPDATE`), Python check `used_count < max_uses`, missing `UNIQUE(voucher_id, user_id)` on `voucher_redemptions`, non-atomic `used_count + 1` | Single-use voucher (`PROMO100`, `max_uses=1`) is redeemed multiple times; `used_count` diverges from actual rows |
| **2. Slow Checkout (Product Revalidation)** | `app/services/product_service.py` | Sequential N+1 `SELECT`s per item (`Product`, `OrderItem` sum, `CartItem` sum) instead of batching/caching, executed inside the active DB session | Checkout latency and DB roundtrips scale linearly `O(N)` with item count; DB pool (`20+10`) saturates under high concurrency |
| **3. Duplicate Write on High Concurrency** | `app/services/checkout_service.py`, `db/schema.sql` | Non-unique `idx_orders_idempotency_key`, plain `SELECT` pre-check on `idempotency_key` & `cart.status`, non-atomic `stock = stock - qty` | Concurrent retries with the same `idempotency_key` or `cart_id` create multiple `orders` and lose stock updates |

---

## Running with MariaDB & Docker Compose

```bash
docker compose up --build
```

API will be available at `http://127.0.0.1:8000` (Swagger UI at `http://127.0.0.1:8000/docs`), backed by MariaDB 11.4 on port `3306`.

### Run the 10/s, 100/s, 1000/s Concurrency Benchmark

With the service running:

```bash
uv run python -m load_tests.run_concurrency_tests --base-url http://127.0.0.1:8000 --rates 10,100,1000 --duration 3
```

Save a JSON report:

```bash
uv run python -m load_tests.run_concurrency_tests --base-url http://127.0.0.1:8000 --rates 10,100,1000 --duration 3 --report-json report.json
```

Inspect DB anomalies directly at any time:

```bash
curl http://127.0.0.1:8000/orders/stats/anomalies
```

---

## Local Setup & Running Tests (`uv`)

Sync dependencies and create `.venv` automatically using `uv` (reads `pyproject.toml` and `uv.lock`):

```bash
uv sync
```

Run the test suite directly via `uv run` (uses `.venv` automatically):

```bash
uv run pytest -v
```

Or activate `.venv` if you want to run commands directly:

- **Windows (PowerShell)**:
  ```powershell
  .venv\Scripts\Activate.ps1
  ```
- **Linux / macOS**:
  ```bash
  source .venv/bin/activate
  ```

To run `pytest` against a live MariaDB/MySQL instance instead of the default local SQLite test fallback:

- **Windows (PowerShell)**:
  ```powershell
  $env:TEST_DATABASE_URL="mysql+aiomysql://checkout_user:checkout_pass@127.0.0.1:3306/order_checkout"
  uv run pytest -v
  ```
- **Linux / macOS**:
  ```bash
  TEST_DATABASE_URL="mysql+aiomysql://checkout_user:checkout_pass@127.0.0.1:3306/order_checkout" uv run pytest -v
  ```
