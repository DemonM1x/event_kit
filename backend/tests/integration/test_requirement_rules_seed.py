from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.models.recommendation import RequirementRuleRecord
from app.db.requirement_rules_seed import (
    RequirementRulesConflictError,
    load_requirement_rules,
    load_rules_config_from_path,
    seed_requirement_rules,
)
from app.recommendation_engine.config import Rule, RulesConfig
from app.recommendation_engine.types import Priority, RequirementCode

ROOT = Path(__file__).resolve().parents[3]
RULES_V1_PATH = ROOT / "config" / "requirement_rules.v1.json"


@pytest.mark.asyncio
async def test_requirement_rules_seed_idempotent_and_conflict_on_changed_content(migration_dsn):
    rules_config = load_rules_config_from_path(RULES_V1_PATH)
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM requirement_rules"))
            await seed_requirement_rules(connection, rules_config)
            await seed_requirement_rules(connection, rules_config)

            count = (
                await connection.execute(select(func.count()).select_from(RequirementRuleRecord))
            ).scalar_one()
            assert count == len(rules_config.rules)

            loaded = await load_requirement_rules(connection, rules_config.version)
            assert len(loaded) == len(rules_config.rules)

        modified_rules = list(rules_config.rules)
        first = modified_rules[0]
        modified_rules[0] = Rule(
            event_type=first.event_type,
            format=first.format,
            code=first.code,
            formula=first.formula,
            base_quantity=first.base_quantity,
            priority=Priority.OPTIONAL,
            reason_code=first.reason_code,
            explanation=first.explanation,
        )
        conflicting_config = RulesConfig(
            version=rules_config.version,
            defaults=rules_config.defaults,
            rules=tuple(modified_rules),
        )

        with pytest.raises(RequirementRulesConflictError):
            async with engine.begin() as connection:
                await seed_requirement_rules(connection, conflicting_config)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_requirement_rules_db_constraints_enforce_unique_nulls_and_formula(migration_dsn):
    engine = create_async_engine(migration_dsn, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM requirement_rules WHERE ruleset_version = 99")
            )
            await connection.execute(
                RequirementRuleRecord.__table__.insert(),
                {
                    "id": uuid4(),
                    "ruleset_version": 99,
                    "event_type": None,
                    "format": None,
                    "code": RequirementCode.CHAIRS.value,
                    "priority": Priority.REQUIRED.value,
                    "formula": "guests",
                    "base_quantity": None,
                    "divisor": None,
                    "reason_code": "TEST_UNIQUE_NULLS",
                    "explanation": "Проверка уникальности с NULL",
                },
            )

        with pytest.raises(IntegrityError):
            async with engine.begin() as connection:
                await connection.execute(
                    RequirementRuleRecord.__table__.insert(),
                    {
                        "id": uuid4(),
                        "ruleset_version": 99,
                        "event_type": None,
                        "format": None,
                        "code": RequirementCode.CHAIRS.value,
                        "priority": Priority.REQUIRED.value,
                        "formula": "guests",
                        "base_quantity": None,
                        "divisor": None,
                        "reason_code": "TEST_UNIQUE_NULLS_DUP",
                        "explanation": "Дубликат NULL-области",
                    },
                )

        with pytest.raises(IntegrityError):
            async with engine.begin() as connection:
                await connection.execute(
                    RequirementRuleRecord.__table__.insert(),
                    {
                        "id": uuid4(),
                        "ruleset_version": 99,
                        "event_type": "conference",
                        "format": None,
                        "code": RequirementCode.WIFI.value,
                        "priority": Priority.REQUIRED.value,
                        "formula": "fixed",
                        "base_quantity": None,
                        "divisor": None,
                        "reason_code": "TEST_INVALID_FORMULA",
                        "explanation": "Проверка параметров формулы",
                    },
                )
    finally:
        await engine.dispose()
