from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.catalog import OfferWrite, VenueWrite
from app.scripts.export_contract_fixtures import offer_write, venue_write


@pytest.mark.parametrize(
    ("schema", "example", "bounds"),
    [
        (
            VenueWrite,
            venue_write,
            {
                "capacity": (1, 10000),
                "price_minor": (1, 100000000000),
                "power_watts": (0, 1000000),
                "setup_buffer_minutes": (0, 360),
                "teardown_buffer_minutes": (0, 360),
            },
        ),
        (
            OfferWrite,
            offer_write,
            {
                "quantity_available": (1, 10000),
                "price_minor": (1, 100000000000),
                "power_watts": (0, 1000000),
                "delivery_minor": (0, 100000000000),
                "setup_minutes": (0, 360),
                "teardown_minutes": (0, 360),
            },
        ),
    ],
)
def test_listing_integer_bounds(schema, example, bounds):
    for field, (minimum, maximum) in bounds.items():
        for value in (minimum, maximum):
            assert getattr(schema.model_validate(example | {field: value}), field) == value
        for value in (minimum - 1, maximum + 1, str(minimum), float(minimum), True, None):
            with pytest.raises(ValidationError):
                schema.model_validate(example | {field: value})


@pytest.mark.parametrize(
    "changes",
    [
        {"formats": []},
        {"formats": ["talks", "talks"]},
        {"formats": ["TALKS"]},
        {"included_items": [{"code": "wifi", "quantity": 0}]},
        {"included_items": [{"code": "wifi", "quantity": 10001}]},
        {"included_items": [{"code": "wifi", "quantity": "1"}]},
        {"included_items": [{"code": "wifi", "quantity": 1}] * 2},
        {"external_catering_allowed": 1},
        {"price_unit": "item"},
    ],
)
def test_invalid_venue_combinations(changes):
    with pytest.raises(ValidationError):
        VenueWrite.model_validate(venue_write | changes)


def service_offer(category, code, unit):
    return offer_write | {
        "kind": "service",
        "category": category,
        "price_unit": unit,
        "provides": [{"code": code, "quantity": 1}],
    }


CATERING = service_offer("catering", "catering", "person")
VIDEO = service_offer("av", "video_recording", "hour")


@pytest.mark.parametrize(
    "offer",
    [
        offer_write,
        service_offer("av", "projector", "flat"),
        service_offer("furniture", "tables", "day"),
        service_offer("furniture", "chairs", "item") | {"kind": "product"},
        CATERING,
        VIDEO,
    ],
)
def test_valid_offer_combinations(offer):
    assert OfferWrite.model_validate(offer).price_unit == offer["price_unit"]


@pytest.mark.parametrize(
    "offer",
    [
        offer_write | {"city_ids": []},
        offer_write | {"city_ids": offer_write["city_ids"] * 2},
        offer_write | {"city_ids": [str(uuid4()) for _ in range(21)]},
        offer_write | {"category": "venue"},
        offer_write | {"category": "furniture"},
        offer_write | {"price_unit": "person"},
        offer_write | {"provides": []},
        offer_write | {"provides": offer_write["provides"] * 2},
        offer_write | {"provides": [{"code": "wifi", "quantity": 1}]},
        VIDEO | {"provides": VIDEO["provides"] + offer_write["provides"]},
        VIDEO | {"kind": "product"},
        VIDEO | {"price_unit": "day"},
        CATERING | {"kind": "product"},
        CATERING | {"price_unit": "flat"},
        CATERING | {"provides": [{"code": "catering", "quantity": 2}]},
    ],
)
def test_invalid_offer_combinations(offer):
    with pytest.raises(ValidationError):
        OfferWrite.model_validate(offer)
