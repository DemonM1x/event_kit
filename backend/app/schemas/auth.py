import json
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from email_validator import validate_email
from pydantic import AfterValidator, BeforeValidator, EmailStr, Field, StrictInt

from app.recommendation_engine.types import EventFormat, EventType, RequirementCode
from app.schemas.common import (
    DTO,
    Category,
    EntityMeta,
    Multiline,
    Role,
    Text,
    Timestamp,
    normalize_text,
    patch_model,
    require_unique,
)


def lowercase_email(value: Any) -> Any:
    value = normalize_text(value)
    if isinstance(value, str) and ("<" in value or ">" in value):
        raise ValueError("plain email address required")
    return value.lower() if isinstance(value, str) else value


_EMAIL_TLDS: frozenset[str] = frozenset(
    json.loads(Path(__file__).with_name("email_tlds.json").read_text(encoding="utf-8"))
)


def check_registration_email(value: str) -> str:
    # EmailStr has already validated syntax; do not make a network request.
    domain = validate_email(value, check_deliverability=False).ascii_domain
    if domain.rsplit(".", 1)[-1].lower() not in _EMAIL_TLDS:
        raise ValueError("Проверьте доменную зону электронной почты")
    return value


def check_password(value: str) -> str:
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        raise ValueError("control characters")
    if len(value.encode("utf-8")) > 512:
        raise ValueError("password byte limit")
    return value


Email = Annotated[EmailStr, BeforeValidator(lowercase_email), Field(max_length=254)]
Password = Annotated[str, Field(min_length=8, max_length=128), AfterValidator(check_password)]
LoginPassword = Annotated[str, Field(min_length=1, max_length=128), AfterValidator(check_password)]
Name = Annotated[Text, Field(min_length=2, max_length=100)]
Phone = Annotated[Text, Field(max_length=32, pattern=r"^\+[1-9][0-9]{1,14}$")]
CityIDs = Annotated[
    list[UUID],
    Field(min_length=1, max_length=20, json_schema_extra={"uniqueItems": True}),
    AfterValidator(require_unique),
]


class RegisterRequest(DTO):
    name: Name
    email: Annotated[Email, AfterValidator(check_registration_email)]
    password: Password
    role: Role


class LoginRequest(DTO):
    email: Email
    password: LoginPassword


class UserRead(DTO):
    id: UUID
    name: Name
    email: Email
    role: Role
    created_at: Timestamp


class UserPatch(DTO):
    name: Name
    model_config = {"json_schema_extra": {"minProperties": 1}}


class AuthResponse(DTO):
    access_token: str
    token_type: Literal["bearer"]
    expires_in: Annotated[StrictInt, Field(ge=1, le=900)]
    user: UserRead


class CsrfRead(DTO):
    csrf_token: str


class CityRead(DTO):
    id: UUID
    name: Text
    timezone: Text


class ReferenceRead(DTO):
    cities: list[CityRead]
    event_types: list[EventType]
    event_formats: list[EventFormat]
    categories: list[Category]
    requirement_codes: list[RequirementCode]
    allowed_formats: dict[EventType, list[EventFormat]]
    currency: Literal["RUB"]


class CompanyWrite(DTO):
    name: Annotated[Text, Field(min_length=2, max_length=160)]
    description: Annotated[Multiline, Field(max_length=3000)]
    contact_email: Email
    contact_phone: Phone | None = None
    city_ids: CityIDs


CompanyPatch = patch_model("CompanyPatch", CompanyWrite)


class CompanyRead(EntityMeta, CompanyWrite):
    contact_phone: Phone | None


class PublicCompanyRead(DTO):
    id: UUID
    name: Annotated[Text, Field(min_length=2, max_length=160)]
    description: Annotated[Multiline, Field(max_length=3000)]
    city_ids: CityIDs
