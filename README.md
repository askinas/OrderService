# E-Commerce Order & Checkout Service

A Python **FastAPI** + **MySQL / MariaDB** e-commerce service focused on **Order & Checkout with Voucher Promotions**, including a **10/s, 100/s, and 1000/s** concurrency load test suite.

---

## Project Structure

- `app/main.py` — FastAPI application entrypoint, lifespan DB init/seed, `/health`, DB pool-timeout handler
- `app/config.py` — Settings (`DATABASE_URL`, pool size)
- `app/database.py` — Async SQLAlchemy engine & session management (`aiomysql`)
- `app/models.py` & `db/migrations/` — MariaDB/MySQL ORM models and Alembic migrations (`products`, `carts`, `cart_items`, `vouchers`, `orders`, `order_items`, `voucher_redemptions`)
- `alembic.ini` — Alembic configuration pointing to `db/migrations`
- `app/services/product_service.py` — Product revalidation on checkout
- `app/services/voucher_service.py` — Voucher validation and redemption
- `app/services/checkout_service.py` — Order checkout orchestration
- `app/routers/` — `products`, `carts`, `vouchers`, `checkout` (`/checkout`, `/orders`, `/orders/stats/anomalies`), `admin` (`/admin/reset`)
- `load_tests/run_concurrency_tests.py` — Paced async load runner for **10/s**, **100/s**, and **1000/s**
- `tests/` — Automated pytest suite

---

## Running with MariaDB & Docker Compose

```bash
docker compose up --build
```

The API container automatically runs `alembic upgrade head` before starting Uvicorn (`http://127.0.0.1:8000`, Swagger UI at `http://127.0.0.1:8000/docs`), backed by MariaDB 11.4 on port `3306`.

### Database Migrations (Alembic)

Create a new migration after updating `app/models.py`:

```bash
uv run alembic revision --autogenerate -m "describe_change"
```

Apply pending migrations:

```bash
uv run alembic upgrade head
```

### Run the 10/s, 100/s, 1000/s Concurrency Benchmark

With the service running:

```bash
uv run python -m load_tests.run_concurrency_tests --base-url http://127.0.0.1:8000 --rates 10,100,1000 --duration 3
```

Save a JSON report:

```bash
uv run python -m load_tests.run_concurrency_tests --base-url http://127.0.0.1:8000 --rates 10,100,1000 --duration 3 --report-json report.json
```

Inspect order/voucher/stock summary stats:

```bash
curl http://127.0.0.1:8000/orders/stats/anomalies
```

---

## Local Setup & Running Tests (`uv`)

Sync dependencies and create `.venv` automatically using `uv` (reads `pyproject.toml` and `uv.lock`):

```bash
uv sync
```

Start MariaDB, run migrations, and run the test suite via `uv`:

```bash
docker compose up -d mariadb
uv run alembic upgrade head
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

To target a custom MariaDB/MySQL URL for `pytest`:

- **Windows (PowerShell)**:
  ```powershell
  $env:TEST_DATABASE_URL="mysql+aiomysql://checkout_user:checkout_pass@127.0.0.1:3306/order_checkout"
  uv run pytest -v
  ```
- **Linux / macOS**:
  ```bash
  TEST_DATABASE_URL="mysql+aiomysql://checkout_user:checkout_pass@127.0.0.1:3306/order_checkout" uv run pytest -v
  ```
