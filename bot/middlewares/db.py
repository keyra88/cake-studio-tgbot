"""Middleware that injects an async database session into every handler."""

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker


class DbSessionMiddleware(BaseMiddleware):
    """Create a new AsyncSession per incoming update and commit only on writes."""

    def __init__(self, session_factory: async_sessionmaker) -> None:
        super().__init__()
        self.session_factory = session_factory

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event_obj: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        async with self.session_factory() as session:
            state = {"writes": False}
            sync_sess = session.sync_session

            def _mark_flush(sess, flush_context, instances) -> None:
                if sess.new or sess.dirty or sess.deleted:
                    state["writes"] = True

            def _mark_execute(execute_state) -> None:
                if not execute_state.is_select:
                    state["writes"] = True

            event.listen(sync_sess, "before_flush", _mark_flush)
            event.listen(sync_sess, "do_orm_execute", _mark_execute)

            data["session"] = session
            try:
                result = await handler(event_obj, data)
                has_writes = (
                    state["writes"]
                    or bool(session.new or session.dirty or session.deleted)
                )
                if session.in_transaction():
                    if has_writes:
                        await session.commit()
                    else:
                        await session.rollback()
                return result
            except Exception:
                if session.in_transaction():
                    await session.rollback()
                raise
            finally:
                event.remove(sync_sess, "before_flush", _mark_flush)
                event.remove(sync_sess, "do_orm_execute", _mark_execute)
