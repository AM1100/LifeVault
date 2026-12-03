import json
import os

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.ai.embedding_jobs import queue_new_embeddings
from app.automation.events import asset_facts, publish_for_job
from app.core.errors import ApiError
from app.core.source_mount import source_mount
from app.database.engine import utcnow
from app.extractors.formats import IMAGE_TYPES
from app.extractors.ocr import OCR_ID, installed
from app.models.tables import (
    ai_models,
    asset_contents,
    assets,
    data_sources,
    index_jobs,
    ocr_job_assets,
)
from app.repositories import jobs, sources
from app.repositories.assets import sync_fts
from app.search.tokenizer import segment
from app.search.vectors import invalidate

OCR_STATES = ("none", "pending", "running", "completed", "failed", "cancelled")
SUPPORTED = (".pdf", *IMAGE_TYPES)


def available(conn):
    return installed() and bool(
        conn.scalar(select(ai_models.c.enabled).where(ai_models.c.id == OCR_ID))
    )


def initialize_catalog(conn):
    if installed():
        conn.execute(
            update(ai_models)
            .where(
                ai_models.c.id == OCR_ID,
                ai_models.c.status == "not_downloaded",
            )
            .values(status="ready", enabled=True, updated_at=utcnow())
        )


def eligible(query, *, candidates=False):
    query = (
        query.join(data_sources, data_sources.c.id == assets.c.source_id)
        .join(
            asset_contents,
            asset_contents.c.asset_id == assets.c.id,
        )
        .where(
            data_sources.c.enabled.is_(True),
            assets.c.extension.in_(SUPPORTED),
            assets.c.index_status == "indexed",
        )
    )
    if candidates:
        query = query.where(
            asset_contents.c.ocr_status.in_(("none", "pending", "failed", "cancelled")),
            or_(assets.c.extension != ".pdf", assets.c.extraction_status == "no_text_extracted"),
        )
    return query


def pending_targets(conn, source_id=None):
    query = eligible(select(assets.c.id, assets.c.source_id), candidates=True)
    if source_id is not None:
        query = query.where(assets.c.source_id == source_id)
    return conn.execute(query.order_by(assets.c.source_id, assets.c.id)).all()


def add_targets(conn, job_id, ids):
    if not ids:
        return
    conn.execute(
        sqlite_insert(ocr_job_assets).on_conflict_do_nothing(),
        [{"job_id": job_id, "asset_id": asset_id} for asset_id in ids],
    )
    for offset in range(0, len(ids), 500):
        conn.execute(
            update(asset_contents)
            .where(asset_contents.c.asset_id.in_(ids[offset : offset + 500]))
            .values(
                ocr_status="pending",
                ocr_error=None,
                ocr_updated_at=utcnow(),
            )
        )


def enqueue(conn, source_id, ids):
    if not available(conn):
        raise ApiError(409, "OCR_NOT_AVAILABLE", "Enable a local OCR model before starting OCR.")
    job = jobs.queue(conn, source_id, "incremental", job_type="ocr")
    add_targets(conn, job["id"], ids)
    return job


def live_key(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def recognize(runner, record, source, patterns, check_cancel):
    with source_mount(runner.scanner.guard, source["root_path"], source["require_sentinel"]) as (
        root,
        _,
    ):
        guard = runner.scanner.guard
        with guard.open_asset(root, record["relative_path"], patterns) as file:
            info = os.fstat(file.fileno())
            ctime = json.loads(record["metadata_json"]).get("_ctime_ns")
            if ctime is not None and info.st_ctime_ns != ctime:
                raise ValueError("Source file changed since indexing.")
            if info.st_size > runner.scanner.config.max_bytes or (
                info.st_size,
                info.st_mtime_ns,
            ) != (
                record["size_bytes"],
                record["mtime_ns"],
            ):
                raise ValueError("Source file changed or exceeds its configured size limit.")
            result = runner.ocr_worker.extract(file, record["extension"], check_cancel)
            if live_key(info) != live_key(guard.info(root, record["relative_path"], patterns)):
                raise ValueError("Source file changed during OCR.")
            return result


def save_result(conn, record, result):
    asset_id = record["id"]
    now = utcnow()
    if result.status == "failed":
        conn.execute(
            update(asset_contents)
            .where(asset_contents.c.asset_id == asset_id)
            .values(
                ocr_status="failed",
                ocr_error=result.error,
                ocr_updated_at=now,
            )
        )
        return False
    segmented = {
        key: segment(value)
        for key, value in (
            ("filename_seg", record["filename"]),
            ("path_seg", record["relative_path"]),
            ("content_seg", result.text),
        )
    }
    invalidate(conn, asset_id)
    conn.execute(
        update(asset_contents)
        .where(asset_contents.c.asset_id == asset_id)
        .values(
            raw_text=result.text,
            segmented_text=segmented["content_seg"],
            char_count=len(result.text),
            pages_json=json.dumps(result.pages, ensure_ascii=False) if result.pages else None,
            text_source=result.metadata["text_source"],
            ocr_status="completed",
            ocr_error=None,
            ocr_updated_at=now,
            updated_at=now,
        )
    )
    if result.text.strip():
        conn.execute(update(assets).where(assets.c.id == asset_id).values(extraction_status="ok"))
    sync_fts(conn, asset_id, segmented)
    queue_new_embeddings(conn, record["source_id"])
    return True


def run_ocr(runner, job, check_cancel):
    from app.extractors.base import Extraction

    job_id = job["id"]
    with runner.db.write() as conn:
        runner.scanner.require_running(conn, job_id)
        if not available(conn):
            raise ApiError(409, "OCR_NOT_AVAILABLE", "The OCR model is disabled or unavailable.")
        ids = list(
            conn.scalars(select(ocr_job_assets.c.asset_id).where(ocr_job_assets.c.job_id == job_id))
        )
        if not ids:
            ids = [row.id for row in pending_targets(conn, job["source_id"])]
            add_targets(conn, job_id, ids)
        conn.execute(
            update(index_jobs)
            .where(index_jobs.c.id == job_id)
            .values(
                status="parsing",
                total_files=len(ids),
            )
        )

    successes = failures = 0
    for asset_id in ids:
        check_cancel()
        with runner.db.write() as conn:
            runner.scanner.require_running(conn, job_id)
            if not available(conn):
                raise ApiError(409, "OCR_NOT_AVAILABLE", "The OCR model was disabled.")
            record = (
                conn.execute(
                    eligible(select(assets, asset_contents.c.ocr_status)).where(
                        assets.c.id == asset_id,
                    )
                )
                .mappings()
                .first()
            )
            if record is None:
                continue
            if record["ocr_status"] == "completed":
                successes += 1
                continue
            source = sources.row(conn, record["source_id"])
            patterns = sources.patterns(conn, source)
            conn.execute(
                update(asset_contents)
                .where(asset_contents.c.asset_id == asset_id)
                .values(
                    ocr_status="running",
                    ocr_updated_at=utcnow(),
                )
            )
        try:
            result = recognize(runner, record, source, patterns, check_cancel)
        except (ApiError, OSError, ValueError):
            result = Extraction(
                status="failed", error="The original file is unavailable or changed."
            )
        with runner.db.write() as conn:
            runner.scanner.require_running(conn, job_id)
            if save_result(conn, record, result):
                facts = asset_facts(conn, asset_id)
                publish_for_job(
                    conn,
                    job_id,
                    "asset.ocr_completed",
                    f"asset.ocr_completed:{job_id}:{asset_id}",
                    facts,
                )
                successes += 1
            else:
                failures += 1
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
                status="completed" if not failures or successes else "failed",
                finished_at=utcnow(),
                processed_files=successes + failures,
                succeeded_files=successes,
                failed_files=failures,
                error_message="OCR failed for all available files."
                if failures and not successes
                else None,
            )
        )


def counts(conn):
    output = dict.fromkeys(OCR_STATES, 0)
    query = eligible(select(asset_contents.c.ocr_status, func.count())).group_by(
        asset_contents.c.ocr_status
    )
    output.update(conn.execute(query).all())
    return output
