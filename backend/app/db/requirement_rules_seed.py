"""Idempotent transactional seeding and loading for versioned requirement rules."""

import json
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import read_json
from app.db.models.recommendation import RequirementRuleRecord
from app.recommendation_engine.config import Rule, RulesConfig
from app.recommendation_engine.types import (
    EventFormat,
    EventType,
    Priority,
    RequirementCode,
    RequirementRule,
    RuleFormula,
)


class RequirementRulesConflictError(ValueError):
    """Raised when existing rules under the same ruleset_version do not match seed content."""


CanonicalRuleTuple = tuple[
    str | None,
    str | None,
    str,
    str,
    str,
    int | None,
    int | None,
    str,
    str,
]


def load_rules_config_from_path(path: Path) -> RulesConfig:
    return RulesConfig.model_validate_json(json.dumps(read_json(path)))


def deterministic_rule_id(
    ruleset_version: int,
    event_type: str | None,
    event_format: str | None,
    code: str,
) -> UUID:
    scope = f"eventkit:requirement_rules:v{ruleset_version}:{event_type}:{event_format}:{code}"
    return uuid5(NAMESPACE_URL, scope)


def _canonical_tuple_from_rule(rule: Rule) -> CanonicalRuleTuple:
    event_type = rule.event_type.value if rule.event_type is not None else None
    event_format = rule.format.value if rule.format is not None else None
    base_quantity = rule.base_quantity if rule.formula == "fixed" else None
    divisor = rule.base_quantity if rule.formula == "ceil_guests_divisor" else None
    return (
        event_type,
        event_format,
        rule.code.value,
        rule.priority.value,
        rule.formula,
        base_quantity,
        divisor,
        rule.reason_code,
        rule.explanation,
    )


def _canonical_tuple_from_record(row: RequirementRuleRecord) -> CanonicalRuleTuple:
    return (
        row.event_type,
        row.format,
        row.code,
        row.priority,
        row.formula,
        row.base_quantity,
        row.divisor,
        row.reason_code,
        row.explanation,
    )


def _expected_rows(rules_config: RulesConfig) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for rule in rules_config.rules:
        event_type, event_format, code, priority, formula, base_qty, divisor, reason, expl = (
            _canonical_tuple_from_rule(rule)
        )
        rows.append(
            {
                "id": deterministic_rule_id(rules_config.version, event_type, event_format, code),
                "ruleset_version": rules_config.version,
                "event_type": event_type,
                "format": event_format,
                "code": code,
                "priority": priority,
                "formula": formula,
                "base_quantity": base_qty,
                "divisor": divisor,
                "reason_code": reason,
                "explanation": expl,
            }
        )
    return rows


async def seed_requirement_rules(connection: AsyncConnection, rules_config: RulesConfig) -> None:
    table = RequirementRuleRecord.__table__
    existing = (
        (
            await connection.execute(
                select(RequirementRuleRecord).where(
                    RequirementRuleRecord.ruleset_version == rules_config.version
                )
            )
        )
        .scalars()
        .all()
    )
    expected = _expected_rows(rules_config)

    if existing:
        existing_set = {_canonical_tuple_from_record(row) for row in existing}
        expected_set = {_canonical_tuple_from_rule(rule) for rule in rules_config.rules}
        if len(existing) != len(expected) or existing_set != expected_set:
            raise RequirementRulesConflictError(
                f"Immutable requirement ruleset version {rules_config.version} conflict"
            )
        return

    await connection.execute(table.insert(), expected)


async def load_requirement_rules(
    connection: AsyncConnection, ruleset_version: int
) -> tuple[RequirementRule, ...]:
    rows = (
        (
            await connection.execute(
                select(RequirementRuleRecord).where(
                    RequirementRuleRecord.ruleset_version == ruleset_version
                )
            )
        )
        .scalars()
        .all()
    )
    result: list[RequirementRule] = []
    for row in rows:
        formula = RuleFormula(row.formula)
        effective_base = (
            row.divisor
            if formula == RuleFormula.CEIL_GUESTS_DIVISOR and row.divisor is not None
            else row.base_quantity
        )
        result.append(
            RequirementRule(
                code=RequirementCode(row.code),
                priority=Priority(row.priority),
                formula=formula,
                base_quantity=effective_base,
                reason_code=row.reason_code,
                explanation=row.explanation,
                event_type=EventType(row.event_type) if row.event_type is not None else None,
                format=EventFormat(row.format) if row.format is not None else None,
                ruleset_version=row.ruleset_version,
            )
        )
    return tuple(result)
