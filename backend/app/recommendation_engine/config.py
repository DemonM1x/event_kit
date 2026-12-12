from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.recommendation_engine.types import (
    ALLOWED_FORMATS,
    EventFormat,
    EventType,
    Priority,
    RequirementCode,
)


class ImmutableConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


Weight = Annotated[Decimal, Field(ge=0, le=1)]


class ScoreWeights(ImmutableConfig):
    budget_efficiency: Weight
    included_coverage: Weight
    optional_coverage: Weight
    supplier_efficiency: Weight
    availability_factor: Weight

    @model_validator(mode="after")
    def check_sum(self) -> Self:
        if sum(self.model_dump().values()) != Decimal("1"):
            raise ValueError("score weights must sum to 1")
        return self


class EngineConfig(ImmutableConfig):
    schema_version: Literal[1]
    rules_version: Literal[1]
    beam_width: Annotated[int, Field(ge=1, le=1000)]
    max_expansions: Annotated[int, Field(ge=1, le=1_000_000)]
    timeout_seconds: Annotated[float, Field(gt=0, le=10)]
    max_parallel_jobs: Annotated[int, Field(ge=1, le=32)]
    score_weights: ScoreWeights


class QuantityRule(ImmutableConfig):
    code: RequirementCode
    formula: Literal["fixed", "guests", "ceil_guests_divisor", "ceil_hours"]
    base_quantity: Annotated[int, Field(ge=1, le=1000)] | None

    @model_validator(mode="after")
    def check_quantity(self) -> Self:
        if (self.base_quantity is not None) != (self.formula in {"fixed", "ceil_guests_divisor"}):
            raise ValueError("formula parameter mismatch")
        return self


class Rule(QuantityRule):
    event_type: EventType | None
    format: EventFormat | None
    priority: Priority
    reason_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z_]+$")]
    explanation: Annotated[str, Field(min_length=1)]

    @model_validator(mode="after")
    def check_format(self) -> Self:
        if self.event_type is not None and self.format is not None:
            if self.format not in ALLOWED_FORMATS[self.event_type]:
                raise ValueError("rule format is invalid for event type")
        return self


class RulesConfig(ImmutableConfig):
    version: Literal[1]
    defaults: tuple[QuantityRule, ...]
    rules: Annotated[tuple[Rule, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def check_unique_rules(self) -> Self:
        keys = {(rule.event_type, rule.format, rule.code) for rule in self.rules}
        if len(keys) != len(self.rules):
            raise ValueError("duplicate rule")
        if len(self.defaults) != len(RequirementCode) or {
            entry.code for entry in self.defaults
        } != set(RequirementCode):
            raise ValueError("one default is required per requirement code")
        return self
