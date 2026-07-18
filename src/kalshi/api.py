"""Kalshi REST client with RSA-PSS signature auth.

Adapted from an earlier standalone Kalshi client.
"""
import time
import base64
import logging
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.backends import default_backend

from src import config

logger = logging.getLogger(__name__)

# Kalshi base URL (split for signing)
BASE_URL = "https://api.elections.kalshi.com"
API_PREFIX = "/trade-api/v2"


class KalshiAPI:
    def __init__(self):
        with open(config.KALSHI_PRIVATE_KEY_PATH, "r") as f:
            pem = f.read()
        self._pk = serialization.load_pem_private_key(
            pem.encode(), password=None, backend=default_backend()
        )
        self._api_key = config.KALSHI_API_KEY_ID
        self._session = requests.Session()
        logger.info("KalshiAPI initialized (key=%s...)", self._api_key[:8])

    def _sign(self, method: str, sign_path: str) -> dict:
        """Sign a request. sign_path includes /trade-api/v2 prefix."""
        ts = str(int(time.time() * 1000))
        msg = f"{ts}{method}{sign_path}".encode()
        sig = self._pk.sign(
            msg,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.DIGEST_LENGTH,
            ),
            hashes.SHA256(),
        )
        return {
            "KALSHI-ACCESS-KEY": self._api_key,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(),
            "KALSHI-ACCESS-TIMESTAMP": ts,
        }

    def _get(self, path: str, params: dict = None) -> dict:
        sign_path = f"{API_PREFIX}{path}"
        url = f"{BASE_URL}{sign_path}"
        headers = self._sign("GET", sign_path)
        resp = self._session.get(url, headers=headers, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _post(self, path: str, body: dict) -> dict:
        sign_path = f"{API_PREFIX}{path}"
        url = f"{BASE_URL}{sign_path}"
        headers = self._sign("POST", sign_path)
        headers["Content-Type"] = "application/json"
        resp = self._session.post(url, headers=headers, json=body, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _delete(self, path: str) -> dict:
        sign_path = f"{API_PREFIX}{path}"
        url = f"{BASE_URL}{sign_path}"
        headers = self._sign("DELETE", sign_path)
        resp = self._session.delete(url, headers=headers, timeout=15)
        resp.raise_for_status()
        return resp.json()

    # ── Account ──────────────────────────────────────────────
    def get_balance(self) -> float:
        data = self._get("/portfolio/balance")
        return data.get("balance", 0) / 100.0  # cents -> dollars

    # ── Markets ──────────────────────────────────────────────
    def get_markets(self, **kwargs) -> dict:
        """Return full response (with cursor + markets list)."""
        return self._get("/markets", params=kwargs)

    def get_market(self, ticker: str) -> dict:
        data = self._get(f"/markets/{ticker}")
        return data.get("market", {})

    def get_orderbook(self, ticker: str) -> dict:
        data = self._get(f"/markets/{ticker}/orderbook")
        return data.get("orderbook_fp", data.get("orderbook", {}))

    # ── Portfolio ────────────────────────────────────────────
    def get_positions(self, **kwargs) -> list:
        data = self._get("/portfolio/positions", params=kwargs)
        return data.get("market_positions", []) or data.get("positions", [])

    def get_orders(self, **kwargs) -> list:
        data = self._get("/portfolio/orders", params=kwargs)
        return data.get("orders", [])

    def get_fills(self, **kwargs) -> list:
        data = self._get("/portfolio/fills", params=kwargs)
        return data.get("fills", [])

    # ── Trading ──────────────────────────────────────────────
    def place_order(
        self,
        ticker: str,
        side: str,
        action: str = "buy",
        count: int = 1,
        order_type: str = "limit",
        yes_price: float = None,
        no_price: float = None,
        client_order_id: str = None,
    ) -> dict:
        body = {
            "ticker": ticker,
            "side": side,
            "action": action,
            "count": count,
            "type": order_type,
        }
        if client_order_id:
            body["client_order_id"] = client_order_id
        if yes_price is not None:
            body["yes_price"] = int(round(yes_price * 100))
        if no_price is not None:
            body["no_price"] = int(round(no_price * 100))

        logger.info("ORDER: %s %s %s x%d @ %.2f on %s",
                    action, side, order_type, count,
                    yes_price if yes_price is not None else no_price,
                    ticker)
        data = self._post("/portfolio/orders", body)
        order = data.get("order", {})
        logger.info("ORDER PLACED: %s", order.get("order_id", "?"))
        return order

    def cancel_order(self, order_id: str) -> dict:
        return self._delete(f"/portfolio/orders/{order_id}")
