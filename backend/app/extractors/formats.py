from io import BytesIO

from app.extractors.base import MAX_PDF_PAGES, MAX_TEXT, BaseExtractor, Extraction
from app.extractors.ooxml import OFFICE_TYPES, OfficeExtractor

TEXT_TYPES = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
}
CODE_TYPES = {
    ".py": "text/x-python",
    ".c": "text/x-c",
    ".cpp": "text/x-c++",
    ".js": "text/javascript",
    ".ts": "text/typescript",
    ".json": "application/json",
    ".sh": "text/x-shellscript",
    ".bash": "text/x-shellscript",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".toml": "application/toml",
    ".sql": "application/sql",
    ".html": "text/html",
    ".htm": "text/html",
    ".css": "text/css",
    ".go": "text/x-go",
    ".rs": "text/x-rust",
    ".java": "text/x-java-source",
    ".jsx": "text/jsx",
    ".tsx": "text/tsx",
    ".h": "text/x-c",
    ".hpp": "text/x-c++",
    ".ini": "text/plain",
    ".conf": "text/plain",
    ".xml": "application/xml",
}
IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def asset_type(extension: str, directory: str) -> tuple[str, str]:
    if extension in OFFICE_TYPES:
        return "documents", OFFICE_TYPES[extension]
    if extension == ".csv":
        return "documents", TEXT_TYPES[extension]
    if extension in TEXT_TYPES:
        category = "documents" if directory.split("/")[0].casefold() == "documents" else "notes"
        return category, TEXT_TYPES[extension]
    if extension in CODE_TYPES:
        return "code", CODE_TYPES[extension]
    if extension in IMAGE_TYPES:
        return "images", IMAGE_TYPES[extension]
    if extension == ".pdf":
        return "documents", "application/pdf"
    return "other", "application/octet-stream"


class TextExtractor(BaseExtractor):
    def extract(self, stream):
        data = stream.read(MAX_TEXT * 4 + 4)
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = data.decode(encoding, errors="replace").replace("\0", "\ufffd")
        return Extraction(text=text[:MAX_TEXT], metadata={"truncated": len(text) > MAX_TEXT})


class PdfExtractor(BaseExtractor):
    def extract(self, stream):
        from pypdf import PdfReader

        reader = PdfReader(stream)
        page_count = len(reader.pages)
        pages = []
        remaining = MAX_TEXT
        truncated = page_count > MAX_PDF_PAGES
        for index in range(min(page_count, MAX_PDF_PAGES)):
            text = reader.pages[index].extract_text() or ""
            text = text.encode("utf-8", errors="replace").decode("utf-8").replace("\0", "\ufffd")
            keep = text[:remaining]
            truncated |= len(keep) < len(text)
            pages.append({"page": index + 1, "text": keep})
            remaining -= len(keep) + 1
            if remaining <= 0:
                truncated |= index + 1 < page_count
                break
        body = "\n".join(page["text"] for page in pages)
        return Extraction(
            status="ok" if body.strip() else "no_text_extracted",
            text=body,
            pages=pages,
            metadata={"page_count": page_count, "truncated": truncated},
        )


EXIF_FIELDS = {
    271: "make",
    272: "model",
    274: "orientation",
    306: "datetime",
    33434: "exposure_time",
    33437: "f_number",
    34855: "iso",
    36867: "datetime_original",
    37386: "focal_length",
    42036: "lens_model",
}


class ImageExtractor(BaseExtractor):
    def extract(self, stream):
        from PIL import Image, ImageOps, features

        Image.MAX_IMAGE_PIXELS = 25_000_000
        with Image.open(stream, formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                return Extraction(status="failed", error="Image exceeds the pixel limit.")
            exif = image.getexif()
            exif_data = dict(exif)
            exif_data.update(exif.get_ifd(34665))
            selected = {
                name: str(exif_data[tag])[:256]
                for tag, name in EXIF_FIELDS.items()
                if tag in exif_data
            }
            metadata = {"width": image.width, "height": image.height, "exif": selected}
            thumbnail = ImageOps.exif_transpose(image)
            thumbnail.thumbnail((320, 320))
            thumbnail = thumbnail.convert("RGBA" if "A" in thumbnail.mode else "RGB")
            # Do not copy original EXIF or other embedded payloads to the cache.
            thumbnail.info.clear()
            out = BytesIO()
            webp = features.check("webp")
            thumbnail.save(out, format="WEBP" if webp else "PNG")
            return Extraction(
                metadata=metadata,
                thumbnail=out.getvalue(),
                thumbnail_extension=".webp" if webp else ".png",
            )


def extractor_for(extension: str) -> BaseExtractor | None:
    if extension in TEXT_TYPES or extension in CODE_TYPES:
        return TextExtractor()
    if extension in OFFICE_TYPES:
        return OfficeExtractor(extension)
    if extension == ".pdf":
        return PdfExtractor()
    if extension in IMAGE_TYPES:
        return ImageExtractor()
    return None
