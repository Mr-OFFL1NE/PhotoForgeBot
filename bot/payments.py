import logging
from . import texts
from decimal import Decimal, InvalidOperation
from typing import Any
import httpx


class PaymentError(Exception):
    """Invoice could not be verified."""


class Pay:
    def __init__(
        self, client: httpx.AsyncClient, key: str, use_fiat: bool, accepted_assets: str
    ) -> None:
        self.client = client
        self.key = key
        self.use_fiat = use_fiat
        self.assets = accepted_assets

    async def request(
        self, method: str, data: dict[str, Any], capture: list[str] | None = None
    ) -> dict[str, Any]:
        try:
            r = await self.client.post(
                "https://pay.crypt.bot/api/" + method,
                headers={"Crypto-Pay-API-Token": self.key},
                json=data,
            )
            if r.is_error:
                logging.warning(
                    "Crypto Pay HTTP %s %r",
                    r.status_code,
                    r.text.replace(self.key, "[redacted]"),
                )
            if capture is not None:
                capture.append(r.text)
            r.raise_for_status()
            body = r.json()
            if body["ok"] is not True or not isinstance(body["result"], dict):
                raise PaymentError
            return body["result"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise PaymentError from exc

    async def create(
        self, job: str, amount: str, capture: list[str] | None = None
    ) -> tuple[str, str]:
        result = await self.request(
            "createInvoice",
            dict(
                currency_type="fiat",
                **({"fiat": "USD"} if self.use_fiat else {"currency": "USD"}),
                amount=amount,
                accepted_assets=self.assets,
                description=texts.DESCRIPTION,
                payload=job,
                expires_in=1800,
                allow_comments=False,
                allow_anonymous=True,
            ),
            capture,
        )
        invoice = str(result.get("invoice_id"))
        url = str(result.get("bot_invoice_url"))
        if not invoice.isdigit() or not url.startswith("https://"):
            raise PaymentError
        return invoice, url

    async def paid(self, invoice: str, job: str, amount: str) -> bool:
        result = await self.request("getInvoices", {"invoice_ids": invoice})
        try:
            item = result["items"][0] if "items" in result else result
            if str(item["invoice_id"]) != invoice or item["status"] not in (
                "active",
                "expired",
                "paid",
            ):
                raise PaymentError
            if item["status"] != "paid":
                return False
            kind = item.get("currency_type")
            if kind == "fiat":
                currency = item.get("fiat")
            elif kind == "crypto":
                currency = item.get("currency")
            else:
                logging.warning("Unknown invoice currency type")
                raise PaymentError
            if (
                item["payload"] != job
                or Decimal(str(item["amount"])) != Decimal(amount)
                or currency != "USD"
            ):
                raise PaymentError
            return True
        except (KeyError, IndexError, TypeError, InvalidOperation) as exc:
            raise PaymentError from exc
