from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.errors import AppError
from app.db.models.base import Base
from app.schemas.common import Page
from app.schemas.filters import Pagination


def owned[T: Base](
    statement: Select[tuple[T]], owner_column: InstrumentedAttribute[UUID], owner_id: UUID
) -> Select[tuple[T]]:
    return statement.where(owner_column == owner_id)


async def require_one[T: Base](session: AsyncSession, statement: Select[tuple[T]]) -> T:
    row = (await session.scalars(statement)).unique().one_or_none()
    if row is None:
        raise AppError(404)
    return row


class Versioned(Base):
    __abstract__ = True
    id: InstrumentedAttribute[UUID]
    version: InstrumentedAttribute[int]


async def compare_and_set[T: Versioned](
    session: AsyncSession,
    model: type[T],
    row_id: UUID,
    owner_column: InstrumentedAttribute[UUID],
    owner_id: UUID,
    expected_version: int,
    changes: Mapping[InstrumentedAttribute[Any], Any],
) -> T:
    statement = (
        update(model)
        .where(model.id == row_id, owner_column == owner_id, model.version == expected_version)
        .values(dict(changes) | {model.version: model.version + 1})
        .returning(model)
        .execution_options(populate_existing=True)
    )
    updated = (await session.scalars(statement)).one_or_none()
    if updated is not None:
        return updated
    await require_one(
        session, owned(select(model).where(model.id == row_id), owner_column, owner_id)
    )
    raise AppError(409, "VERSION_CONFLICT")


async def page_rows[T: Base](
    session: AsyncSession,
    statement: Select[tuple[T]],
    pagination: Pagination,
    *,
    stable_order: Sequence[Any],
) -> tuple[Sequence[T], int]:
    total = await session.scalar(
        select(func.count()).select_from(statement.order_by(None).subquery())
    )
    selected = (
        statement.order_by(None)
        .order_by(*stable_order)
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return (await session.scalars(selected)).unique().all(), total or 0


def make_page[T](items: list[T], total: int, pagination: Pagination) -> Page[T]:
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)
