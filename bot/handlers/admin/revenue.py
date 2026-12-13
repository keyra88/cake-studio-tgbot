"""Admin handlers for calculating completed-order revenue and detailed breakdowns."""

import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Optional

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.keyboards.admin import (
    AdminMenuCB,
    AdminRevenueCB,
    admin_back_kb,
    admin_revenue_menu_kb,
    admin_revenue_result_kb,
)
from bot.services.order_service import (
    DetailedRevenueReport,
    get_completed_revenue_breakdown,
    get_completed_revenue_stats,
)
from bot.states.admin_states import RevenuePeriodStates
from bot.utils.formatting import format_amount, format_qty, h
from bot.utils.telegram import safe_edit_or_send
from bot.utils.time import STUDIO_TZ, now_studio, studio_naive_to_utc

router = Router()

_DATE_RANGE_SEP_RE = re.compile(r"\s*[-–—]\s*")
_PERIOD_RANGE_KEY_RE = re.compile(r"^(\d{8})-(\d{8})$")
_MAX_REPORT_PAGE_CHARS = 3200


def _day_start_local(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _format_share_pct(part: Decimal, total: Decimal) -> str:
    if total <= 0:
        return "0.0%"
    pct = (part * Decimal("100") / total).quantize(Decimal("0.1"))
    return f"{pct:.1f}%"


def _resolve_period_key(
    period_key: str,
) -> Optional[tuple[Optional[datetime], Optional[datetime], str]]:
    now = now_studio()
    today_start = _day_start_local(now)
    tomorrow_start = today_start + timedelta(days=1)

    if period_key == "today":
        return (
            studio_naive_to_utc(today_start),
            studio_naive_to_utc(tomorrow_start),
            f"Сегодня ({today_start.strftime('%d.%m.%Y')})",
        )
    if period_key == "yesterday":
        yest_start = today_start - timedelta(days=1)
        return (
            studio_naive_to_utc(yest_start),
            studio_naive_to_utc(today_start),
            f"Вчера ({yest_start.strftime('%d.%m.%Y')})",
        )
    if period_key == "week":
        week_start = today_start - timedelta(days=6)
        return (
            studio_naive_to_utc(week_start),
            studio_naive_to_utc(tomorrow_start),
            f"Последние 7 дней ({week_start.strftime('%d.%m.%Y')} – "
            f"{today_start.strftime('%d.%m.%Y')})",
        )
    if period_key == "month":
        month_start = today_start.replace(day=1)
        return (
            studio_naive_to_utc(month_start),
            studio_naive_to_utc(tomorrow_start),
            f"Текущий месяц ({month_start.strftime('%d.%m.%Y')} – "
            f"{today_start.strftime('%d.%m.%Y')})",
        )
    if period_key == "all":
        return None, None, "За всё время"

    match = _PERIOD_RANGE_KEY_RE.match(period_key or "")
    if not match:
        return None
    try:
        start_d = datetime.strptime(match.group(1), "%Y%m%d")
        end_d = datetime.strptime(match.group(2), "%Y%m%d")
    except ValueError:
        return None
    if end_d < start_d:
        return None

    start_local = start_d.replace(tzinfo=STUDIO_TZ)
    end_local = end_d.replace(tzinfo=STUDIO_TZ) + timedelta(days=1)
    label = (
        start_d.strftime("%d.%m.%Y")
        if start_d == end_d
        else f"{start_d.strftime('%d.%m.%Y')} – {end_d.strftime('%d.%m.%Y')}"
    )
    return (
        studio_naive_to_utc(start_local),
        studio_naive_to_utc(end_local),
        label,
    )


def _format_revenue_report(
    period_label: str,
    orders_count: int,
    total_revenue: Decimal,
) -> str:
    lines = [
        "💰 <b>Отчёт по выручке</b>",
        "",
        f"📅 Период: <b>{period_label}</b>",
        "📌 Учтены только завершённые заказы (по дате создания, МСК)",
        "",
        f"🎉 Завершённых заказов: <b>{orders_count}</b>",
        f"💵 Выручка: <b>{format_amount(total_revenue)}₽</b>",
    ]
    if orders_count > 0:
        avg = (total_revenue / orders_count).quantize(Decimal("0.01"))
        lines.append(f"🧾 Средний чек: <b>{format_amount(avg)}₽</b>")
    return "\n".join(lines)


def _build_detailed_report_pages(
    period_label: str,
    report: DetailedRevenueReport,
) -> list[str]:
    header = (
        "📊 <b>Подробный отчёт по выручке</b>\n\n"
        f"📅 Период: <b>{period_label}</b>\n"
        "📌 Учтены только завершённые заказы\n"
        f"🎉 Завершённых заказов: <b>{report.orders_count}</b>\n"
        f"💵 Общая выручка: <b>{format_amount(report.total_revenue)}₽</b>"
    )
    if not report.categories:
        return [
            f"{header}\n\n"
            "За выбранный период нет завершённых заказов с позициями."
        ]

    pages: list[str] = []
    current_blocks: list[str] = [header]
    current_len = len(header)

    def _flush_page() -> None:
        nonlocal current_blocks, current_len
        if len(current_blocks) > 1:
            pages.append("\n\n".join(current_blocks))
            current_blocks = [header]
            current_len = len(header)

    for cat in report.categories:
        cat_pct = _format_share_pct(cat.revenue, report.total_revenue)
        cat_header = (
            f"📂 <b>{h(cat.category_name)}</b> — "
            f"{format_qty(cat.quantity)} • "
            f"<b>{format_amount(cat.revenue)}₽</b> "
            f"(<b>{cat_pct}</b>)"
        )
        item_lines = [
            f"  • {h(item.name)} — {format_qty(item.quantity)} "
            f"({item.orders_count} зак.) • "
            f"{format_amount(item.revenue)}₽ "
            f"({_format_share_pct(item.revenue, report.total_revenue)})"
            for item in cat.items
        ]
        cat_block = "\n".join([cat_header, *item_lines])

        if current_len + 2 + len(cat_block) <= _MAX_REPORT_PAGE_CHARS:
            current_blocks.append(cat_block)
            current_len += 2 + len(cat_block)
            continue

        _flush_page()
        if len(header) + 2 + len(cat_block) <= _MAX_REPORT_PAGE_CHARS:
            current_blocks.append(cat_block)
            current_len += 2 + len(cat_block)
            continue

        # Single category exceeds one page: split its item lines safely
        cont_header = f"📂 <b>{h(cat.category_name)}</b> (продолжение)"
        chunk_lines: list[str] = [cat_header]
        chunk_len = len(header) + 2 + len(cat_header)
        for line in item_lines:
            if chunk_len + 1 + len(line) > _MAX_REPORT_PAGE_CHARS and len(chunk_lines) > 1:
                pages.append("\n\n".join([header, "\n".join(chunk_lines)]))
                chunk_lines = [cont_header, line]
                chunk_len = len(header) + 2 + len(cont_header) + 1 + len(line)
            else:
                chunk_lines.append(line)
                chunk_len += 1 + len(line)
        if chunk_lines:
            chunk_block = "\n".join(chunk_lines)
            current_blocks.append(chunk_block)
            current_len += 2 + len(chunk_block)

    _flush_page()
    if len(pages) > 1:
        total_pages = len(pages)
        pages = [
            f"{p}\n\n<i>Страница {idx + 1} из {total_pages}</i>"
            for idx, p in enumerate(pages)
        ]
    return pages or [header]


@router.callback_query(AdminMenuCB.filter(F.action == "revenue"))
async def admin_revenue_menu(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        "💰 <b>Выручка</b>\n\n"
        "Выберите период (учитываются только завершённые заказы):",
        reply_markup=admin_revenue_menu_kb(),
    )
    await callback.answer()


@router.callback_query(AdminRevenueCB.filter(F.action.in_({"preset", "summary"})))
async def admin_revenue_summary(
    callback: CallbackQuery,
    callback_data: AdminRevenueCB,
    session: AsyncSession,
) -> None:
    resolved = _resolve_period_key(callback_data.period)
    if resolved is None:
        await callback.answer("Неизвестный период", show_alert=True)
        return

    start_utc, end_utc, label = resolved
    count, total = await get_completed_revenue_stats(
        session, start_utc=start_utc, end_utc=end_utc,
    )
    await safe_edit_or_send(
        callback.message,
        _format_revenue_report(label, count, total),
        reply_markup=admin_revenue_result_kb(callback_data.period),
        edit=True,
    )
    await callback.answer()


@router.callback_query(AdminRevenueCB.filter(F.action == "detail"))
async def admin_revenue_detail(
    callback: CallbackQuery,
    callback_data: AdminRevenueCB,
    session: AsyncSession,
) -> None:
    resolved = _resolve_period_key(callback_data.period)
    if resolved is None:
        await callback.answer("Неизвестный период", show_alert=True)
        return

    start_utc, end_utc, label = resolved
    report = await get_completed_revenue_breakdown(
        session, start_utc=start_utc, end_utc=end_utc,
    )
    pages = _build_detailed_report_pages(label, report)
    page = max(0, min(callback_data.page, len(pages) - 1))

    await safe_edit_or_send(
        callback.message,
        pages[page],
        reply_markup=admin_revenue_result_kb(
            callback_data.period,
            is_detailed=True,
            page=page,
            has_prev=page > 0,
            has_next=page < len(pages) - 1,
        ),
        edit=True,
    )
    await callback.answer()


@router.callback_query(AdminRevenueCB.filter(F.action == "custom"))
async def admin_revenue_custom_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    back_cb = AdminMenuCB(action="revenue").pack()
    await state.set_state(RevenuePeriodStates.enter_period)
    await callback.message.edit_text(
        "🗓 <b>Выручка за период</b>\n\n"
        "Введите период (МСК) в одном из форматов:\n"
        "• <code>ДД.ММ.ГГГГ - ДД.ММ.ГГГГ</code> "
        "(например: <code>01.12.2026 - 13.12.2026</code>)\n"
        "• <code>ДД.ММ.ГГГГ</code> — за один день",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(RevenuePeriodStates.enter_period, StateTextFilter())
async def admin_revenue_custom_calc(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    back_cb = AdminMenuCB(action="revenue").pack()
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Отменено.", reply_markup=admin_back_kb(back_cb))
        return

    raw = (message.text or "").strip()
    parts = [p.strip() for p in _DATE_RANGE_SEP_RE.split(raw) if p.strip()]
    if len(parts) not in (1, 2):
        await message.answer(
            "⚠️ Неверный формат. Введите <code>ДД.ММ.ГГГГ - ДД.ММ.ГГГГ</code> "
            "или одну дату <code>ДД.ММ.ГГГГ</code>:",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    try:
        start_d = datetime.strptime(parts[0], "%d.%m.%Y")
        end_d = datetime.strptime(parts[-1], "%d.%m.%Y")
    except ValueError:
        await message.answer(
            "⚠️ Неверная дата. Используйте формат <code>ДД.ММ.ГГГГ</code>:",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    if end_d < start_d:
        await message.answer(
            "⚠️ Дата окончания не может быть раньше даты начала. Попробуйте снова:",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    start_local = start_d.replace(tzinfo=STUDIO_TZ)
    end_local = end_d.replace(tzinfo=STUDIO_TZ) + timedelta(days=1)

    count, total = await get_completed_revenue_stats(
        session,
        start_utc=studio_naive_to_utc(start_local),
        end_utc=studio_naive_to_utc(end_local),
    )
    await state.clear()

    if start_d == end_d:
        label = start_d.strftime("%d.%m.%Y")
    else:
        label = f"{start_d.strftime('%d.%m.%Y')} – {end_d.strftime('%d.%m.%Y')}"

    period_key = f"{start_d.strftime('%Y%m%d')}-{end_d.strftime('%Y%m%d')}"
    await message.answer(
        _format_revenue_report(label, count, total),
        reply_markup=admin_revenue_result_kb(period_key),
    )
