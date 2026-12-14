import logging
import os
from contextlib import asynccontextmanager
from time import monotonic
from typing import Dict, Optional
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .bank import BankClient, BankError, BankFailure
from .models import PaymentRequest
from .payments import router as payments_router
from .repository import InMemoryPaymentRepository

logger = logging.getLogger("uvicorn.error.payment_gateway")

BANK_ERROR_RESPONSES = {
    BankFailure.UNAVAILABLE: (503, "Bank unavailable"),
    BankFailure.TIMEOUT: (504, "Bank request timed out"),
    BankFailure.BAD_RESPONSE: (502, "Unexpected bank response"),
}


async def log_request(request: Request, call_next):
    request_id = str(uuid4())
    request.state.request_id = request_id
    started = monotonic()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        route = request.scope.get("route")
        logger.info(
            "event=http_request request_id=%s method=%s route=%s status=%s duration_ms=%.1f",
            request_id, request.method, getattr(route, "path", "unmatched"),
            status_code, (monotonic() - started) * 1000,
        )


async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    errors = error.errors()
    if any(item["type"] == "json_invalid" and item["loc"][0] == "body" for item in errors):
        return JSONResponse(status_code=400, content={"detail": "Malformed JSON"})

    # Validation errors can include the submitted values. Only expose known field names.
    fields = sorted({
        item["loc"][1]
        for item in errors
        if len(item["loc"]) > 1
        and item["loc"][0] == "body"
        and item["loc"][1] in PaymentRequest.__annotations__
    })
    return JSONResponse(status_code=422, content={"detail": "Invalid request", "fields": fields})


async def bank_error(request: Request, error: BankError) -> JSONResponse:
    status_code, detail = BANK_ERROR_RESPONSES[error.failure]
    return JSONResponse(status_code=status_code, content={"detail": detail})


async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers={"X-Request-ID": request.state.request_id},
    )


async def ping() -> Dict[str, str]:
    return {"app": "payment-gateway-api"}


async def health() -> Dict[str, str]:
    return {"status": "ok"}


def create_app(bank_transport: Optional[httpx.AsyncBaseTransport] = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        async with httpx.AsyncClient(
            base_url=os.getenv("BANK_BASE_URL", "http://localhost:8080"),
            timeout=float(os.getenv("BANK_TIMEOUT_SECONDS", "3")),
            transport=bank_transport,
            trust_env=False,
        ) as client:
            application.state.bank = BankClient(client)
            yield

    application = FastAPI(title="Payment Gateway", lifespan=lifespan)
    application.state.payments = InMemoryPaymentRepository()

    application.middleware("http")(log_request)
    application.add_exception_handler(RequestValidationError, invalid_request)
    application.add_exception_handler(BankError, bank_error)
    application.add_exception_handler(Exception, unexpected_error)
    application.add_api_route("/", ping, methods=["GET"])
    application.add_api_route("/health", health, methods=["GET"], include_in_schema=False)
    application.include_router(payments_router)
    return application


app = create_app()
