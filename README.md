# E-commerce Backend

FastAPI starter backend with a sample product catalog, USD-based pricing, live fiat conversion via Coinbase's public spot-price API, and Bitcoin checkout through Coinbase Commerce.

## Run locally

```bash
uv sync
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/` for the storefront or `http://localhost:8000/docs` for the interactive API documentation. The sample catalog supports USD, EUR, GBP, CAD, AUD, and JPY. `/products?currency=EUR` returns converted catalog prices, and `POST /checkout` creates a hosted Coinbase Commerce checkout that can be paid in BTC.

## Configure checkout

Set `COINBASE_COMMERCE_API_KEY` and `COINBASE_COMMERCE_WEBHOOK_SECRET` in the environment. Configure Coinbase Commerce to send charge events to `/webhooks/coinbase-commerce`. Orders are marked paid only after a validly signed `charge:confirmed` webhook. Without credentials, catalog and health endpoints still run, while checkout returns an explicit configuration error.

Orders are stored in SQLite at `data/orders.sqlite3` by default; set `DATABASE_PATH` to change it. This is a starter backend: add authentication, inventory management, shipping/tax rules, deployment TLS, and production database operations before using it for a live store.
