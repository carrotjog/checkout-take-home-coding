from datetime import datetime, timezone
from enum import Enum
from typing import List, Literal
from uuid import UUID

from pydantic import BaseModel, Field, ValidationInfo, field_validator


class PaymentRequest(BaseModel):
    card_number: str = Field(strict=True, pattern=r"^[0-9]{14,19}$")
    expiry_month: int = Field(strict=True, ge=1, le=12)
    expiry_year: int = Field(strict=True, ge=1, le=9999)
    currency: Literal["GBP", "USD", "EUR"]
    amount: int = Field(strict=True, gt=0)
    cvv: str = Field(strict=True, pattern=r"^[0-9]{3,4}$")

    @field_validator("expiry_year")
    @classmethod
    def validate_expiry(cls, year: int, info: ValidationInfo) -> int:
        month = info.data.get("expiry_month")
        now = datetime.now(timezone.utc)
        if month is not None and (year, month) < (now.year, now.month):
            raise ValueError("Card has expired")
        return year


class PaymentStatus(str, Enum):
    AUTHORIZED = "Authorized"
    DECLINED = "Declined"


class Payment(BaseModel):
    id: UUID
    status: PaymentStatus
    card_number_last_four: str
    expiry_month: int
    expiry_year: int
    currency: str
    amount: int


class ErrorResponse(BaseModel):
    detail: str


class ValidationErrorResponse(ErrorResponse):
    fields: List[str]
