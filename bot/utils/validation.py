"""Input validation and normalization helpers."""

import re
from decimal import Decimal, InvalidOperation
from typing import Optional

_PHONE_ALLOWED_RE = re.compile(r"^[\d\s()+-]+$")

MAX_PRICE = Decimal("1000000.00")


def validate_name(raw: Optional[str], *, min_len: int = 2, max_len: int = 100) -> Optional[str]:
    """Normalize and validate a person, category, or dessert name."""
    cleaned = " ".join((raw or "").split())
    if len(cleaned) < min_len or len(cleaned) > max_len:
        return None
    return cleaned


def validate_phone(raw: Optional[str]) -> Optional[str]:
    """Validate and normalize a human-entered phone number (10 to 15 digits)."""
    cleaned = " ".join((raw or "").split())
    if not cleaned or not _PHONE_ALLOWED_RE.match(cleaned):
        return None
    digits = re.sub(r"\D", "", cleaned)
    if not (10 <= len(digits) <= 15):
        return None
    normalized = f"+{digits}" if cleaned.startswith("+") else digits
    if len(normalized) > 20:
        return None
    return normalized


def parse_price(raw: Optional[str]) -> Optional[Decimal]:
    """Parse and bound a monetary price to [0.01, MAX_PRICE] with 2 decimal places."""
    if raw is None:
        return None
    try:
        value = Decimal(raw.strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    try:
        value = value.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    if Decimal("0.01") <= value <= MAX_PRICE:
        return value
    return None


def parse_qty(
    raw: Optional[str],
    *,
    lo: int = 0,
    hi: int = 10_000,
) -> Optional[int]:
    """Parse an integer quantity within [lo, hi]."""
    if raw is None:
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    if lo <= value <= hi:
        return value
    return None


def clean_text(raw: Optional[str], *, max_len: int) -> Optional[str]:
    """Strip whitespace and enforce a maximum length."""
    cleaned = (raw or "").strip()
    if not cleaned or len(cleaned) > max_len:
        return None
    return cleaned
