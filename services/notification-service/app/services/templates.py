"""Event → template mapping (BR-1), default templates for every code x channel, sample contexts (BR-7)."""

from typing import Any

EVENT_TEMPLATES: dict[str, str] = {
    "policy.purchased": "POLICY_PURCHASED",
    "policy.issued": "POLICY_ISSUED",
    "policy.cancelled": "POLICY_CANCELLED",
    "policy.renewal_due": "RENEWAL_REMINDER",
    "payment.succeeded": "PAYMENT_SUCCEEDED",
    "payment.failed": "PAYMENT_FAILED",
    "payment.refund_processed": "REFUND_PROCESSED",
    "claim.filed": "CLAIM_FILED",
    "claim.status_changed": "CLAIM_STATUS_CHANGED",
}
TEMPLATE_CODES = list(EVENT_TEMPLATES.values())

# (subject, email html body, sms body) — only event `data` fields + customerName are in scope (BR-6)
DEFAULTS: dict[str, tuple[str, str, str]] = {
    "POLICY_PURCHASED": (
        "Your {{ planName }} policy is awaiting payment",
        "<p>Hi {{ customerName }},</p><p>Your {{ productType }} policy <b>{{ planName }}</b> "
        "has been created. "
        "Please pay {{ premiumAmount | money }} by {{ paymentDueBy | date }} to activate it.</p>",
        "Policy {{ planName }} created. "
        "Pay {{ premiumAmount | money }} by {{ paymentDueBy | date }} to activate.",
    ),
    "POLICY_ISSUED": (
        "Policy {{ policyNumber }} is active",
        "<p>Hi {{ customerName }},</p><p>Your policy <b>{{ policyNumber }}</b> ({{ planName }}) "
        "is active from "
        "{{ startDate | date }} to {{ endDate | date }}. Sum insured {{ sumInsured | money }}.</p>"
        "<p>Download your policy document from your account ({{ documentUrl }}).</p>",
        "Policy {{ policyNumber }} active {{ startDate | date }} - {{ endDate | date }}.",
    ),
    "POLICY_CANCELLED": (
        "Policy cancelled",
        "<p>Hi {{ customerName }},</p><p>Your policy {{ policyNumber or policyId }} has been cancelled "
        "({{ reason }}).{% if refundAmount %} A refund of {{ refundAmount | money }} "
        "is on its way.{% endif %}</p>",
        "Policy {{ policyNumber or policyId }} cancelled."
        "{% if refundAmount %} Refund {{ refundAmount | money }}.{% endif %}",
    ),
    "RENEWAL_REMINDER": (
        "Your policy {{ policyNumber }} expires in {{ daysUntilExpiry }} day(s)",
        "<p>Hi {{ customerName }},</p><p>Your {{ planName }} policy <b>{{ policyNumber }}</b> expires on "
        "{{ endDate | date }}. Renew now to stay covered.</p>",
        "Policy {{ policyNumber }} expires {{ endDate | date }}. Renew to stay covered.",
    ),
    "PAYMENT_SUCCEEDED": (
        "Payment received",
        "<p>Hi {{ customerName }},</p><p>We received your payment of {{ amount | money }} "
        "on {{ paidAt | date }}. Thank you!</p>",
        "Payment of {{ amount | money }} received. Thank you!",
    ),
    "PAYMENT_FAILED": (
        "Payment failed",
        "<p>Hi {{ customerName }},</p><p>Your payment of {{ amount | money }} failed ({{ failureReason }}). "
        "Please try again.</p>",
        "Payment of {{ amount | money }} failed ({{ failureReason }}). Please retry.",
    ),
    "REFUND_PROCESSED": (
        "Refund processed",
        "<p>Hi {{ customerName }},</p><p>A refund of {{ amount | money }} has been processed.</p>",
        "Refund of {{ amount | money }} processed.",
    ),
    "CLAIM_FILED": (
        "Claim {{ claimNumber }} received",
        "<p>Hi {{ customerName }},</p><p>We received claim <b>{{ claimNumber }}</b> for "
        "{{ claimedAmount | money }}. We will keep you updated.</p>",
        "Claim {{ claimNumber }} for {{ claimedAmount | money }} received.",
    ),
    "CLAIM_STATUS_CHANGED": (
        "Claim {{ claimNumber }} is now {{ toStatus }}",
        "<p>Hi {{ customerName }},</p><p>Your claim <b>{{ claimNumber }}</b> moved from {{ fromStatus }} to "
        "<b>{{ toStatus }}</b>."
        "{% if approvedAmount %} Approved amount: {{ approvedAmount | money }}.{% endif %}"
        "{% if reason %} Note: {{ reason }}{% endif %}</p>",
        "Claim {{ claimNumber }}: {{ toStatus }}.",
    ),
}

_U = "00000000-0000-4000-8000-000000000000"
SAMPLE: dict[str, dict[str, Any]] = {
    "POLICY_PURCHASED": {
        "policyId": _U,
        "customerId": _U,
        "agentId": None,
        "quoteId": _U,
        "productType": "HEALTH",
        "planId": _U,
        "planName": "Silver",
        "sumInsured": 50_000_000,
        "premiumAmount": 1_076_569,
        "currency": "INR",
        "paymentDueBy": "2026-06-16T10:00:00Z",
    },
    "POLICY_ISSUED": {
        "policyId": _U,
        "policyNumber": "POL-HEALTH-2026-000001",
        "customerId": _U,
        "productType": "HEALTH",
        "planName": "Silver",
        "sumInsured": 50_000_000,
        "premiumAmount": 1_076_569,
        "startDate": "2026-06-15",
        "endDate": "2027-06-14",
        "documentUrl": "/policies/x/document",
        "previousPolicyId": None,
    },
    "POLICY_CANCELLED": {
        "policyId": _U,
        "policyNumber": "POL-HEALTH-2026-000001",
        "customerId": _U,
        "previousStatus": "ACTIVE",
        "reason": "CUSTOMER_REQUEST",
        "refundAmount": 781_618,
        "cancelledBy": _U,
    },
    "RENEWAL_REMINDER": {
        "policyId": _U,
        "policyNumber": "POL-HEALTH-2026-000001",
        "customerId": _U,
        "planName": "Silver",
        "endDate": "2027-06-14",
        "daysUntilExpiry": 7,
    },
    "PAYMENT_SUCCEEDED": {
        "paymentId": _U,
        "policyId": _U,
        "customerId": _U,
        "amount": 1_076_569,
        "currency": "INR",
        "method": "CARD",
        "gatewayRef": "mock_1",
        "paidAt": "2026-06-15T10:00:00Z",
    },
    "PAYMENT_FAILED": {
        "paymentId": _U,
        "policyId": _U,
        "customerId": _U,
        "amount": 1_076_569,
        "currency": "INR",
        "failureReason": "CARD_DECLINED",
        "attemptNumber": 1,
    },
    "REFUND_PROCESSED": {
        "refundId": _U,
        "paymentId": _U,
        "policyId": _U,
        "customerId": _U,
        "amount": 781_618,
        "currency": "INR",
        "reason": "cancellation",
    },
    "CLAIM_FILED": {
        "claimId": _U,
        "claimNumber": "CLM-2026-000001",
        "policyId": _U,
        "customerId": _U,
        "claimedAmount": 2_500_000,
        "incidentDate": "2026-07-01",
    },
    "CLAIM_STATUS_CHANGED": {
        "claimId": _U,
        "claimNumber": "CLM-2026-000001",
        "policyId": _U,
        "customerId": _U,
        "fromStatus": "SUBMITTED",
        "toStatus": "APPROVED",
        "approvedAmount": 2_000_000,
        "reason": None,
    },
}


def sample_context(code: str) -> dict[str, Any]:
    return {**SAMPLE[code], "customerName": "Asha Rao"}
