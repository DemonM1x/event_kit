from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.catalog import Listing
from app.repositories.scoping import owned, page_rows, require_one
from app.schemas.filters import ListingFilters


class ListingRepository[Row: Listing]:
    def __init__(self, session: AsyncSession, model: type[Row]) -> None:
        self.session = session
        self.model = model

    def scoped(self, company_id: UUID) -> Select[tuple[Row]]:
        return owned(select(self.model), self.model.company_id, company_id)

    async def get(self, company_id: UUID, listing_id: UUID, *, lock: bool = False) -> Row:
        statement = self.scoped(company_id).where(self.model.id == listing_id)
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await require_one(self.session, statement)

    async def page(self, company_id: UUID, filters: ListingFilters) -> tuple[Sequence[Row], int]:
        statement = self.scoped(company_id)
        if filters.status is not None:
            statement = statement.where(self.model.status == filters.status)
        return await page_rows(
            self.session,
            statement,
            filters,
            stable_order=(self.model.created_at.desc(), self.model.id),
        )
