from typing import Dict, Optional
from uuid import UUID

from .models import Payment


class InMemoryPaymentRepository:
    def __init__(self) -> None:
        self._payments: Dict[UUID, Payment] = {}

    def save(self, payment: Payment) -> None:
        self._payments[payment.id] = payment

    def get(self, payment_id: UUID) -> Optional[Payment]:
        return self._payments.get(payment_id)
