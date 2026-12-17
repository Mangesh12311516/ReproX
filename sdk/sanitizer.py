"""Synthetic demo policy only. Even permitted labels can contain personal data."""

import json
import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, JsonValue


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: JsonValue = None
    limitations: list[str] = []


@dataclass(frozen=True)
class Limits:
    max_bytes: int = 16384
    depth: int = 5
    items: int = 32
    string_length: int = 80


LIMITS = Limits()
PAY = {"order_id": str, "amount": int}
CHECKOUT = {**PAY, "product": str}
PAID = {**PAY, "payment_status": ("success",)}
POLICIES = {
    ("/checkout", "request"): CHECKOUT,
    ("/pay", "request"): PAY,
    ("/checkout", "response"): {
        **CHECKOUT, "order_status": ("confirmed",), "payment": PAID,
        "detail": ("Checkout failed due to payment error", "Payment gateway timed out",
                   "Payment gateway unavailable", "Invalid payment gateway response"),
    },
    ("/pay", "response"): {
        **PAID, "detail": ("Payment gateway unavailable",),
    },
}


def safe_path(path):
    return path if path in ("/checkout", "/pay", "/health") else "[omitted]"


def sanitize(value, policy, limits=LIMITS) -> Body:
    """Rules are nested dicts, single-element lists, literal tuples or scalar types."""
    issues = set()

    def visit(item, rule, depth, location):
        if depth > limits.depth:
            issues.add(location + ": depth limit")
        elif isinstance(rule, dict) and type(item) is dict:
            result = {}
            # Never copy unknown key names into omission metadata.
            if len(item) > sum(key in item for key in rule):
                issues.add(location + ": unknown fields omitted")
            for key, child in rule.items():
                if key not in item:
                    continue
                if len(result) >= limits.items:
                    issues.add(location + ": object truncated")
                    break
                clean = visit(item[key], child, depth + 1, location + "." + key)
                if clean is not None:
                    result[key] = clean
            return result
        elif isinstance(rule, list) and type(item) is list:
            if len(item) > limits.items:
                issues.add(location + ": array truncated")
            return [visit(v, rule[0], depth + 1, location + "[]")
                    for v in item[:limits.items]]
        elif rule is int and type(item) is int and 0 < item <= 999999999:
            return item
        elif type(item) is str and len(item) <= limits.string_length:
            if isinstance(rule, tuple) and item in rule:
                return item
            if (rule is str and re.fullmatch(r"[A-Za-z0-9 _.-]+", item)
                    and not re.search(r"(?i)token|password|secret|bearer|cookie|authorization|api[_ -]?key|(?:\d[ -]*){12}", item)):
                return item
            issues.add(location + ": value omitted")
        else:
            issues.add(location + ": invalid or oversized value omitted")
        return None

    data = visit(value, policy, 0, "$")
    return Body(data=data, limitations=sorted(issues))


def unavailable(reason="body unavailable"):
    return Body(limitations=[reason])


def capture_json(raw, content_type, path, direction):
    rule = POLICIES.get((path, direction))
    if not rule:
        return unavailable("unsupported route")
    if content_type.partition(";")[0].strip().lower() != "application/json":
        return unavailable("unsupported media type")
    if len(raw) > LIMITS.max_bytes:
        return unavailable("body too large")
    try:
        body = sanitize(json.loads(raw.decode("utf-8")), rule)
        if isinstance(body.data, dict):
            required = set(rule)
            if direction == "response":
                if "detail" in body.data:
                    required = {"detail"}
                else:
                    required.discard("detail")
            if not required.issubset(body.data):
                body.limitations.append("incomplete demo payload")
        return body
    except (ValueError, RecursionError):
        return unavailable("invalid or deeply nested JSON")
