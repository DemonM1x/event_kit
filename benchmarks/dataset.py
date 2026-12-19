"""Synthetic, reproducible inputs shared by HTTP seed and engine benchmarks."""

import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
SIZES = {"mvp": (15, 75), "large": (150, 750)}
MVP_CITY = "10000000-0000-4000-8000-000000000001"


def event(city, start, *, no_match=False):
    return {
        "title": "Benchmark conference",
        "city_id": city,
        "event_type": "conference",
        "format": "talks",
        "starts_at": start,
        "duration_minutes": 480,
        "guests_count": 70,
        "budget_minor": 1 if no_match else 25_000_000,
        "requirements": [
            {"code": "video_recording", "priority": "required"},
            {"code": "catering", "priority": "required"},
        ],
    }


def venues(city, count):
    for index in range(count):
        yield {
            "title": f"Benchmark hall {index + 1}",
            "description": "Synthetic benchmark venue",
            "city_id": city,
            "address": f"Benchmark address {index + 1}",
            "capacity": 120 + index % 20 if index < 19 else 40 + index % 10,
            "price_minor": 8_000_000 + 25_000 * index,
            "price_unit": "day",
            "formats": ["talks", "workshop"],
            "included_items": [
                {"code": code, "quantity": quantity}
                for code, quantity in (
                    ("chairs", 100),
                    ("wifi", 1),
                    ("projector", 1),
                    ("screen", 1),
                    ("microphone", 2),
                    ("sound_system", 1),
                )
            ],
            "power_watts": 10_000,
            "external_catering_allowed": True,
            "setup_buffer_minutes": 60,
            "teardown_buffer_minutes": 60,
        }


def offers(city, count):
    for index in range(count):
        unrelated = index >= 75
        video = index % 2 == 0 and not unrelated
        service = "lighting" if unrelated else "video" if video else "catering"
        av = video or unrelated
        yield {
            "title": f"Benchmark {service} {index + 1}",
            "description": "Synthetic benchmark offer",
            "kind": "service",
            "category": "av" if av else "catering",
            "city_ids": [city],
            "price_minor": (240_000 if video else 60_000) + 10 * index,
            "price_unit": "hour" if av else "person",
            "quantity_available": 10 if av else 100,
            "provides": [
                {"code": "video_recording" if video else service, "quantity": 1}
            ],
            "power_watts": 100 if av else 0,
            "delivery_minor": 0,
            "setup_minutes": 30,
            "teardown_minutes": 30,
        }


def identifier(name):
    return str(uuid5(NAMESPACE_URL, f"eventkit-benchmark/{name}"))


def engine_fixture(case):
    size = "large" if case == "heavy" else "mvp"
    venue_count, offer_count = SIZES[size]
    start = "2030-03-15T07:00:00Z"
    availability = [
        {
            "starts_at": "2030-03-15T05:00:00Z",
            "ends_at": "2030-03-15T18:00:00Z",
            "status": "available",
        }
    ]
    company = identifier("seller")
    return {
        "schema_version": 1,
        "case": case,
        "event": event(MVP_CITY, start, no_match=case == "no-match")
        | {"id": identifier("event")},
        "venues": [
            body
            | {
                "id": identifier(f"venue/{index}"),
                "company_id": company,
                "status": "published",
                "availability_intervals": availability,
            }
            for index, body in enumerate(venues(MVP_CITY, venue_count))
        ],
        "offers": [
            body
            | {
                "id": identifier(f"offer/{index}"),
                "company_id": company,
                "status": "published",
                "availability_intervals": availability,
            }
            for index, body in enumerate(offers(MVP_CITY, offer_count))
        ],
        "selected_venue_id": identifier("venue/0") if case == "selected" else None,
        "max_bundles": 3,
        "engine_config": json.loads(
            (ROOT / "config/recommendation.json").read_text(encoding="utf-8")
        ),
        "rules_config": json.loads(
            (ROOT / "config/requirement_rules.v1.json").read_text(encoding="utf-8")
        ),
    }
