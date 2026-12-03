"""Redis-backed shopping cart for customers."""

import json
from decimal import Decimal
from typing import Optional

from redis.asyncio import Redis

CART_KEY_PREFIX = "cart:"
CART_TTL = 86400


class CartService:
    """Manage a per-user shopping cart stored in Redis."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    def _key(self, user_id: int) -> str:
        return f"{CART_KEY_PREFIX}{user_id}"

    async def add_item(
        self,
        user_id: int,
        dessert_id: int,
        quantity: int,
        name: str,
        price: str,
        original_price: Optional[str] = None,
        category_name: Optional[str] = None,
    ) -> None:
        """Add or update an item in the cart."""
        key = self._key(user_id)
        cart = await self._load(key)

        for item in cart:
            if item["dessert_id"] == dessert_id:
                item["quantity"] += quantity
                item["name"] = name
                item["price"] = price
                item["original_price"] = original_price
                item["category_name"] = category_name
                break
        else:
            cart.append({
                "dessert_id": dessert_id,
                "quantity": quantity,
                "name": name,
                "price": price,
                "original_price": original_price,
                "category_name": category_name,
            })

        await self._save(key, cart)

    async def sync_items(
        self,
        user_id: int,
        updates: dict[int, dict],
    ) -> list[dict]:
        """Synchronize item names and prices in the cart from DB data."""
        key = self._key(user_id)
        cart = await self._load(key)
        if not cart:
            return []

        changed = False
        for item in cart:
            info = updates.get(item["dessert_id"])
            if info:
                for field in ("name", "price", "original_price", "category_name"):
                    if item.get(field) != info.get(field):
                        item[field] = info.get(field)
                        changed = True
        if changed:
            await self._save(key, cart)
        return cart

    async def update_item_quantity(
        self, user_id: int, dessert_id: int, quantity: int,
    ) -> None:
        """Set an exact quantity for an item in the cart (or remove if <= 0)."""
        if quantity <= 0:
            await self.remove_item(user_id, dessert_id)
            return

        key = self._key(user_id)
        cart = await self._load(key)
        for item in cart:
            if item["dessert_id"] == dessert_id:
                item["quantity"] = quantity
                break
        await self._save(key, cart)

    async def remove_item(self, user_id: int, dessert_id: int) -> None:
        """Remove an item from the cart."""
        key = self._key(user_id)
        cart = await self._load(key)
        cart = [item for item in cart if item["dessert_id"] != dessert_id]
        await self._save(key, cart)

    async def get_cart(self, user_id: int) -> list[dict]:
        """Return all items in the user's cart."""
        return await self._load(self._key(user_id))

    async def clear_cart(self, user_id: int) -> None:
        """Remove all items from the cart."""
        await self._redis.delete(self._key(user_id))

    async def get_total(self, user_id: int) -> Decimal:
        """Calculate the total price of all items in the cart."""
        cart = await self.get_cart(user_id)
        total = Decimal("0.00")
        for item in cart:
            total += Decimal(item["price"]) * item["quantity"]
        return total

    async def _load(self, key: str) -> list[dict]:
        raw = await self._redis.get(key)
        if raw is None:
            return []
        return json.loads(raw)

    async def _save(self, key: str, cart: list[dict]) -> None:
        await self._redis.set(key, json.dumps(cart, ensure_ascii=False), ex=CART_TTL)
