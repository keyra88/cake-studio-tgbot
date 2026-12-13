from decimal import Decimal

from sqlalchemy import select

from bot.database.models import Category, Dessert, Stock, User


async def add_dessert(
    session, *, name="Торт <Лети>", category=None, stock=5,
    price="350.00", discount="300.00", photo=None,
):
    if category is None:
        category = Category(name="Десерты")
        session.add(category)
        await session.flush()
    dessert = Dessert(
        category_id=category.id, name=name, price=Decimal(price),
        discount_price=Decimal(discount) if discount is not None else None,
        photo_file_id=photo,
    )
    session.add(dessert)
    await session.flush()
    session.add(Stock(dessert_id=dessert.id, quantity=stock))
    return dessert


async def add_customer(session, user_id, *, phone=None):
    user = User(id=user_id, full_name="Покупатель", phone_number=phone)
    session.add(user)
    await session.flush()
    return user


async def stock_quantity(session, dessert_id):
    return await session.scalar(select(Stock.quantity).where(Stock.dessert_id == dessert_id))
