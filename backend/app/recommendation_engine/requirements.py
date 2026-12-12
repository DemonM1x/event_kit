from app.recommendation_engine.config import RulesConfig
from app.recommendation_engine.pricing import ceil_div
from app.recommendation_engine.types import (
    EventSpec,
    Priority,
    Requirement,
    RequirementCode,
    RequirementRule,
    RuleFormula,
)

USER_ONLY_REASON_CODE = "USER_REQUIREMENT"
USER_ONLY_EXPLANATION = "Добавлено пользователем"


def default_quantity_for_code(code: RequirementCode, event: EventSpec) -> int:
    """Compute fallback default quantity per §9.2 when no rule matches a user-selected code."""
    if code in (RequirementCode.CHAIRS, RequirementCode.CATERING):
        return event.guests_count
    if code == RequirementCode.TABLES:
        return ceil_div(event.guests_count, 6)
    if code == RequirementCode.VIDEO_RECORDING:
        return ceil_div(event.duration_minutes, 60)
    return 1


def evaluate_rule_quantity(rule: RequirementRule, event: EventSpec) -> int:
    """Evaluate a whitelisted rule formula without dynamic code execution."""
    if rule.formula == RuleFormula.FIXED:
        if rule.base_quantity is None or rule.base_quantity < 1:
            raise ValueError("fixed rule requires positive base_quantity")
        return rule.base_quantity
    if rule.formula == RuleFormula.GUESTS:
        return event.guests_count
    if rule.formula == RuleFormula.CEIL_GUESTS_DIVISOR:
        if rule.base_quantity is None or rule.base_quantity < 1:
            raise ValueError("ceil_guests_divisor rule requires positive base_quantity")
        return ceil_div(event.guests_count, rule.base_quantity)
    if rule.formula == RuleFormula.CEIL_HOURS:
        return ceil_div(event.duration_minutes, 60)
    raise ValueError(f"unsupported requirement formula: {rule.formula}")


def rules_from_config(rules_config: RulesConfig) -> tuple[RequirementRule, ...]:
    """Convert validated RulesConfig into immutable domain RequirementRule records."""
    return tuple(
        RequirementRule(
            code=rule.code,
            priority=rule.priority,
            formula=RuleFormula(rule.formula),
            base_quantity=rule.base_quantity,
            reason_code=rule.reason_code,
            explanation=rule.explanation,
            event_type=rule.event_type,
            format=rule.format,
            ruleset_version=rules_config.version,
        )
        for rule in rules_config.rules
    )


def _rule_sort_key(rule: RequirementRule) -> tuple[int, str, str, str]:
    if rule.event_type is None and rule.format is None:
        specificity = 0
    elif rule.event_type is not None and rule.format is None:
        specificity = 1
    elif rule.event_type is None and rule.format is not None:
        specificity = 2
    else:
        specificity = 3
    return (specificity, rule.code.value, rule.reason_code, rule.explanation)


def derive_requirements(
    event: EventSpec, rules: tuple[RequirementRule, ...]
) -> tuple[Requirement, ...]:
    """Combine matching versioned rules and explicit user flags into deterministic requirements."""
    matching = sorted(
        (
            rule
            for rule in rules
            if (rule.event_type is None or rule.event_type == event.event_type)
            and (rule.format is None or rule.format == event.format)
        ),
        key=_rule_sort_key,
    )

    quantities: dict[RequirementCode, int] = {}
    priorities: dict[RequirementCode, Priority] = {}
    reason_codes_map: dict[RequirementCode, list[str]] = {}
    explanations_map: dict[RequirementCode, list[str]] = {}

    for rule in matching:
        qty = evaluate_rule_quantity(rule, event)
        code = rule.code
        quantities[code] = max(quantities.get(code, 0), qty)
        if priorities.get(code) == Priority.REQUIRED or rule.priority == Priority.REQUIRED:
            priorities[code] = Priority.REQUIRED
        else:
            priorities[code] = Priority.OPTIONAL

        reasons = reason_codes_map.setdefault(code, [])
        if rule.reason_code not in reasons:
            reasons.append(rule.reason_code)

        texts = explanations_map.setdefault(code, [])
        if rule.explanation not in texts:
            texts.append(rule.explanation)

    seen_user_codes: set[RequirementCode] = set()
    for user_req in event.requirements:
        if user_req.code in seen_user_codes:
            raise ValueError(f"duplicate user requirement code: {user_req.code}")
        seen_user_codes.add(user_req.code)

        code = user_req.code
        if code not in quantities:
            quantities[code] = default_quantity_for_code(code, event)
            priorities[code] = user_req.priority
            reason_codes_map[code] = [USER_ONLY_REASON_CODE]
            explanations_map[code] = [USER_ONLY_EXPLANATION]
        elif priorities[code] == Priority.OPTIONAL and user_req.priority == Priority.REQUIRED:
            priorities[code] = Priority.REQUIRED
            reasons = reason_codes_map[code]
            if USER_ONLY_REASON_CODE not in reasons:
                reasons.append(USER_ONLY_REASON_CODE)
            texts = explanations_map[code]
            if USER_ONLY_EXPLANATION not in texts:
                texts.append(USER_ONLY_EXPLANATION)

    derived: list[Requirement] = []
    for code in RequirementCode:
        if code in quantities:
            derived.append(
                Requirement(
                    code=code,
                    quantity=quantities[code],
                    priority=priorities[code],
                    reason_codes=tuple(reason_codes_map[code]),
                    explanations=tuple(explanations_map[code]),
                )
            )
    return tuple(derived)
