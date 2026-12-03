import csv
from io import StringIO
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.api.v1.dependencies import runtime
from app.schemas.output import DuplicatesResponse
from app.services import duplicates

router = APIRouter(prefix="/duplicates", tags=["duplicates"])


@router.get("", response_model=DuplicatesResponse)
def listing(request: Request):
    state = runtime(request)
    with state.db.read() as conn:
        return duplicates.report(conn, state.guard.upload_root)


def csv_cell(value: str) -> str:
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


@router.get("/export")
def export(request: Request, format: Literal["json", "csv"] = "json"):
    report = listing(request)
    headers = {"Content-Disposition": f'attachment; filename="lifevault-duplicates.{format}"'}
    if format == "json":
        return JSONResponse(report, headers=headers)
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        (
            "sha256",
            "size_bytes",
            "count",
            "reclaimable_bytes",
            "asset_id",
            "relative_path",
            "recommended_keep",
        )
    )
    for group in report["groups"]:
        for asset in group["assets"]:
            writer.writerow(
                (
                    group["sha256"],
                    group["size_bytes"],
                    group["count"],
                    group["reclaimable_bytes"],
                    asset["id"],
                    csv_cell(asset["relative_path"]),
                    asset["id"] == group["recommended_keep_id"],
                )
            )
    return Response(output.getvalue(), media_type="text/csv", headers=headers)
