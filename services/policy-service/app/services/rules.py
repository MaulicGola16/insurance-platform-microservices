"""Pure business rules (BR-5, BR-6, BR-7, BR-10, BR-11). No I/O."""

import calendar
from datetime import date, timedelta

from app.core import errors

# BR-5: the only legal transitions
TRANSITIONS: dict[str, frozenset[str]] = {
    "PENDING_PAYMENT": frozenset({"ACTIVE", "CANCELLED"}),
    "ACTIVE": frozenset({"CANCELLED", "EXPIRED"}),
    "EXPIRED": frozenset(),
    "CANCELLED": frozenset(),
}


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS[current]


def require_transition(current: str, target: str) -> None:
    if not can_transition(current, target):
        raise errors.invalid_state(f"Cannot move a policy from {current} to {target}")


def add_months(d: date, months: int) -> date:
    """Calendar month arithmetic, clamping to the last day of the month (31 Jan + 1 month → 28/29 Feb)."""
    month_index = d.month - 1 + months
    year, month = d.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def end_date(start: date, term_months: int) -> date:
    """BR-6: endDate = startDate + termMonths - 1 day."""
    return add_months(start, term_months) - timedelta(days=1)


def renewal_start(today: date, previous_end: date) -> date:
    """BR-6: a renewal starts the day after the previous term ends, or today if that is later."""
    return max(today, previous_end + timedelta(days=1))


def policy_number(product_type: str, year: int, sequence: int) -> str:
    """BR-7: POL-<TYPE>-<YYYY>-<NNNNNN>."""
    if not 1 <= sequence <= 999_999:
        raise ValueError(f"policy number sequence out of range: {sequence}")
    return f"POL-{product_type}-{year:04d}-{sequence:06d}"


def pro_rata_refund(premium: int, start: date, end: date, today: date) -> int:
    """BR-11: floor(premium x unusedDays / termDays); 0 once the term is over (grace period)."""
    if today > end:
        return 0
    term_days = (end - start).days + 1
    used_days = min(max((today - start).days + 1, 0), term_days)
    return premium * (term_days - used_days) // term_days


def in_renewal_window(end: date, today: date, grace_days: int) -> bool:
    """BR-10: endDate - 30 days <= today <= endDate + graceDays."""
    return end - timedelta(days=30) <= today <= end + timedelta(days=grace_days)
