from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .bank import BankClient
from .models import ErrorResponse, Payment, PaymentRequest, ValidationErrorResponse
from .repository import InMemoryPaymentRepository

router = APIRouter()


def get_bank(request: Request) -> BankClient:
    return request.app.state.bank


def get_repository(request: Request) -> InMemoryPaymentRepository:
    return request.app.state.payments


@router.post(
    "/payments",
    status_code=201,
    response_model=Payment,
    responses={
        400: {"model": ErrorResponse, "description": "Malformed JSON"},
        422: {"model": ValidationErrorResponse, "description": "Invalid payment request"},
        502: {"model": ErrorResponse, "description": "Unexpected bank response"},
        503: {"model": ErrorResponse, "description": "Bank unavailable"},
        504: {"model": ErrorResponse, "description": "Bank request timed out"},
    },
)
async def process_payment(
    payment: PaymentRequest,
    request: Request,
    response: Response,
    bank: BankClient = Depends(get_bank),
    payments: InMemoryPaymentRepository = Depends(get_repository),
) -> Payment:
    status = await bank.authorize(payment, request.state.request_id)

    record = Payment(
        id=uuid4(),
        status=status,
        card_number_last_four=payment.card_number[-4:],
        expiry_month=payment.expiry_month,
        expiry_year=payment.expiry_year,
        currency=payment.currency,
        amount=payment.amount,
    )
    payments.save(record)
    response.headers["Location"] = f"/payments/{record.id}"
    return record

@router.get(
    "/payments/{payment_id}",
    response_model=Payment,
    responses={
        404: {"model": ErrorResponse, "description": "Payment not found"},
        422: {"model": ValidationErrorResponse, "description": "Malformed payment ID"},
    },
)
async def get_payment(
    payment_id: UUID,
    payments: InMemoryPaymentRepository = Depends(get_repository),
) -> Payment:
    record = payments.get(payment_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return record
