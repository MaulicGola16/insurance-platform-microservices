"""Pure rules: state machine, dates, policy number, pro-rata refund, renewal window."""

from datetime import date, timedelta

import pytest

from app.core.errors import AppError
from app.services import rules


@pytest.mark.parametrize(
    ("current", "target", "ok"),
    [
        ("PENDING_PAYMENT", "ACTIVE", True),
        ("PENDING_PAYMENT", "CANCELLED", True),
        ("PENDING_PAYMENT", "EXPIRED", False),
        ("ACTIVE", "CANCELLED", True),
        ("ACTIVE", "EXPIRED", True),
        ("ACTIVE", "PENDING_PAYMENT", False),
        ("EXPIRED", "ACTIVE", False),
        ("EXPIRED", "CANCELLED", False),
        ("CANCELLED", "ACTIVE", False),
    ],
)
def test_state_machine(current, target, ok):
    assert rules.can_transition(current, target) is ok
    if not ok:
        with pytest.raises(AppError) as e:
            rules.require_transition(current, target)
        assert (e.value.status, e.value.code) == (409, "INVALID_STATE")


@pytest.mark.parametrize(
    ("start", "months", "end"),
    [
        (date(2026, 6, 15), 12, date(2027, 6, 14)),
        (date(2026, 1, 1), 12, date(2026, 12, 31)),
        (date(2026, 1, 31), 1, date(2026, 2, 27)),  # 31 Jan + 1 month → 28 Feb, minus 1 day
        (date(2027, 3, 1), 24, date(2029, 2, 28)),
        (date(2026, 6, 15), 36, date(2029, 6, 14)),
    ],
)
def test_end_date(start, months, end):
    assert rules.end_date(start, months) == end


def test_add_months_clamps_leap_year():
    assert rules.add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)


def test_renewal_start():
    assert rules.renewal_start(date(2026, 6, 1), date(2026, 6, 14)) == date(2026, 6, 15)
    assert rules.renewal_start(date(2026, 6, 20), date(2026, 6, 14)) == date(2026, 6, 20)


def test_policy_number_format():
    assert rules.policy_number("HEALTH", 2026, 123) == "POL-HEALTH-2026-000123"
    with pytest.raises(ValueError):
        rules.policy_number("HEALTH", 2026, 1_000_000)


def test_ac5_pro_rata_refund_day_100_of_365():
    start = date(2026, 1, 1)
    end = date(2026, 12, 31)
    day_100 = start + timedelta(days=99)
    assert rules.pro_rata_refund(1_076_569, start, end, day_100) == 781_618


@pytest.mark.parametrize(
    ("offset_days", "expected"),
    [
        (0, 1_076_569 * 364 // 365),  # day 1
        (364, 0),  # last day: nothing unused
        (400, 0),  # grace period
        (-10, 1_076_569),  # renewal not started yet: full refund
    ],
)
def test_pro_rata_edges(offset_days, expected):
    start, end = date(2026, 1, 1), date(2026, 12, 31)
    assert rules.pro_rata_refund(1_076_569, start, end, start + timedelta(days=offset_days)) == expected


@pytest.mark.parametrize(
    ("days_from_end", "ok"),
    [(-31, False), (-30, True), (0, True), (15, True), (16, False)],
)
def test_renewal_window(days_from_end, ok):
    end = date(2026, 12, 31)
    assert rules.in_renewal_window(end, end + timedelta(days=days_from_end), 15) is ok
