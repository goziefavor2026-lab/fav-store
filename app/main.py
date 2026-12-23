import hashlib
import hmac
import json
import os
import sqlite3
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE_URL = "https://api.coinbase.com"
COMMERCE_URL = "https://api.commerce.coinbase.com"
SUPPORTED_CURRENCIES = {"USD", "EUR", "GBP", "CAD", "AUD", "JPY"}
CURRENCY_EXPONENTS = {"JPY": 0}
PRODUCTS = {
    "canvas-tote": {"name": "Canvas Tote", "price_usd": Decimal("18.00")},
    "ceramic-mug": {"name": "Ceramic Mug", "price_usd": Decimal("12.50")},
    "desk-lamp": {"name": "Desk Lamp", "price_usd": Decimal("34.99")},
}
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "data/orders.sqlite3"))
STATIC_DIR = Path(__file__).parent / "static"


def currency_quantum(currency: str) -> Decimal:
    return Decimal("1") if CURRENCY_EXPONENTS.get(currency) == 0 else Decimal("0.01")


def format_amount(amount: Decimal, currency: str) -> str:
    return str(amount.quantize(currency_quantum(currency), rounding=ROUND_HALF_UP))


def verify_webhook_signature(body: bytes, signature: str, secret: str) -> bool:
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def connect_database() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database() -> None:
    with connect_database() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                currency TEXT NOT NULL,
                total TEXT NOT NULL,
                status TEXT NOT NULL,
                charge_code TEXT UNIQUE,
                checkout_url TEXT,
                items_json TEXT
            )
            """
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(orders)")}
        if "items_json" not in columns:
            connection.execute("ALTER TABLE orders ADD COLUMN items_json TEXT")


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_database()
    yield


app = FastAPI(
    title="E-commerce Backend",
    version="0.1.0",
    description="Product catalog, multi-currency pricing, and Bitcoin checkout through Coinbase Commerce.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class CheckoutItem(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=20)


class CheckoutRequest(BaseModel):
    items: list[CheckoutItem] = Field(min_length=1, max_length=20)
    currency: str = "USD"


async def get_exchange_rate(base: str, quote: str) -> Decimal:
    if base == quote:
        return Decimal("1")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{BASE_URL}/v2/prices/{base}-{quote}/spot")
            response.raise_for_status()
            rate = Decimal(response.json()["data"]["amount"])
    except (httpx.HTTPError, KeyError, ValueError, InvalidOperation) as exc:
        raise HTTPException(status_code=502, detail="Currency exchange rate is currently unavailable") from exc
    if rate <= 0:
        raise HTTPException(status_code=502, detail="Currency exchange service returned an invalid rate")
    return rate


async def create_coinbase_charge(
    order_id: str, product_name: str, amount: str, currency: str
) -> tuple[str, str]:
    api_key = os.getenv("COINBASE_COMMERCE_API_KEY")
    if not api_key:
        raise HTTPException(status_code=503, detail="Bitcoin checkout is not configured")
    payload = {
        "name": product_name,
        "description": f"Order {order_id}",
        "pricing_type": "fixed_price",
        "local_price": {"amount": amount, "currency": currency},
        "metadata": {"order_id": order_id},
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"{COMMERCE_URL}/charges",
                headers={
                    "X-CC-Api-Key": api_key,
                    "X-CC-Version": "2018-03-22",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            charge = response.json()["data"]
            return charge["code"], charge["hosted_url"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Bitcoin checkout provider could not create the charge") from exc


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
async def storefront():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/currencies")
async def currencies():
    return {"base_currency": "USD", "supported": sorted(SUPPORTED_CURRENCIES), "bitcoin_checkout": "BTC"}


@app.get("/products")
async def products(currency: str = "USD"):
    currency = currency.upper()
    if currency not in SUPPORTED_CURRENCIES:
        raise HTTPException(status_code=400, detail="Unsupported currency")
    rate = await get_exchange_rate("USD", currency)
    items = [
        {
            "id": product_id,
            "name": product["name"],
            "price": format_amount(product["price_usd"] * rate, currency),
            "currency": currency,
        }
        for product_id, product in PRODUCTS.items()
    ]
    return {"products": items}


@app.get("/currencies/convert")
async def convert_currency(amount: Decimal, source: str, target: str):
    source, target = source.upper(), target.upper()
    if source not in SUPPORTED_CURRENCIES or target not in SUPPORTED_CURRENCIES:
        raise HTTPException(status_code=400, detail="Unsupported currency")
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")
    rate = await get_exchange_rate(source, target)
    return {
        "amount": format_amount(amount, source),
        "source": source,
        "converted_amount": format_amount(amount * rate, target),
        "target": target,
        "rate": str(rate),
    }


@app.post("/checkout", status_code=201)
async def checkout(request: CheckoutRequest):
    currency = request.currency.upper()
    if currency not in SUPPORTED_CURRENCIES:
        raise HTTPException(status_code=400, detail="Unsupported currency")
    order_items = []
    subtotal_usd = Decimal("0")
    for item in request.items:
        product = PRODUCTS.get(item.product_id)
        if product is None:
            raise HTTPException(status_code=404, detail=f"Product not found: {item.product_id}")
        subtotal_usd += product["price_usd"] * item.quantity
        order_items.append(
            {"product_id": item.product_id, "name": product["name"], "quantity": item.quantity}
        )

    rate = await get_exchange_rate("USD", currency)
    total = subtotal_usd * rate
    formatted_total = format_amount(total, currency)
    order_id = uuid4().hex
    summary = ", ".join(f"{item['quantity']} × {item['name']}" for item in order_items)
    legacy_product_id = order_items[0]["product_id"] if len(order_items) == 1 else "multiple"
    total_quantity = sum(item["quantity"] for item in order_items)

    with connect_database() as connection:
        connection.execute(
            """
            INSERT INTO orders (id, product_id, quantity, currency, total, status, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                legacy_product_id,
                total_quantity,
                currency,
                formatted_total,
                "creating",
                json.dumps(order_items),
            ),
        )

    try:
        charge_code, checkout_url = await create_coinbase_charge(
            order_id, summary, formatted_total, currency
        )
    except HTTPException as exc:
        with connect_database() as connection:
            connection.execute("UPDATE orders SET status = ? WHERE id = ?", ("failed", order_id))
        raise exc

    with connect_database() as connection:
        connection.execute(
            "UPDATE orders SET status = ?, charge_code = ?, checkout_url = ? WHERE id = ?",
            ("pending", charge_code, checkout_url, order_id),
        )
    return {
        "order_id": order_id,
        "status": "pending",
        "total": formatted_total,
        "currency": currency,
        "bitcoin_checkout_url": checkout_url,
    }


@app.get("/orders/{order_id}")
async def get_order(order_id: str):
    with connect_database() as connection:
        order = connection.execute(
            """
            SELECT id, product_id, quantity, currency, total, status, items_json
            FROM orders WHERE id = ?
            """,
            (order_id,),
        ).fetchone()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    result = dict(order)
    result["items"] = json.loads(result.pop("items_json") or "[]")
    return result


@app.post("/webhooks/coinbase-commerce")
async def coinbase_webhook(request: Request):
    secret = os.getenv("COINBASE_COMMERCE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="Payment webhook is not configured")
    body = await request.body()
    signature = request.headers.get("X-CC-Webhook-Signature", "")
    if not verify_webhook_signature(body, signature, secret):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        event = json.loads(body)
        event_type = event["event"]["type"]
        charge_code = event["event"]["data"]["code"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook payload") from exc
    if event_type == "charge:confirmed":
        with connect_database() as connection:
            result = connection.execute(
                "UPDATE orders SET status = ? WHERE charge_code = ? AND status = ?",
                ("paid", charge_code, "pending"),
            )
            if result.rowcount == 0:
                exists = connection.execute(
                    "SELECT 1 FROM orders WHERE charge_code = ?", (charge_code,)
                ).fetchone()
                if exists is None:
                    raise HTTPException(status_code=404, detail="Order for charge not found")
    return {"received": True}
