"""Formatting helpers for prices and category titles."""

import html
from decimal import Decimal
from typing import Optional

NBSP = "\u00A0"


def h(value: Optional[object]) -> str:
    """Escape dynamic text for safe Telegram HTML rendering."""
    if value is None:
        return ""
    return html.escape(str(value), quote=False)


def format_amount(amount: Decimal) -> str:
    """Format a Decimal amount without redundant trailing zeros."""
    if amount == amount.to_integral_value():
        return str(int(amount))
    return f"{amount:.2f}".rstrip("0").rstrip(".")


def format_qty(quantity: int) -> str:
    """Format a piece count with a non-breaking space so it never wraps."""
    return f"{quantity}{NBSP}шт."


def format_price_html(
    price: Decimal,
    discount_price: Optional[Decimal] = None,
) -> str:
    """Format price with HTML strikethrough when a discount is active."""
    if discount_price is not None and 0 < discount_price < price:
        return (
            f"<s>{format_amount(price)}₽</s>"
            f"{NBSP}<b>{format_amount(discount_price)}₽</b>"
        )
    return f"<b>{format_amount(price)}₽</b>"


def format_order_item_line(
    name: str,
    quantity: int,
    unit_price: Decimal,
    category_name: Optional[str] = None,
    original_unit_price: Optional[Decimal] = None,
) -> str:
    """Format an order item showing category type, unit price x quantity, and line total."""
    type_prefix = f"{h(category_name)}: " if category_name else ""
    if original_unit_price is not None and 0 < unit_price < original_unit_price:
        unit_str = format_price_html(original_unit_price, unit_price)
    else:
        unit_str = f"{format_amount(unit_price)}₽"
    line_total = format_amount(unit_price * quantity)
    return (
        f"  • {type_prefix}{h(name)} — "
        f"{unit_str}{NBSP}×{NBSP}{quantity}{NBSP}={NBSP}<b>{line_total}₽</b>"
    )
