import hashlib
import hmac
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from decimal import Decimal
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.main import app, format_amount, initialize_database, verify_webhook_signature


class BackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_health_and_currency_catalog(self):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            self.assertEqual((await client.get("/health")).json(), {"status": "ok"})
            storefront = await client.get("/")
            self.assertEqual(storefront.status_code, 200)
            self.assertIn("Goodform", storefront.text)
            currencies = (await client.get("/currencies")).json()
            self.assertIn("EUR", currencies["supported"])
            self.assertEqual(currencies["bitcoin_checkout"], "BTC")

    @patch("app.main.get_exchange_rate", new_callable=AsyncMock)
    async def test_products_convert_base_prices_to_selected_fiat(self, exchange_rate):
        exchange_rate.return_value = Decimal("0.90")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/products?currency=EUR")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["products"][0]["price"], "16.20")

    @patch.dict(os.environ, {}, clear=False)
    @patch("app.main.get_exchange_rate", new_callable=AsyncMock)
    async def test_checkout_requires_provider_credentials(self, exchange_rate):
        os.environ.pop("COINBASE_COMMERCE_API_KEY", None)
        exchange_rate.return_value = Decimal("1")
        with TemporaryDirectory() as directory:
            with patch("app.main.DATABASE_PATH", Path(directory) / "orders.sqlite3"):
                initialize_database()
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    response = await client.post(
                        "/checkout",
                        json={
                            "items": [{"product_id": "ceramic-mug", "quantity": 1}],
                            "currency": "USD",
                        },
                    )
        self.assertEqual(response.status_code, 503)
        self.assertIn("not configured", response.json()["detail"])

    def test_amount_format_uses_currency_precision(self):
        self.assertEqual(format_amount(Decimal("3.456"), "USD"), "3.46")
        self.assertEqual(format_amount(Decimal("3.6"), "JPY"), "4")

    def test_webhook_signature_verification(self):
        payload = b'{"event":{"type":"charge:confirmed","data":{"code":"charge-1"}}}'
        secret = "local-test-secret"
        signature = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
        self.assertTrue(verify_webhook_signature(payload, signature, secret))
        self.assertFalse(verify_webhook_signature(payload, "invalid", secret))


if __name__ == "__main__":
    unittest.main()
