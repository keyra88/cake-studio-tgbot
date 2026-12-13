from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from bot.database.models import Order, OrderStatus, PickupSlot
from bot.keyboards.admin.callbacks import AdminOrderCB, AdminRevenueCB, AdminStockCB
from bot.keyboards.cart_kb import CartCB, QtyPickCB, qty_picker_kb
from bot.keyboards.customer_kb import BookingCB, DessertCB, MyOrderCB
from bot.keyboards.notification_kb import AdminNotifyCB, NotifySubCB
from bot.services import order_service
from bot.services.slot_service import compute_slot_pickup_at, parse_time_slot_input
from bot.utils.formatting import format_order_item_line, format_price_html, h
from bot.utils.time import STUDIO_TZ
from bot.utils.validation import clean_text, parse_price, parse_qty, validate_name, validate_phone


@pytest.mark.parametrize("value, expected", [
    (" 19,5 ", Decimal("19.50")), ("0.01", Decimal("0.01")),
    ("1000000", Decimal("1000000.00")), ("0", None), ("-1", None),
    ("1000000.01", None), ("NaN", None), ("Infinity", None), ("1e9999", None),
    ("1 000", None), (None, None),
])
def test_price_validation(value, expected):
    assert parse_price(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("+7 (999) 123-45-67", "+79991234567"), ("8 999 123 45 67", "89991234567"),
    ("1234567890", "1234567890"), ("+123456789012345", "+123456789012345"),
    ("123456789", None), ("+1234567890123456", None), ("+7 999 abc 4567", None), (None, None),
])
def test_phone_validation(value, expected):
    assert validate_phone(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("0", 0), (" 10000 ", 10_000), ("-1", None), ("10001", None), ("1.5", None), (None, None),
])
def test_quantity_validation(value, expected):
    assert parse_qty(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("  Анна   Мария ", "Анна Мария"), ("", None), ("A", None),
    ("x" * 100, "x" * 100), ("x" * 101, None),
])
def test_name_validation(value, expected):
    assert validate_name(value) == expected


def test_text_limits_and_telegram_html_escaping():
    assert clean_text("  x  ", max_len=1) == "x"
    assert clean_text("   ", max_len=1) is None
    assert clean_text("xx", max_len=1) is None
    assert h(None) == ""
    assert h("<&>") == "&lt;&amp;&gt;"
    assert format_price_html(Decimal(100), Decimal(80)) == "<s>100₽</s>\u00a0<b>80₽</b>"
    assert format_price_html(Decimal(100), Decimal(100)) == "<b>100₽</b>"
    line = format_order_item_line("Торт & крем", 3, Decimal("10.50"), "Категория <a>")
    assert "Категория &lt;a&gt;: Торт &amp; крем" in line
    assert "<b>31.5₽</b>" in line


@pytest.mark.parametrize("value, expected", [
    ("9:00", ("09:00", None)), ("09:00—13:30", ("09:00", "13:30")),
    (" 23:58 - 23:59 ", ("23:58", "23:59")),
])
def test_pickup_slot_parsing(value, expected):
    assert parse_time_slot_input(value) == expected


@pytest.mark.parametrize("value", ["09:00–09:00", "12:00–10:00", "24:00", "09:60", "9", "09:00–24:00"])
def test_pickup_slot_rejects_bad_times(value):
    with pytest.raises(ValueError):
        parse_time_slot_input(value)


def test_pickup_uses_studio_date_when_utc_is_still_yesterday():
    reference = datetime(2030, 3, 5, 22, tzinfo=timezone.utc)
    slot = PickupSlot(day_offset=1, start_time="09:30")
    assert compute_slot_pickup_at(slot, reference_now=reference) == datetime(
        2030, 3, 7, 6, 30, tzinfo=timezone.utc,
    )


@pytest.mark.parametrize("remaining, expected", [
    (timedelta(hours=2, seconds=1), True),
    (timedelta(hours=2), False),
    (timedelta(hours=2, seconds=-1), False),
])
def test_customer_cancellation_cutoff_is_strict(monkeypatch, remaining, expected):
    now = datetime(2030, 3, 6, 10, tzinfo=STUDIO_TZ)
    monkeypatch.setattr(order_service, "now_studio", lambda: now)
    order = Order(status=OrderStatus.APPROVED, pickup_at=now + remaining)
    assert order_service.can_cancel_order(order) is expected


@pytest.mark.parametrize("status, pickup_slot, pickup_time, expected", [
    (OrderStatus.APPROVED, "today_morning", "", False),
    (OrderStatus.APPROVED, "tomorrow_morning", "", True),
    (OrderStatus.PENDING_APPROVAL, "custom", "06.03.2030 18:00", True),
    (OrderStatus.PENDING_APPROVAL, "custom", "После обеда", False),
    (OrderStatus.COMPLETED, "tomorrow_morning", "", False),
    (OrderStatus.CANCELLED, "tomorrow_morning", "", False),
    (OrderStatus.DECLINED, "tomorrow_morning", "", False),
])
def test_cancellation_of_legacy_records_without_pickup_timestamp(
    monkeypatch, status, pickup_slot, pickup_time, expected,
):
    now = datetime(2030, 3, 6, 10, tzinfo=STUDIO_TZ)
    monkeypatch.setattr(order_service, "now_studio", lambda: now)
    order = Order(status=status, pickup_time=pickup_time, pickup_slot=pickup_slot, created_at=now)
    assert order_service.can_cancel_order(order) is expected


@pytest.mark.parametrize("callback", [
    BookingCB(action="time_slot", value="custom"),
    AdminOrderCB(action="by_status", status="PENDING_APPROVAL", page=99999999),
    AdminRevenueCB(action="detail", period="20300101-20300131", page=99999999),
    AdminStockCB(action="cancel_schedule_visible", page=99999999),
    DessertCB(action="add_to_cart", id=2147483647, cat_id=2147483647, page=99999999),
    CartCB(action="edit_qty", dessert_id=2147483647),
    MyOrderCB(action="cancel", id=2147483647),
])
def test_callback_roundtrip_and_telegram_byte_limit(callback):
    payload = callback.pack()
    assert 1 <= len(payload.encode("utf-8")) <= 64
    assert type(callback).unpack(payload) == callback


@pytest.mark.parametrize("payload, callback", [
    ("bk:confirm:", BookingCB(action="confirm")),
    ("nsub:info:", NotifySubCB(action="info")),
    ("aor:search:0:0:", AdminOrderCB(action="search")),
    ("anot:create:0:", AdminNotifyCB(action="create")),
    ("arev:custom::0", AdminRevenueCB(action="custom")),
])
def test_callbacks_with_empty_fields_keep_working_on_existing_keyboards(payload, callback):
    assert callback.pack() == payload
    assert type(callback).unpack(payload) == callback


def test_quantity_keyboard_pagination_and_zero_button():
    def keypad(maximum, page):
        return qty_picker_kb(maximum, "back", "stock", page=page, include_zero=True).inline_keyboard

    def options(rows):
        return [QtyPickCB.unpack(btn.callback_data)
                for row in rows for btn in row if btn.callback_data.startswith("qp:")]

    first = keypad(23, 0)
    assert [option.qty for option in options(first) if option.action == "pick"] == [
        *range(1, 11), 0,
    ]
    assert [button.text for button in first[3]] == ["10"]
    assert [option.page for option in options(first) if option.action == "page"] == [1]

    last = keypad(23, 99)
    assert [option.qty for option in options(last) if option.action == "pick"] == [21, 22, 23]
    assert [option.page for option in options(last) if option.action == "page"] == [1]
    assert [option.qty for option in options(keypad(0, 0))] == [0]
