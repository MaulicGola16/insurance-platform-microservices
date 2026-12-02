"""PostgreSQL model for `catalog_db` (ADR-0004). Plans are rows; list fields and the rule are JSONB."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class ProductRow(Base):
    __tablename__ = "products"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    plans: Mapped[list["PlanRow"]] = relationship(
        back_populates="product", order_by="PlanRow.position", lazy="selectin", cascade="all, delete-orphan"
    )

    # BR-13: optimistic concurrency — a stale UPDATE raises StaleDataError → 409
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        CheckConstraint("type IN ('HEALTH','MOTOR','LIFE')", name="ck_products_type"),
        Index("ix_products_type_active", "type", "active"),
    )


class PlanRow(Base):
    __tablename__ = "plans"

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    coverage: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    exclusions: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    sum_insured_options: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    term_options_months: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    add_ons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    premium_rule: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    product: Mapped[ProductRow] = relationship(back_populates="plans")
