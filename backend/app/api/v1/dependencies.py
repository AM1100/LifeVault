from typing import Annotated

from fastapi import Query, Request

Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]
FileType = Annotated[str | None, Query(max_length=100)]
SourceID = Annotated[str | None, Query(max_length=64)]
TagIDs = Annotated[str, Query(max_length=3200)]


def runtime(request: Request):
    return request.app.state
