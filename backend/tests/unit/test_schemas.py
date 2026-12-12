import pytest
from pydantic import ValidationError

from app.schemas.auth import CompanyPatch, RegisterRequest
from app.schemas.catalog import OfferWrite
from app.schemas.events import EventPatch, EventWrite
from app.scripts.export_contract_fixtures import event_write, offer_write


def test_normalization_and_password_is_preserved():
    model = RegisterRequest.model_validate(
        {
            "name": "  Мария Пример  ",
            "email": " MAIL@Example.com ",
            "password": "  demo-password  ",
            "role": "customer",
        }
    )
    assert model.name == "Мария Пример"
    assert model.email == "mail@example.com"
    assert model.password == "  demo-password  "


def test_patch_omission_is_distinct_from_null():
    assert CompanyPatch.model_validate({"contact_phone": None}).model_dump(exclude_unset=True) == {
        "contact_phone": None,
    }
    assert EventPatch.model_validate({"guests_count": 1}).model_dump(exclude_unset=True) == {
        "guests_count": 1,
    }
    for patch in ({}, {"title": None}, {"version": 1}, {"requirements": None}):
        with pytest.raises(ValidationError):
            EventPatch.model_validate(patch)


@pytest.mark.parametrize(
    "changes",
    [
        {"guests_count": True},
        {"guests_count": "10"},
        {"guests_count": 1.0},
        {"budget_minor": 100000000001},
        {"starts_at": 1805094000},
        {"starts_at": "2027-03-15T10:00:00"},
        {"duration_minutes": 61},
        {"format": "party"},
        {"requirements": [{"code": "wifi", "priority": "required", "quantity": 3}]},
        {"requirements": event_write["requirements"] * 2},
        {"title": "test\x00"},
    ],
)
def test_strict_event(changes):
    with pytest.raises(ValidationError):
        EventWrite.model_validate(event_write | changes)


def test_rfc3339_converted_to_utc():
    payload = event_write | {"starts_at": "2027-03-15T10:00:00+03:00"}
    assert (
        EventWrite.model_validate(payload).model_dump(mode="json")["starts_at"]
        == event_write["starts_at"]
    )


def test_offer_coverage_units():
    invalid = offer_write | {"provides": [{"code": "video_recording", "quantity": 1}]}
    with pytest.raises(ValidationError):
        OfferWrite.model_validate(invalid)
    OfferWrite.model_validate(invalid | {"kind": "service", "price_unit": "hour"})
