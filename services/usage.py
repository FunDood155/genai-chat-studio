"""Translate optional provider metadata into browser-safe usage telemetry."""

from decimal import Decimal

from services.schemas import MODEL

PRICES = {MODEL: (Decimal("0.30"), Decimal("0.03"), Decimal("2.50"))}
TOKEN_FIELDS = {
    "input": "prompt_token_count",
    "output": "candidates_token_count",
    "total": "total_token_count",
    "thinking": "thoughts_token_count",
    "cached": "cached_content_token_count",
}


def usage_for(model, metadata):
    counts = {}
    for name, field in TOKEN_FIELDS.items():
        value = getattr(metadata, field, None)
        counts[name] = value if type(value) is int and value >= 0 else None
    cost, basis = estimate_cost(model, counts)
    return {**counts, "estimated_usd": cost, "estimate_basis": basis}


def estimate_cost(model, counts):
    rates = PRICES.get(model)
    prompt, output, total = (counts[key] for key in ("input", "output", "total"))
    thinking, cached = counts["thinking"], counts["cached"]
    if rates is None or None in (prompt, output, total):
        return None, None
    if thinking is None and total == prompt + output:
        thinking = 0
    if thinking is None or total != prompt + output + thinking:
        return None, None
    if cached is not None and cached > prompt:
        return None, None
    input_rate, cached_rate, output_rate = rates
    cached_tokens = cached or 0
    numerator = (prompt - cached_tokens) * input_rate + cached_tokens * cached_rate
    numerator += (output + thinking) * output_rate
    basis = "uncached_upper_estimate" if cached is None else "standard_equivalent"
    return float(numerator / 1_000_000), basis
