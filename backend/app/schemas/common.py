import re
import unicodedata
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    create_model,
    model_validator,
)
from pydantic.fields import FieldInfo

RFC3339 = r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$"
MAX_MONEY = 100_000_000_000


def normalize_text(value: Any, *, multiline: bool = False) -> Any:
    if isinstance(value, str):
        allowed = "\n\t" if multiline else ""
        if any(
            unicodedata.category(char) in {"Cc", "Cs"} and char not in allowed for char in value
        ):
            raise ValueError("invalid text character")
        return value.strip()
    return value


def normalize_multiline(value: Any) -> Any:
    return normalize_text(value, multiline=True)


def parse_timestamp(value: Any) -> Any:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or re.fullmatch(RFC3339, value, re.ASCII) is None:
        raise ValueError("RFC3339 timestamp with offset required")
    return value


def to_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError("timestamp outside UTC datetime range") from None


Text = Annotated[str, BeforeValidator(normalize_text)]
Multiline = Annotated[str, BeforeValidator(normalize_multiline)]
Timestamp = Annotated[AwareDatetime, BeforeValidator(parse_timestamp), AfterValidator(to_utc)]
Positive = Annotated[StrictInt, Field(ge=1)]
Count = Annotated[StrictInt, Field(ge=0)]
Quantity = Annotated[StrictInt, Field(ge=1, le=10_000)]
Money = Annotated[StrictInt, Field(ge=0, le=MAX_MONEY)]
Price = Annotated[StrictInt, Field(ge=1, le=MAX_MONEY)]
Minutes = Annotated[StrictInt, Field(ge=0, le=360)]
Watts = Annotated[StrictInt, Field(ge=0, le=1_000_000)]
Boolean = StrictBool


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class EntityMeta(DTO):
    id: UUID
    created_at: Timestamp
    updated_at: Timestamp
    version: Positive


class Page[T](DTO):
    items: list[T]
    total: Count
    limit: Annotated[StrictInt, Field(ge=1, le=100)]
    offset: Annotated[StrictInt, Field(ge=0, le=10_000)]


class Role(StrEnum):
    CUSTOMER = "customer"
    SELLER = "seller"


class Category(StrEnum):
    VENUE = "venue"
    AV = "av"
    FURNITURE = "furniture"
    CATERING = "catering"


class OfferKind(StrEnum):
    PRODUCT = "product"
    SERVICE = "service"


class ListingStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class InquiryItemStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class InquiryStatus(StrEnum):
    PENDING = "pending"
    PARTIAL = "partial"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class NonEmptyPatch(DTO):
    model_config = ConfigDict(json_schema_extra={"minProperties": 1})

    @model_validator(mode="before")
    @classmethod
    def require_changes(cls, value: Any) -> Any:
        if isinstance(value, dict) and not value:
            raise ValueError("PATCH requires at least one field")
        return value


def patch_model(name: str, source: type[DTO]) -> type[NonEmptyPatch]:
    # The factory denotes omission. Explicit null still validates against the write field.
    fields: dict[str, Any] = {}
    for key, field in source.model_fields.items():
        attributes = field.asdict()["attributes"]
        attributes.pop("default", None)
        attributes["default_factory"] = lambda: None
        fields[key] = (field.rebuild_annotation(), FieldInfo(**attributes))
    return create_model(name, __base__=NonEmptyPatch, __module__=source.__module__, **fields)


def require_unique[T](values: list[T]) -> list[T]:
    if len(set(values)) != len(values):
        raise ValueError("duplicate values")
    return values
