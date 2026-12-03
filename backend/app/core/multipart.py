from python_multipart.multipart import parse_options_header
from starlette.datastructures import FormData
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request

from app.core.errors import ApiError


def upload_too_large() -> ApiError:
    return ApiError(413, "UPLOAD_TOO_LARGE", "An uploaded file exceeds the configured size limit.")


class UploadMultipartParser(MultiPartParser):
    def __init__(self, request: Request, max_file_bytes: int):
        super().__init__(request.headers, request.stream(), max_fields=1, max_part_size=256)
        self.max_file_bytes = max_file_bytes
        self.file_bytes = 0
        self.complete = False

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self.file_bytes = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            self.file_bytes += end - start
            if self.file_bytes > self.max_file_bytes:
                raise upload_too_large()
        super().on_part_data(data, start, end)

    def on_end(self) -> None:
        self.complete = True


async def upload_form(request: Request, max_file_bytes: int) -> FormData:
    content_type, _ = parse_options_header(request.headers.get("Content-Type"))
    if content_type != b"multipart/form-data":
        raise ApiError(400, "UPLOAD_INVALID_FORM", "Use multipart/form-data to upload files.")
    parser = UploadMultipartParser(request, max_file_bytes)
    try:
        form = await parser.parse()
    except MultiPartException as exc:
        raise ApiError(400, "UPLOAD_INVALID_FORM", "Invalid multipart upload.") from exc
    if not parser.complete:
        await form.close()
        raise ApiError(400, "UPLOAD_INVALID_FORM", "The multipart upload is incomplete.")
    return form
