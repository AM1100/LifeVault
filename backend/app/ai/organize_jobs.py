import base64
import io
import json
from contextlib import suppress

from sqlalchemy import func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.ai.gateway import consume_permit, fit_input_field, input_fits, request_permit
from app.automation.events import asset_facts, publish_for_job
from app.core.errors import ApiError
from app.core.organize_paths import INBOX
from app.database.engine import utcnow
from app.inbox.state import transition
from app.models.tables import (
    asset_contents,
    asset_tags,
    assets,
    automation_action_runs,
    automation_rules,
    inbox_items,
    index_jobs,
    organize_job_assets,
    tags,
)
from app.repositories import jobs
from app.repositories.assets import upload_source_id
from app.repositories.settings import preferences
from app.services.organize import (
    managed_asset,
    move_asset,
    safe_parts,
    suggestion_values,
    verify_auto_destination,
)


def inbox_candidates(conn, guard):
    return select(assets).where(
        assets.c.source_id == upload_source_id(conn, guard.upload_root),
        assets.c.directory == INBOX,
    )


def enqueue(conn, guard, ids, *, requested_by_user=False, authorized_once=False):
    settings = preferences(conn)
    if not settings["ai_organize_enabled"]:
        raise ApiError(409, "ORGANIZE_DISABLED", "AI organization is disabled.")
    records = [managed_asset(conn, guard, asset_id) for asset_id in dict.fromkeys(ids)]
    if not records:
        raise ApiError(409, "ORGANIZE_NO_CANDIDATES", "The managed inbox has no files to analyze.")
    job = jobs.queue(conn, records[0]["source_id"], "incremental", job_type="ai_organize")
    conn.execute(
        sqlite_insert(organize_job_assets).on_conflict_do_nothing(),
        [{"job_id": job["id"], "asset_id": row["id"]} for row in records],
    )
    for row in records:
        if requested_by_user:
            request_permit(conn, job["id"], row["id"], authorized_once)
        if row["organize_status"] not in {"auto_organized", "manual_organized"}:
            transition(conn, row["id"], "PROCESSING")
    return job


def queue_inbox(conn, guard, source_id, config):
    if (
        not config.agy_bridge_url
        or not config.agy_bridge_token
        or source_id != upload_source_id(conn, guard.upload_root)
    ):
        return
    if not preferences(conn)["ai_organize_enabled"]:
        return
    candidates = (
        inbox_candidates(conn, guard)
        .with_only_columns(assets.c.id)
        .where(
            assets.c.organize_status == "unorganized",
        )
    )
    feishu_rule_actions = conn.scalar(
        select(automation_rules.c.actions_json).where(
            automation_rules.c.id == "feishu-organize",
            automation_rules.c.trigger == "asset.indexed",
            automation_rules.c.current.is_(True),
            automation_rules.c.enabled.is_(True),
            automation_rules.c.dry_run.is_(False),
        )
    )
    if feishu_rule_actions and any(
        action["type"] in {"organize", "suggest_archive"}
        for action in json.loads(feishu_rule_actions)
    ):
        candidates = candidates.where(
            ~select(inbox_items.c.id)
            .where(
                inbox_items.c.asset_id == assets.c.id,
                inbox_items.c.channel.in_(("feishu_file", "feishu_image", "feishu_note")),
            )
            .exists()
        )
    ids = conn.scalars(candidates).all()
    if ids:
        enqueue(conn, guard, ids)


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
VISION_MAX_EDGE = 1024
VISION_MAX_INPUT_PIXELS = 80_000_000


def encode_image_preview(guard, row) -> str | None:
    if row["category"] != "images" and row["extension"].lower() not in IMAGE_EXTENSIONS:
        return None
    if guard.upload_root is None:
        return None
    target = guard.upload_root / row["relative_path"]
    with suppress(Exception):
        canonical = guard.canonical(target)
        if not canonical.is_relative_to(guard.upload_root) or not canonical.is_file():
            return None
        from PIL import Image, ImageOps

        Image.MAX_IMAGE_PIXELS = VISION_MAX_INPUT_PIXELS
        with Image.open(canonical) as raw:
            if raw.width * raw.height > VISION_MAX_INPUT_PIXELS:
                return None
            image = ImageOps.exif_transpose(raw).convert("RGB")
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            image.thumbnail((VISION_MAX_EDGE, VISION_MAX_EDGE), resampling)
            buf = io.BytesIO()
            image.save(buf, format="JPEG", quality=82)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    return None


EXCERPT_LIMIT = 4000
EXCERPT_GAP = "\n…\n"


def head_tail(text, length):
    if length >= len(text):
        return text
    tail = length // 4
    return text[: length - tail] + (EXCERPT_GAP + text[-tail:] if tail else "")


def analysis_context(conn, row, settings, guard=None):
    metadata_only = settings.get("ai_data_policy") == "metadata_only"
    body = (
        ""
        if metadata_only
        else (
            conn.scalar(
                select(asset_contents.c.raw_text).where(asset_contents.c.asset_id == row["id"])
            )
            or ""
        )
    )
    metadata = json.loads(row["metadata_json"])
    info = {
        key: metadata[key]
        for key in ("width", "height", "page_count")
        if isinstance(metadata.get(key), int)
    }
    date = (metadata.get("exif") or {}).get("datetime_original")
    if isinstance(date, str):
        info["capture_date"] = date[:40]
    folders = conn.execute(
        select(assets.c.directory, func.count())
        .where(
            assets.c.source_id == row["source_id"],
            assets.c.directory != "",
        )
        .group_by(assets.c.directory)
        .order_by(func.count().desc(), assets.c.directory)
        .limit(80)
    ).all()
    existing_tags = conn.scalars(
        select(tags.c.name)
        .join(asset_tags)
        .group_by(tags.c.id)
        .order_by(func.count().desc(), tags.c.name)
        .limit(50)
    ).all()
    preview = encode_image_preview(guard, row) if guard is not None and not metadata_only else None
    payload = {
        "filename": row["filename"][:255],
        "extension": row["extension"][:24],
        "mime_type": row["mime_type"][:120],
        "size_bytes": row["size_bytes"],
        "metadata": info,
        # Reserve some real text before spending the remaining budget on optional hints.
        "content_excerpt": head_tail(body, 512),
        "content_empty": not body.strip() and preview is None,
        "has_visual_input": preview is not None,
        "allowed_top_folders": [],
        "existing_folders": [],
        "existing_tags": [],
        "max_folder_depth": settings["ai_max_folder_depth"],
    }
    if preview is not None:
        payload["image_base64"] = preview
    top_folders = settings["managed_top_folders"]
    folder_hints = [{"path": path[:240], "count": amount} for path, amount in folders]
    tag_hints = [name[:24] for name in existing_tags]
    payload["allowed_top_folders"] = fit_input_field(
        "L2", payload, "allowed_top_folders", len(top_folders), lambda length: top_folders[:length]
    )
    payload["existing_tags"] = fit_input_field(
        "L2", payload, "existing_tags", len(tag_hints), lambda length: tag_hints[:length]
    )
    payload["existing_folders"] = fit_input_field(
        "L2", payload, "existing_folders", len(folder_hints), lambda length: folder_hints[:length]
    )
    if len(body) <= EXCERPT_LIMIT and input_fits("L2", {**payload, "content_excerpt": body}):
        payload["content_excerpt"] = body
    else:
        maximum = max(0, min(len(body) - 1, EXCERPT_LIMIT - len(EXCERPT_GAP)))
        payload["content_excerpt"] = fit_input_field(
            "L2", payload, "content_excerpt", maximum, lambda length: head_tail(body, length)
        )
    payload["content_empty"] = not payload["content_excerpt"].strip() and preview is None
    return payload


def save_review(conn, row, decision):
    conn.execute(
        update(assets)
        .where(assets.c.id == row["id"])
        .values(
            **suggestion_values(decision),
            organize_status="pending_review",
            organize_error=None,
            updated_at=utcnow(),
        )
    )
    transition(conn, row["id"], "PENDING_REVIEW")


def process(runner, job_id, asset_id, check_cancel):
    guard = runner.scanner.guard
    actor, authorized = consume_permit(runner.db, job_id, asset_id)
    with runner.db.read() as conn:
        record = managed_asset(conn, guard, asset_id)
        config = preferences(conn, runner.scanner.config)
        if not config["ai_organize_enabled"]:
            raise ApiError(409, "ORGANIZE_DISABLED", "AI organization is disabled.")
        context = analysis_context(conn, record, config, guard=guard)
        context.update(
            _asset_paths=[record["relative_path"]],
            _trigger_source=actor,
            _authorized_once=authorized,
        )
        suggestion_only = (
            conn.scalar(
                select(automation_action_runs.c.id)
                .where(
                    automation_action_runs.c.job_id == job_id,
                    automation_action_runs.c.action_type.in_(("organize", "suggest_archive")),
                    func.json_extract(automation_action_runs.c.result_json, "$.asset_id")
                    == asset_id,
                )
                .limit(1)
            )
            is not None
        )

    initial = record["updated_at"], record["relative_path"]
    try:
        decision = runner.agy.analyze(config["agy_l2_model"], context).model_dump()
        check_cancel()
        decision["has_content"] = (not context["content_empty"]) or bool(
            context.get("has_visual_input")
        )
        path = safe_parts(decision["target_folder"])
        try:
            with runner.db.read() as conn:
                current = preferences(conn)
            if len(path) > current["ai_max_folder_depth"]:
                raise ApiError(
                    409, "ORGANIZE_REVIEW_REQUIRED", "The suggestion exceeds the folder depth."
                )
            if suggestion_only:
                raise ApiError(
                    409, "ORGANIZE_REVIEW_REQUIRED", "Automation only requested a suggestion."
                )
            verify_auto_destination(guard, path, decision, current)
            move_asset(
                runner.db,
                guard,
                asset_id,
                action="auto_move",
                options=decision,
                expected=initial,
                job_id=job_id,
            )
            return None
        except ApiError as exc:
            if exc.code != "ORGANIZE_REVIEW_REQUIRED":
                raise
        with runner.db.write() as conn:
            runner.scanner.require_running(conn, job_id)
            row = managed_asset(conn, guard, asset_id)
            if (row["updated_at"], row["relative_path"]) == initial:
                save_review(conn, row, decision)
                publish_for_job(
                    conn,
                    job_id,
                    "asset.pending_review",
                    f"asset.pending_review:{job_id}:{asset_id}",
                    asset_facts(conn, asset_id),
                )
        return None
    except ApiError as exc:
        check_cancel()
        with runner.db.write() as conn:
            runner.scanner.require_running(conn, job_id)
            deferred = exc.code in {
                "AI_BUDGET_EXCEEDED",
                "AI_CIRCUIT_OPEN",
                "AI_DATA_POLICY_DENIED",
                "AI_SENSITIVE_CONTENT",
                "AGY_BUSY",
            }
            conn.execute(
                update(assets)
                .where(
                    assets.c.id == asset_id,
                    assets.c.updated_at == initial[0],
                    assets.c.relative_path == initial[1],
                )
                .values(
                    organize_status="pending_review" if deferred else "failed",
                    organize_error=exc.message,
                    updated_at=utcnow(),
                )
            )
            transition(conn, asset_id, "PENDING_REVIEW" if deferred else "FAILED", error=exc.code)
        return exc.message


def run_organize(runner, job, check_cancel):
    job_id = job["id"]
    with runner.db.write() as conn:
        runner.scanner.require_running(conn, job_id)
        ids = conn.scalars(
            select(organize_job_assets.c.asset_id).where(organize_job_assets.c.job_id == job_id)
        ).all()
        conn.execute(
            update(index_jobs)
            .where(index_jobs.c.id == job_id)
            .values(status="parsing", total_files=len(ids))
        )
    successes = failures = 0
    last_error = None
    for asset_id in ids:
        check_cancel()
        try:
            reason = process(runner, job_id, asset_id, check_cancel)
        except ApiError as exc:
            reason = exc.message
        if reason is None:
            successes += 1
        else:
            failures += 1
            last_error = reason
        with runner.db.write() as conn:
            runner.scanner.require_running(conn, job_id)
            conn.execute(
                update(index_jobs)
                .where(index_jobs.c.id == job_id)
                .values(
                    processed_files=successes + failures,
                    succeeded_files=successes,
                    failed_files=failures,
                )
            )
    with runner.db.write() as conn:
        runner.scanner.require_running(conn, job_id)
        conn.execute(
            update(index_jobs)
            .where(index_jobs.c.id == job_id)
            .values(
                status="failed" if failures and not successes else "completed",
                error_message=last_error,
                finished_at=utcnow(),
            )
        )
