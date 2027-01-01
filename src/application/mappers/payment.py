from src.application.dto.payment.response import PaymentGetResponseDTO
from src.domain.entities.payment import Payment
from src.domain.value_objects.enum import Status


class PaymentMapper:
    @staticmethod
    def to_response(payment: Payment) -> PaymentGetResponseDTO:
        return PaymentGetResponseDTO(
            payment_id=payment.id,
            payment_sum=payment.payment_sum,
            currency=payment.currency,
            description=payment.description,
            meta=payment.meta,
            status=payment.status,
            webhook_url=payment.hook_url,
            created_at=payment.created_at,
            processed_at=payment.updated_at
            if payment.status != Status.PENDING
            else None,
        )
