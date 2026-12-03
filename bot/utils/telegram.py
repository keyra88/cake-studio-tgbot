"""Resilient helpers for sending, editing, and deleting Telegram messages."""

import asyncio
import logging
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)


async def safe_delete_message(message: Optional[Message]) -> bool:
    """Delete a message safely, logging unexpected Telegram API errors."""
    if message is None:
        return False
    try:
        await message.delete()
        return True
    except TelegramBadRequest as exc:
        logger.debug(
            "Skipped deleting message %s in chat %s: %s",
            message.message_id,
            message.chat.id,
            exc,
        )
        return False
    except TelegramAPIError as exc:
        logger.warning(
            "Failed to delete message %s in chat %s: %s",
            message.message_id,
            message.chat.id,
            exc,
        )
        return False


async def safe_edit_or_send(
    message: Message,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    *,
    edit: bool = True,
) -> Message:
    """Edit message text safely, falling back to delete + answer for media/stale messages."""
    if not edit:
        return await message.answer(text, reply_markup=reply_markup)

    has_non_text_media = any(
        (message.photo, message.video, message.document, message.animation)
    )
    if has_non_text_media:
        await safe_delete_message(message)
        return await message.answer(text, reply_markup=reply_markup)

    try:
        edited = await message.edit_text(text, reply_markup=reply_markup)
        return edited if isinstance(edited, Message) else message
    except TelegramBadRequest as exc:
        err = str(exc).lower()
        if "message is not modified" in err:
            logger.debug(
                "Message %s in chat %s unchanged; skipping edit",
                message.message_id,
                message.chat.id,
            )
            return message
        if any(
            phrase in err
            for phrase in (
                "there is no text in the message to edit",
                "message can't be edited",
                "message to edit not found",
            )
        ):
            await safe_delete_message(message)
            return await message.answer(text, reply_markup=reply_markup)
        logger.warning(
            "TelegramBadRequest editing message %s in chat %s: %s",
            message.message_id,
            message.chat.id,
            exc,
        )
        return await message.answer(text, reply_markup=reply_markup)
    except TelegramAPIError as exc:
        logger.warning(
            "Failed to edit message %s in chat %s: %s",
            message.message_id,
            message.chat.id,
            exc,
        )
        return message


async def safe_edit_reply_markup(
    message: Message,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> bool:
    """Update inline keyboard safely, suppressing benign not-modified errors."""
    try:
        await message.edit_reply_markup(reply_markup=reply_markup)
        return True
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            logger.debug(
                "Reply markup unchanged on message %s in chat %s",
                message.message_id,
                message.chat.id,
            )
            return False
        logger.warning(
            "TelegramBadRequest updating markup on message %s in chat %s: %s",
            message.message_id,
            message.chat.id,
            exc,
        )
        return False
    except TelegramAPIError as exc:
        logger.warning(
            "Failed to update markup on message %s in chat %s: %s",
            message.message_id,
            message.chat.id,
            exc,
        )
        return False


async def safe_send_message(
    bot: Bot,
    chat_id: int,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    *,
    context: str = "",
) -> bool:
    """Send a message with FloodWait retry and structured error logging."""
    ctx = f" ({context})" if context else ""
    try:
        await bot.send_message(chat_id, text, reply_markup=reply_markup)
        return True
    except TelegramRetryAfter as exc:
        await asyncio.sleep(exc.retry_after)
        try:
            await bot.send_message(chat_id, text, reply_markup=reply_markup)
            return True
        except TelegramAPIError as retry_exc:
            logger.warning(
                "Failed to send message%s to user %d after retry: %s",
                ctx,
                chat_id,
                retry_exc,
            )
            return False
    except TelegramForbiddenError:
        logger.info(
            "Cannot deliver message%s to user %d: bot blocked or chat unavailable",
            ctx,
            chat_id,
        )
        return False
    except TelegramAPIError as exc:
        logger.warning(
            "Failed to send message%s to user %d: %s",
            ctx,
            chat_id,
            exc,
        )
        return False


CAPTION_LIMIT = 1024


async def send_photo_card(
    message: Message,
    photo: str,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Message:
    """Send a photo card, falling back to photo + text message if caption > 1024."""
    if len(text) <= CAPTION_LIMIT:
        return await message.answer_photo(
            photo=photo, caption=text, reply_markup=reply_markup,
        )
    await message.answer_photo(photo=photo)
    return await message.answer(text, reply_markup=reply_markup)
