from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.db.models.availability import AvailabilityIntervalRow
from app.repositories.scoping import page_rows, require_one
from app.schemas.catalog import AvailabilityWrite
from app.schemas.filters import Pagination


class AvailabilityRepository[Row: AvailabilityIntervalRow]:
    def __init__(
        self, session: AsyncSession, model: type[Row], parent_id: InstrumentedAttribute[UUID]
    ) -> None:
        self.session = session
        self.model = model
        self.parent_id = parent_id

    def scoped(self, listing_id: UUID) -> Select[tuple[Row]]:
        return select(self.model).where(self.parent_id == listing_id)

    async def page(self, listing_id: UUID, query: Pagination) -> tuple[Sequence[Row], int]:
        return await page_rows(
            self.session,
            self.scoped(listing_id),
            query,
            stable_order=(self.model.starts_at, self.model.id),
        )

    def add(self, listing_id: UUID, body: AvailabilityWrite) -> Row:
        row = self.model(**{self.parent_id.key: listing_id}, **body.model_dump())
        self.session.add(row)
        return row

    async def get(self, listing_id: UUID, interval_id: UUID) -> Row:
        return await require_one(
            self.session, self.scoped(listing_id).where(self.model.id == interval_id)
        )

    async def delete(self, row: Row) -> None:
        await self.session.delete(row)
