"""Centralised customer-facing copy built from application settings."""

from typing import Optional

from bot.config import settings
from bot.database.models import Order, OrderStatus
from bot.utils.formatting import h


def pickup_address_html() -> str:
    """Return an HTML link to the studio pickup address."""
    return (
        f'<a href="{h(settings.STUDIO_MAP_URL)}">'
        f"{h(settings.STUDIO_ADDRESS)}</a>"
    )


def help_text() -> str:
    """Return the /help message text."""
    return (
        f"🍰 <b>Помощь - {h(settings.STUDIO_NAME)}</b>\n\n"
        "▫️ <b>Витрина дня</b> - посмотрите десерты, "
        "которые готовы к выдаче сегодня\n"
        "▫️ <b>Корзина</b> - добавьте десерты и оформите заказ\n"
        "▫️ <b>Мои заказы</b> - проверьте статус ваших бронирований\n"
        "▫️ <b>Уведомления</b> - подписка на поступления, анонсы и другие новости от студии\n"
        "▫️ <b>Профиль</b> - ваше имя и телефон для заказов\n"
        "▫️ <b>О нас</b> - адрес, время работы и контакты\n\n"
        "Чтобы забронировать десерты, перейдите в «Витрина дня», "
        "выберите понравившиеся, добавьте в корзину и оформите заказ.\n\n"
        f"По любым вопросам обращайтесь к менеджеру - {h(settings.MANAGER_HANDLE)}"
    )


def about_text() -> str:
    """Return the 'О нас' message text."""
    return (
        f"🏠 <b>{h(settings.STUDIO_NAME)}</b>\n\n"
        f"📍 <b>Адрес студии:</b> {pickup_address_html()}.\n\n"
        f"🕐 <b>Время работы:</b> {h(settings.WORKING_HOURS_TEXT)}\n\n"
        f"📞 <b>Телефон:</b> {h(settings.STUDIO_PHONE)}\n\n"
        "🍰  Ежедневно готовим торты, бенто-торты, десерты, пирожные на заказ и наличие.\n\n"
        "➡️ <b>Самовывоз:</b> по адресу студии\n"
        f"💬 <b>Менеджер:</b> {h(settings.MANAGER_HANDLE)}\n\n"
        "Спасибо, что выбираете «ЛЕТИ»! 🌸"
    )


def order_status_message(status: OrderStatus, order: Order) -> Optional[str]:
    """Return the customer notification text for an order status change."""
    if status == OrderStatus.APPROVED:
        return (
            f"✅ Ваш заказ <b>#{order.id}</b> подтвержден!\n"
            f"🕐 Ждём вас для самовывоза: {h(order.pickup_time)}\n"
            f"📍 Адрес: {pickup_address_html()}"
        )
    if status == OrderStatus.DECLINED:
        return (
            f"😔 К сожалению, заказ <b>#{order.id}</b> отклонён.\n"
            f"Свяжитесь с менеджером для уточнения: {h(settings.MANAGER_HANDLE)}"
        )
    if status == OrderStatus.COMPLETED:
        return (
            f"🎉 Заказ <b>#{order.id}</b> завершён!\n"
            "Спасибо, что выбираете «ЛЕТИ»! 🌸"
        )
    if status == OrderStatus.CANCELLED:
        return (
            f"🚫 Заказ <b>#{order.id}</b> отменён.\n"
            f"Если у вас есть вопросы - {h(settings.MANAGER_HANDLE)}"
        )
    return None
