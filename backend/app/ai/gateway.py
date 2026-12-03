"""Process and SQLite-backed admission for external inference."""

import json
import logging
import re
from datetime import timedelta
from pathlib import Path
from threading import Lock

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import ApiError
from app.core.path_guard import sensitive
from app.database.engine import new_id, utcnow
from app.models.tables import ai_admissions, scheduler_state
from app.repositories.settings import DEFAULTS, preferences

logger = logging.getLogger(__name__)
GATE = Lock()
BREAKER = "ai.agy.circuit"
SENSITIVE_TEXT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:api[_-]?key|access[_-]?token|"
    r"client[_-]?secret|credentials|secret|token|password|passwd|authorization)\s*[:=]\s*\S+|"
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{12,})\b",
    re.IGNORECASE,
)
ABORT_CODES = frozenset(
    {
        "AGY_TIMEOUT",
        "AGY_UNAVAILABLE",
        "AGY_AUTH_FAILED",
        "AGY_INVALID_RESPONSE",
        "AGY_REQUEST_REJECTED",
        "AGY_MODEL_MISMATCH",
    }
)
INPUT_LIMIT = {"L2": (16_384, 4096), "L3": (32_768, 8192)}


def input_usage(context):
    """Measure the public text payload exactly as the hard gate does."""
    serialized = json.dumps(
        {key: value for key, value in context.items() if key != "image_base64"},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    ascii_count = sum(char.isascii() for char in serialized)
    return len(serialized.encode()), (ascii_count + 2) // 3 + 2 * (len(serialized) - ascii_count)


def input_fits(tier, context):
    size, estimate = input_usage(context)
    byte_limit, token_limit = INPUT_LIMIT[tier]
    return size <= byte_limit and estimate <= token_limit


def fit_input_field(tier, context, field, maximum, build):
    """Keep as much of a field as fits when its serialized cost grows with length."""
    full = build(maximum)
    if maximum == 0 or input_fits(tier, {**context, field: full}):
        return full
    low, high = 0, maximum - 1
    while low < high:
        length = (low + high + 1) // 2
        if input_fits(tier, {**context, field: build(length)}):
            low = length
        else:
            high = length - 1
    return build(low)


def policy_settings(db, config):
    if db is None:
        return DEFAULTS
    with db.read() as conn:
        return preferences(conn, config)


def permit_key(job_id, asset_id):
    return f"permit:{job_id}:{asset_id}"


def request_permit(conn, job_id, asset_id, authorized_once):
    now = utcnow()
    key = permit_key(job_id, asset_id)
    values = {
        "budget_day": now.date().isoformat(),
        "tier": "L2",
        "trigger_source": "user",
        "status": "authorized" if authorized_once else "user_requested",
        "created_at": now,
        "expires_at": now + timedelta(minutes=15),
    }
    conn.execute(
        sqlite_insert(ai_admissions)
        .values(request_id=key, **values)
        .on_conflict_do_update(
            index_elements=["request_id"],
            set_=values,
            where=(ai_admissions.c.status != "authorized") | authorized_once,
        )
    )


def consume_permit(db, job_id, asset_id):
    key = permit_key(job_id, asset_id)
    with db.write() as conn:
        prior = conn.scalar(
            select(ai_admissions.c.status).where(
                ai_admissions.c.request_id == key,
                ai_admissions.c.expires_at > utcnow(),
                ai_admissions.c.status.in_(("authorized", "user_requested")),
            )
        )
        if prior:
            conn.execute(
                update(ai_admissions)
                .where(ai_admissions.c.request_id == key)
                .values(status="consumed")
            )
        return ("user", prior == "authorized") if prior else ("background", False)


def _sensitive_content(value):
    if isinstance(value, str):
        return SENSITIVE_TEXT.search(value) is not None
    if isinstance(value, dict):
        return any(_sensitive_content(v) for k, v in value.items() if k != "image_base64")
    if isinstance(value, list):
        return any(_sensitive_content(v) for v in value)
    return False


def prepare_context(task_type, tier, value, selected):
    context = dict(value)
    source = context.pop("_trigger_source", "background" if task_type == "organize" else "user")
    authorized = context.pop("_authorized_once", False) is True and source == "user"
    paths = context.pop("_asset_paths", ())
    authorization_key = context.pop("_authorization_key", None)
    policy = selected["ai_data_policy"]
    if policy == "deny" or (policy == "explicit_once" and not authorized):
        raise ApiError(403, "AI_DATA_POLICY_DENIED", "External inference is not authorized.")
    if tier == "L3" and source != "user":
        raise ApiError(403, "AI_TIER_NOT_AUTHORIZED", "L3 requires a user-initiated question.")
    if any(sensitive(Path(item)) for item in paths):
        raise ApiError(403, "AI_SENSITIVE_CONTENT", "Sensitive material cannot leave LifeVault.")
    if policy == "metadata_only":
        if task_type == "organize":
            context = {
                key: value
                for key, value in context.items()
                if key
                not in {
                    "content_excerpt",
                    "image_base64",
                    "existing_folders",
                    "existing_tags",
                }
            }
            context.update(content_excerpt="", content_empty=True, has_visual_input=False)
        elif task_type == "feishu_qa":
            raise ApiError(
                403, "AI_DATA_POLICY_DENIED", "External question answering requires excerpts."
            )
        else:
            # The user's direct question is permitted; prior notes and turns are not.
            context.pop("recent_turns", None)
    if _sensitive_content(context):
        raise ApiError(403, "AI_SENSITIVE_CONTENT", "Sensitive material cannot leave LifeVault.")
    image = context.get("image_base64")
    if image is not None and (not isinstance(image, str) or len(image) > 2_800_000):
        raise ApiError(
            413, "AI_INPUT_LIMIT", "The image preview exceeds the external request limit."
        )
    size, estimate = input_usage(context)
    byte_limit, token_limit = INPUT_LIMIT[tier]
    if size > byte_limit or estimate > token_limit:
        raise ApiError(413, "AI_INPUT_LIMIT", "The external request exceeds its input limit.")
    return context, source, estimate, authorization_key if authorized else None


def limit_key(tier, source):
    return (
        "ai_daily_l3_limit"
        if tier == "L3"
        else "ai_daily_bg_l2_limit"
        if source == "background"
        else "ai_daily_user_l2_limit"
    )


def daily_count(conn, tier, source, day):
    return conn.scalar(
        select(func.count())
        .select_from(ai_admissions)
        .where(
            ai_admissions.c.status.in_(("running", "success", "failed", "retry_charge")),
            ai_admissions.c.budget_day == day,
            ai_admissions.c.tier == tier,
            ai_admissions.c.trigger_source == source,
        )
    )


class Gateway:
    def __init__(self, db):
        self.db = db

    def reserve(self, tier, source, estimate, policy, timeout, *, authorization_key=None):
        request_id = new_id()
        if not GATE.acquire(blocking=False):
            raise ApiError(429, "AGY_BUSY", "Another external inference is running.")
        try:
            if self.db is not None:
                self._reserve(
                    request_id, tier, source, estimate, policy, timeout, authorization_key
                )
        except SQLAlchemyError as exc:
            GATE.release()
            raise ApiError(
                503, "AI_ADMISSION_UNAVAILABLE", "External inference admission is unavailable."
            ) from exc
        except BaseException:
            GATE.release()
            raise
        return request_id

    def _reserve(self, request_id, tier, source, estimate, policy, timeout, authorization_key):
        now = utcnow()
        day = now.date().isoformat()
        with self.db.write() as conn:
            until = conn.scalar(
                select(scheduler_state.c.next_run_at).where(scheduler_state.c.key == BREAKER)
            )
            if until and until > now:
                raise ApiError(503, "AI_CIRCUIT_OPEN", "External inference is temporarily paused.")
            if conn.scalar(
                select(ai_admissions.c.request_id)
                .where(
                    ai_admissions.c.status == "running",
                    ai_admissions.c.expires_at > now,
                )
                .limit(1)
            ):
                raise ApiError(429, "AGY_BUSY", "Another external inference is running.")
            if daily_count(conn, tier, source, day) >= policy[limit_key(tier, source)]:
                raise ApiError(
                    429, "AI_BUDGET_EXCEEDED", "The daily external inference budget is exhausted."
                )
            if authorization_key:
                grant = conn.scalar(
                    sqlite_insert(ai_admissions)
                    .values(
                        request_id=f"once:{authorization_key}",
                        budget_day=day,
                        tier=tier,
                        trigger_source=source,
                        status="consumed",
                        created_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["request_id"])
                    .returning(ai_admissions.c.request_id)
                )
                if grant is None:
                    raise ApiError(
                        403, "AI_AUTHORIZATION_USED", "This authorization was already used."
                    )
            conn.execute(
                insert(ai_admissions).values(
                    request_id=request_id,
                    budget_day=day,
                    tier=tier,
                    trigger_source=source,
                    status="running",
                    reserved_tokens=estimate,
                    created_at=now,
                    expires_at=now + timedelta(seconds=timeout + 15),
                )
            )

    def charge_retry(self, request_id, tier, source, estimate, policy):
        if self.db is None:
            return True
        now = utcnow()
        day = now.date().isoformat()
        with self.db.write() as conn:
            if daily_count(conn, tier, source, day) >= policy[limit_key(tier, source)]:
                return False
            conn.execute(
                insert(ai_admissions).values(
                    request_id=f"{request_id}:retry",
                    budget_day=day,
                    tier=tier,
                    trigger_source=source,
                    status="retry_charge",
                    reserved_tokens=estimate,
                    created_at=now,
                )
            )
        return True

    def release(self, request_id, *, error_code, policy):
        try:
            if self.db is not None:
                self._complete(request_id, error_code, policy)
        except SQLAlchemyError:
            logger.warning("Unable to finalize an external inference admission.")
        finally:
            GATE.release()

    def _complete(self, request_id, error_code, policy):
        now = utcnow()
        with self.db.write() as conn:
            conn.execute(
                update(ai_admissions)
                .where(ai_admissions.c.request_id == request_id)
                .values(status="success" if error_code is None else "failed", expires_at=None)
            )
            if error_code is not None and error_code not in ABORT_CODES:
                return
            current = conn.execute(
                select(scheduler_state.c.cursor, scheduler_state.c.next_run_at).where(
                    scheduler_state.c.key == BREAKER
                )
            ).first()
            count = 0
            if error_code:
                previous = (
                    int(current.cursor or 0) if current and current.next_run_at is None else 0
                )
                count = previous + 1
            until = (
                now + timedelta(seconds=policy["ai_circuit_cooldown_s"])
                if count >= policy["ai_circuit_failures"]
                else None
            )
            values = {"cursor": str(count), "next_run_at": until, "updated_at": now}
            conn.execute(
                sqlite_insert(scheduler_state)
                .values(key=BREAKER, **values)
                .on_conflict_do_update(index_elements=["key"], set_=values)
            )
