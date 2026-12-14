"""Single source of truth for a published version's return/margin thresholds.

Detail pages, snapshots (workbook + summary + signals) and the pool must agree on
where a threshold came from. A value that was never recorded stays unknown: it is
never borrowed from a later request, because that would let a user change the
assumptions of an already published version.
"""

THRESHOLD_KEYS = ("target_return", "margin_required")


def _positive(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def resolve_thresholds(version) -> dict:
    """Return verified thresholds plus their provenance; unknown stays unknown."""
    summary = version.summary or {}
    inputs = version.inputs or {}
    deep = inputs.get("deep") or {}
    holding = deep.get("holding") or {}
    inner = inputs.get("inputs") or {}

    target = _positive(summary.get("target_return"))
    target_source = "published_summary" if target is not None else None
    if target is None:
        target = _positive(holding.get("target_irr")) or _positive(deep.get("target_return"))
        target_source = "frozen_inputs" if target is not None else None

    required = _positive(summary.get("margin_required"))
    margin_source = "published_summary" if required is not None else None
    if required is None:
        required = (_positive(deep.get("margin_required")) or _positive(holding.get("margin_required"))
                    or _positive(inner.get("margin_required")))
        margin_source = "frozen_inputs" if required is not None else None

    resolved = {"target_return": target, "margin_required": required}
    return {"target_return": target, "margin_required": required,
            "sources": {"target_return": target_source, "margin_required": margin_source},
            "unknown": [key for key in THRESHOLD_KEYS if resolved[key] is None]}
