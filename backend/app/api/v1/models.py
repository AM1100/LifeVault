from fastapi import APIRouter, Request
from sqlalchemy import select, update

from app.api.v1.dependencies import runtime
from app.core.errors import missing
from app.database.engine import timestamp, utcnow
from app.extractors.ocr import OCR_ID
from app.models.tables import ai_models
from app.schemas.output import AiModelInfo

router = APIRouter(prefix="/models", tags=["models"])


def payload(row, runner):
    data = {**row, "updated_at": timestamp(row["updated_at"])}
    if row["id"] == OCR_ID:
        data["loaded"] = runner.ocr_worker.loaded
    else:
        data["loaded"] = runner.text_models.loaded_id == row["id"]
        if row["model_type"] == "text_embed" and (files := runner.text_models.files(row["id"])):
            data.update(
                status="ready", local_path=str(files[0]), size_bytes=files[0].stat().st_size
            )
    return data


@router.get("", response_model=dict[str, list[AiModelInfo]])
def listing(request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        rows = (
            conn.execute(select(ai_models).order_by(ai_models.c.model_type, ai_models.c.id))
            .mappings()
            .all()
        )
    return {"items": [payload(row, state.runner) for row in rows]}


def change(request, model_id: str, **values):
    state = runtime(request)
    with state.db.write() as conn:
        row = (
            conn.execute(
                update(ai_models)
                .where(ai_models.c.id == model_id)
                .values(
                    updated_at=utcnow(),
                    **values,
                )
                .returning(ai_models)
            )
            .mappings()
            .first()
        )
        if row is None:
            raise missing("model")
    if values.get("loaded") is False:
        if model_id == OCR_ID:
            state.runner.ocr_worker.stop()
        else:
            state.runner.text_models.unload(model_id)
    return payload(row, state.runner)


@router.post("/{model_id}/enable", response_model=AiModelInfo)
def enable(model_id: str, request: Request):
    return change(request, model_id, enabled=True)


@router.post("/{model_id}/disable", response_model=AiModelInfo)
def disable(model_id: str, request: Request):
    return change(request, model_id, enabled=False, loaded=False)


@router.post("/{model_id}/unload", response_model=AiModelInfo)
def unload(model_id: str, request: Request):
    return change(request, model_id, loaded=False)
