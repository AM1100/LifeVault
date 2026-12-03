"""Declarative rule language and built-in definitions."""

import json
import re
from functools import lru_cache

from app.core.errors import ApiError
from app.core.organize_paths import INBOX, path_parts

TRIGGERS = frozenset(
    {
        "asset.received",
        "asset.indexed",
        "asset.ocr_completed",
        "asset.duplicate_detected",
        "asset.pending_review",
        "storage.low_space",
        "storage.unavailable",
        "storage.recovered",
        "task.failed",
        "task.stalled",
        "backup.failed",
        "schedule.daily",
        "manual.trigger",
    }
)
ACTIONS = frozenset(
    {
        "index",
        "ocr",
        "embed_text",
        "organize",
        "add_tags",
        "suggest_archive",
        "archive",
        "request_review",
        "duplicate_report",
        "notify_feishu",
        "audit",
        "generate_brief",
    }
)
TEXT_FIELDS = frozenset(
    {
        "file_type",
        "extension",
        "channel",
        "source_id",
        "filename",
        "created_at",
        "storage_status",
        "resource_status",
    }
)
NUMBER_FIELDS = frozenset({"size_bytes", "ai_confidence", "pending_seconds"})
BOOLEAN_FIELDS = frozenset({"has_text", "ocr_completed", "is_duplicate"})
EQUALITY = frozenset({"eq", "ne"})
ORDERING = frozenset({"gt", "gte", "lt", "lte"})
MAX_ACTIONS = 8
MAX_DEPTH = 2
MAX_CONDITIONS = 16
MAX_CONDITION_DEPTH = 4
MAX_INPUT_LENGTH = 1024
# Permit literal atoms, escaped literals/classes and flat character classes. A single
# repeated atom keeps matching linear even with an untrusted filename or tag.
REGEX_TOKEN = re.compile(r"\[(?:\\[^\d]|[^\]\\])+\]|\\[^\d]|[.^$]|[^\\\[\]().|*+?{}^$]")


def invalid(message):
    return ApiError(422, "AUTOMATION_RULE_INVALID", message)


def canonical(value):
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


@lru_cache(maxsize=128)
def safe_regex(pattern):
    if not pattern or len(pattern) > 128:
        raise invalid("A regular expression must have 1–128 characters.")
    pos = 0
    repeated = False
    while pos < len(pattern):
        atom = REGEX_TOKEN.match(pattern, pos)
        if atom is None:
            raise invalid("Regular expressions allow flat atoms and character classes only.")
        pos = atom.end()
        if pos < len(pattern) and pattern[pos] in "*+?":
            if (
                repeated
                or atom[0] in {"^", "$"}
                or (pattern[pos] != "?" and not pattern.startswith("^"))
            ):
                raise invalid(
                    "Anchor regular expressions with an unbounded repeat and use at most one repeated atom."
                )
            repeated = True
            pos += 1
    try:
        return re.compile(pattern)
    except re.error:
        raise invalid("The regular expression is invalid.") from None


def validate_conditions(node, *, depth=0, remaining=MAX_CONDITIONS):
    if node is None and depth == 0:
        return remaining
    if not isinstance(node, dict) or depth > MAX_CONDITION_DEPTH:
        raise invalid("Conditions must be a bounded tree of AND, OR, and comparisons.")
    if node.keys() in ({"and"}, {"or"}):
        children = next(iter(node.values()))
        if not isinstance(children, list) or not (1 <= len(children) <= MAX_CONDITIONS):
            raise invalid("AND and OR must contain 1–16 conditions.")
        for child in children:
            remaining = validate_conditions(child, depth=depth + 1, remaining=remaining)
        return remaining

    if node.keys() != {"field", "op", "value"} or remaining == 0:
        raise invalid("Use at most 16 comparisons with field, op, and value.")
    field, op, value = node["field"], node["op"], node["value"]
    if not isinstance(field, str) or not isinstance(op, str):
        raise invalid("A condition field and operator must be strings.")
    if field in TEXT_FIELDS:
        allowed = EQUALITY | {"contains", "regex", "in"}
        if field == "created_at":
            allowed |= ORDERING
        if op == "in":
            valid = (
                isinstance(value, list)
                and 1 <= len(value) <= 16
                and all(isinstance(item, str) and len(item) <= MAX_INPUT_LENGTH for item in value)
            )
        else:
            valid = isinstance(value, str) and len(value) <= MAX_INPUT_LENGTH
    elif field in NUMBER_FIELDS:
        allowed = EQUALITY | ORDERING
        valid = type(value) in {int, float} and abs(value) <= 10**16
    elif field in BOOLEAN_FIELDS:
        allowed = EQUALITY
        valid = type(value) is bool
    elif field == "tags":
        allowed = {"contains", "regex"}
        valid = isinstance(value, str) and len(value) <= MAX_INPUT_LENGTH
    else:
        raise invalid("The condition field is unavailable.")
    if op not in allowed or not valid:
        raise invalid("The comparison operator or value is invalid for its field.")
    if op == "regex":
        safe_regex(value)
    return remaining - 1


def compare(actual, op, value):
    if actual is None:
        return False
    if op == "eq":
        return actual == value
    if op == "ne":
        return actual != value
    if op == "in":
        return actual in value
    if op == "contains":
        return value in actual
    if op == "regex":
        strings = actual if isinstance(actual, list) else [actual]
        return any(safe_regex(value).search(item[:MAX_INPUT_LENGTH]) for item in strings[:50])
    if op == "gt":
        return actual > value
    if op == "gte":
        return actual >= value
    if op == "lt":
        return actual < value
    return actual <= value


def matches(node, facts):
    if node is None:
        return True
    if "and" in node:
        return all(matches(child, facts) for child in node["and"])
    if "or" in node:
        return any(matches(child, facts) for child in node["or"])
    actual = facts.get(node["field"])
    try:
        return compare(actual, node["op"], node["value"])
    except TypeError:
        return False


def explain(node, facts):
    if node is None:
        return None
    for operator in ("and", "or"):
        if operator in node:
            children = [explain(child, facts) for child in node[operator]]
            scores = (child["matched"] for child in children)
            return {
                operator: children,
                "matched": all(scores) if operator == "and" else any(scores),
            }
    return {**node, "matched": matches(node, facts)}


def validate_actions(actions):
    if not isinstance(actions, list) or not (1 <= len(actions) <= MAX_ACTIONS):
        raise invalid("A rule must contain 1–8 actions.")
    normalized = []
    for action in actions:
        if not isinstance(action, dict) or action.keys() - {"type", "params"}:
            raise invalid("An action must declare a type and optional params.")
        kind, params = action.get("type"), action.get("params", {})
        if not isinstance(kind, str) or kind not in ACTIONS or not isinstance(params, dict):
            raise invalid("Only allowlisted automation actions are available.")
        allowed = {
            "add_tags": {"tags"},
            "archive": {"target_folder"},
            "notify_feishu": {"recipient"},
        }.get(kind, set())
        if params.keys() - allowed:
            raise invalid("The action has unsupported parameters.")
        if kind == "add_tags":
            names = params.get("tags")
            if (
                not isinstance(names, list)
                or not (1 <= len(names) <= 10)
                or any(
                    not isinstance(name, str)
                    or not name.strip()
                    or len(name) > 24
                    or any(ord(char) < 32 or ord(char) == 127 for char in name)
                    for name in names
                )
            ):
                raise invalid("Provide 1–10 nonempty tags of at most 24 characters.")
            params = {"tags": list(dict.fromkeys(name.strip() for name in names))}
        if "target_folder" in params:
            target = params["target_folder"]
            try:
                if (
                    not isinstance(target, str)
                    or len(target) > 240
                    or INBOX in path_parts(target, 5)
                ):
                    raise ValueError
            except (ValueError, UnicodeError):
                raise invalid("The archive folder must be a safe relative managed path.") from None
        if "recipient" in params and (
            not isinstance(params["recipient"], str)
            or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", params["recipient"]) is None
        ):
            raise invalid("The notification recipient is invalid.")
        normalized.append({"type": kind, "params": params})
    return normalized
