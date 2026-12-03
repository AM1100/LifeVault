from fastapi import APIRouter, Request
from sqlalchemy import select, update

from app.api.v1.dependencies import runtime
from app.core.errors import missing
from app.database.engine import timestamp, utcnow
from app.models.tables import ai_models
from app.schemas.output import AiModelInfo

router = APIRouter(prefix="/models", tags=["models"])


def payload(row):
    return {**row, "updated_at": timestamp(row["updated_at"])}


@router.get("", response_model=dict[str, list[AiModelInfo]])
def listing(request: Request):
    with runtime(request).db.read() as conn:
        rows = conn.execute(
            select(ai_models).order_by(ai_models.c.model_type, ai_models.c.id)
        ).mappings()
        return {"items": [payload(row) for row in rows]}


def change(request, model_id: str, **values):
    with runtime(request).db.write() as conn:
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
        return payload(row)


@router.post("/{model_id}/enable", response_model=AiModelInfo)
def enable(model_id: str, request: Request):
    return change(request, model_id, enabled=True)


@router.post("/{model_id}/disable", response_model=AiModelInfo)
def disable(model_id: str, request: Request):
    return change(request, model_id, enabled=False, loaded=False)


@router.post("/{model_id}/unload", response_model=AiModelInfo)
def unload(model_id: str, request: Request):
    return change(request, model_id, loaded=False)
