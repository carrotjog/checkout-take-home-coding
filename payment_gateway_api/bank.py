import logging
from enum import Enum, auto
from time import monotonic

import httpx

from .models import PaymentRequest, PaymentStatus

logger = logging.getLogger("uvicorn.error.payment_gateway.bank")


class BankFailure(Enum):
    UNAVAILABLE = auto()
    TIMEOUT = auto()
    BAD_RESPONSE = auto()


class BankError(Exception):
    def __init__(self, failure: BankFailure):
        self.failure = failure


class BankClient:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def authorize(self, payment: PaymentRequest, request_id: str) -> PaymentStatus:
        started = monotonic()
        outcome = "unexpected_error"
        try:
            response = await self.client.post(
                "/payments",
                json={
                    "card_number": payment.card_number,
                    "expiry_date": f"{payment.expiry_month:02d}/{payment.expiry_year:04d}",
                    "currency": payment.currency,
                    "amount": payment.amount,
                    "cvv": payment.cvv,
                },
            )
            if response.status_code == 503:
                raise BankError(BankFailure.UNAVAILABLE)
            if response.status_code != 200:
                raise BankError(BankFailure.BAD_RESPONSE)
            try:
                payload = response.json()
            except ValueError:
                raise BankError(BankFailure.BAD_RESPONSE) from None
            if not isinstance(payload, dict) or type(payload.get("authorized")) is not bool:
                raise BankError(BankFailure.BAD_RESPONSE)
            status = PaymentStatus.AUTHORIZED if payload["authorized"] else PaymentStatus.DECLINED
            outcome = status.value
            return status
        except httpx.TimeoutException:
            outcome = BankFailure.TIMEOUT.name
            raise BankError(BankFailure.TIMEOUT) from None
        except httpx.NetworkError:
            outcome = BankFailure.UNAVAILABLE.name
            raise BankError(BankFailure.UNAVAILABLE) from None
        except httpx.RequestError:
            outcome = BankFailure.BAD_RESPONSE.name
            raise BankError(BankFailure.BAD_RESPONSE) from None
        except BankError as error:
            outcome = error.failure.name
            raise
        finally:
            logger.info(
                "event=bank_request request_id=%s outcome=%s duration_ms=%.1f",
                request_id, outcome, (monotonic() - started) * 1000,
            )
