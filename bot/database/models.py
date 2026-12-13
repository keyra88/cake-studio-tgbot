"""SQLAlchemy 2.0 ORM models for the Cake Studio bot."""

import enum
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    inspect,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from bot.database.base import Base


class UserRole(str, enum.Enum):
    CUSTOMER = "CUSTOMER"
    ADMIN = "ADMIN"
    SUPER_ADMIN = "SUPER_ADMIN"


class OrderStatus(str, enum.Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    DECLINED = "DECLINED"


class NotificationType(str, enum.Enum):
    ARRIVALS = "ARRIVALS"
    ANNOUNCEMENTS = "ANNOUNCEMENTS"
    STOCK = "STOCK"


class NotificationStatus(str, enum.Enum):
    SCHEDULED = "SCHEDULED"
    SENDING = "SENDING"
    SENT = "SENT"
    CANCELLED = "CANCELLED"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False,
    )
    username: Mapped[Optional[str]] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(255))
    phone_number: Mapped[Optional[str]] = mapped_column(String(50))
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role"), default=UserRole.CUSTOMER,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
    )

    orders: Mapped[list["Order"]] = relationship(
        back_populates="user", lazy="raise",
    )


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    sort_order: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0",
    )

    desserts: Mapped[list["Dessert"]] = relationship(
        back_populates="category", lazy="raise",
    )


class Dessert(Base):
    __tablename__ = "desserts"
    __table_args__ = (
        CheckConstraint("price > 0", name="dessert_price_positive"),
        CheckConstraint(
            "discount_price IS NULL OR (discount_price > 0 AND discount_price < price)",
            name="dessert_discount_price_valid",
        ),
        Index("ix_desserts_category_id", "category_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    discount_price: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(10, 2), nullable=True,
    )
    photo_file_id: Mapped[Optional[str]] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
    )

    category: Mapped["Category"] = relationship(
        back_populates="desserts", lazy="raise",
    )
    stock: Mapped[Optional["Stock"]] = relationship(
        back_populates="dessert", uselist=False, lazy="raise",
    )

    @property
    def has_discount(self) -> bool:
        return (
            self.discount_price is not None
            and self.discount_price > 0
            and self.discount_price < self.price
        )

    @property
    def effective_price(self) -> Decimal:
        if self.has_discount:
            assert self.discount_price is not None
            return self.discount_price
        return self.price


class Stock(Base):
    __tablename__ = "stock"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="stock_quantity_non_negative"),
        CheckConstraint("quantity <= 100000", name="stock_quantity_max"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    dessert_id: Mapped[int] = mapped_column(
        ForeignKey("desserts.id", ondelete="CASCADE"), unique=True,
    )
    quantity: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    dessert: Mapped["Dessert"] = relationship(
        back_populates="stock", lazy="raise",
    )


class StockReservation(Base):
    __tablename__ = "stock_reservations"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "dessert_id",
            name="uq_user_dessert_reservation",
        ),
        CheckConstraint("quantity > 0", name="reservation_quantity_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"),
    )
    dessert_id: Mapped[int] = mapped_column(
        ForeignKey("desserts.id", ondelete="CASCADE"),
    )
    quantity: Mapped[int] = mapped_column()
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
    )

    dessert: Mapped["Dessert"] = relationship(lazy="raise")


class PickupSlot(Base):
    __tablename__ = "pickup_slots"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    day_offset: Mapped[int] = mapped_column(default=0)
    start_time: Mapped[str] = mapped_column(String(5))
    end_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true",
    )

    @property
    def day_label(self) -> str:
        labels = {0: "Сегодня", 1: "Завтра", 2: "Послезавтра"}
        return labels.get(self.day_offset, f"+{self.day_offset} дн.")

    @property
    def display_label(self) -> str:
        if self.end_time:
            return f"{self.day_label} {self.start_time} – {self.end_time}"
        return f"{self.day_label} {self.start_time}"


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_user_created", "user_id", text("created_at DESC")),
        Index("ix_orders_status_created", "status", text("created_at DESC")),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus, name="order_status"),
        default=OrderStatus.PENDING_APPROVAL,
    )
    customer_name: Mapped[str] = mapped_column(String(255))
    customer_phone: Mapped[str] = mapped_column(String(50))
    pickup_time: Mapped[str] = mapped_column(String(255))
    pickup_slot: Mapped[Optional[str]] = mapped_column(String(50))
    pickup_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    comment: Mapped[Optional[str]] = mapped_column(Text)
    total_price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
    )

    user: Mapped["User"] = relationship(
        back_populates="orders", lazy="raise",
    )
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order",
        lazy="raise",
        cascade="all, delete-orphan",
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="order_item_quantity_positive"),
        Index("ix_order_items_order_id", "order_id"),
        Index("ix_order_items_dessert_id", "dessert_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"),
    )
    dessert_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("desserts.id", ondelete="SET NULL"), nullable=True,
    )
    dessert_name: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True,
    )
    quantity: Mapped[int] = mapped_column()
    price_per_item: Mapped[Decimal] = mapped_column(Numeric(10, 2))

    order: Mapped["Order"] = relationship(
        back_populates="items", lazy="raise",
    )
    dessert: Mapped[Optional["Dessert"]] = relationship(lazy="raise")

    @property
    def display_name(self) -> str:
        if "dessert" not in inspect(self).unloaded and self.dessert is not None:
            return self.dessert.name
        return self.dessert_name or "Удалённый десерт"


class NotificationSubscription(Base):
    __tablename__ = "notification_subscriptions"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "notification_type",
            name="uq_user_notification_type",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"),
    )
    notification_type: Mapped[NotificationType] = mapped_column(
        Enum(NotificationType, name="notification_type"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
    )

    user: Mapped["User"] = relationship(lazy="raise")


class StoreSettings(Base):
    __tablename__ = "store_settings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    stock_visible: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true",
    )
    stock_visible_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    showcase_list_mode: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index(
            "ix_notifications_scheduled_due",
            "scheduled_at",
            postgresql_where=text("status = 'SCHEDULED'"),
            sqlite_where=text("status = 'SCHEDULED'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    notification_type: Mapped[NotificationType] = mapped_column(
        Enum(NotificationType, name="notification_type"),
    )
    text: Mapped[str] = mapped_column(Text)
    photo_file_id: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True,
    )
    is_html: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="false",
    )
    status: Mapped[NotificationStatus] = mapped_column(
        Enum(NotificationStatus, name="notification_status"),
        default=NotificationStatus.SCHEDULED,
    )
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    sent_count: Mapped[int] = mapped_column(default=0)
    created_by: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
    )
