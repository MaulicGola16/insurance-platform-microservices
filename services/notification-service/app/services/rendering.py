"""Sandboxed Jinja2 rendering (BR-6, BR-7) and display formatting (BR-9)."""

from datetime import date, datetime, timedelta, timezone
from typing import Any

from jinja2 import StrictUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment

from app.core import errors

IST = timezone(timedelta(hours=5, minutes=30))


def money(paise: Any) -> str:
    """₹ with Indian digit grouping: 107656900 → ₹10,76,569.00."""
    p = int(paise)
    sign = "-" if p < 0 else ""
    rupees, rem = divmod(abs(p), 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join([*groups, tail])
    return f"{sign}₹{s}.{rem:02d}"


def fmt_date(value: Any) -> str:
    """DD MMM YYYY; datetimes are shown in IST."""
    if isinstance(value, str):
        value = (
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            if "T" in value
            else date.fromisoformat(value)
        )
    if isinstance(value, datetime):
        value = value.astimezone(IST).date() if value.tzinfo else value.date()
    return value.strftime("%d %b %Y")


def _env(autoescape: bool) -> SandboxedEnvironment:
    env = SandboxedEnvironment(undefined=StrictUndefined, autoescape=autoescape)
    env.filters["money"] = money
    env.filters["date"] = fmt_date
    return env


_HTML = _env(True)
_TEXT = _env(False)


def render(source: str, context: dict[str, Any], *, html: bool) -> str:
    return (_HTML if html else _TEXT).from_string(source).render(context)


def validate(source: str, sample: dict[str, Any], *, html: bool) -> None:
    """BR-7: compile and trial-render with the template's allowed variables; any error → INVALID_TEMPLATE."""
    try:
        render(source, sample, html=html)
    except (TemplateError, Exception) as e:  # SecurityError, UndefinedError, TypeError from sandbox misuse
        raise errors.invalid_template(f"Template does not render: {type(e).__name__}") from e
