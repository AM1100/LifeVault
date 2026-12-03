import logging
import math
import os
from contextlib import closing
from importlib.util import find_spec
from multiprocessing.reduction import recv_handle
from threading import RLock

from app.extractors.base import MAX_TEXT, Extraction
from app.extractors.formats import PdfExtractor
from app.extractors.worker import ParseWorker

OCR_ID = "rapidocr-ppocrv4"
DPI_SCALE = 150 / 72
MAX_PAGES = 12
MAX_PIXELS = 12_000_000


def installed() -> bool:
    return all(find_spec(name) is not None for name in ("rapidocr_onnxruntime", "pypdfium2"))


def recognize_image(engine, image) -> str:
    import numpy as np

    if image.width * image.height > MAX_PIXELS:
        raise ValueError("Image exceeds OCR pixel limit.")
    pixels = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
    lines, _ = engine(pixels)
    if not lines:
        return ""
    text = "\n".join(str(line[1]) for line in lines)
    return text.encode("utf-8", "replace").decode("utf-8").replace("\0", "\ufffd")[:MAX_TEXT]


def recognize_pdf(engine, stream) -> Extraction:
    import pypdfium2

    native = PdfExtractor().extract(stream)
    stream.seek(0)
    existing = {page["page"]: page["text"] for page in native.pages or []}
    pages = []
    matched = False
    with closing(pypdfium2.PdfDocument(stream)) as document:
        for index in range(min(len(document), MAX_PAGES)):
            with closing(document[index]) as page:
                width, height = page.get_size()
                if math.ceil(width * DPI_SCALE) * math.ceil(height * DPI_SCALE) > MAX_PIXELS:
                    raise ValueError("PDF page exceeds OCR pixel limit.")
                with closing(page.render(scale=DPI_SCALE)) as bitmap:
                    recognized = recognize_image(engine, bitmap.to_pil())
            native_page = existing.pop(index + 1, "").strip()
            matched |= bool(recognized)
            page_text = "\n".join(
                dict.fromkeys(value for value in (native_page, recognized) if value)
            )
            pages.append({"page": index + 1, "text": page_text})
    pages.extend({"page": index, "text": value} for index, value in sorted(existing.items()))
    remaining = MAX_TEXT
    for page in pages:
        page["text"] = page["text"][: max(0, remaining)]
        remaining -= len(page["text"]) + 1
    body = "\n".join(page["text"] for page in pages)[:MAX_TEXT]
    source = (
        "mixed" if native.text.strip() and matched else "native" if native.text.strip() else "ocr"
    )
    return Extraction(text=body, pages=pages, metadata={"text_source": source})


def ocr_loop(channel) -> None:
    logging.disable(logging.CRITICAL)
    os.environ["ORT_NUM_THREADS"] = "2"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    from PIL import Image

    engine = None
    with channel:
        while True:
            try:
                extension = channel.recv()
                fd = recv_handle(channel)
            except (EOFError, OSError):
                return
            try:
                with os.fdopen(fd, "rb") as stream:
                    if engine is None:
                        import cv2
                        from rapidocr_onnxruntime import RapidOCR

                        cv2.setNumThreads(1)
                        engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=2)
                    if extension == ".pdf":
                        result = recognize_pdf(engine, stream)
                    else:
                        with Image.open(stream, formats=["JPEG", "PNG", "WEBP"]) as image:
                            result = Extraction(
                                text=recognize_image(engine, image), metadata={"text_source": "ocr"}
                            )
            except Exception:
                result = Extraction(status="failed", error="OCR could not read the document.")
            channel.send(result)


class OCRWorker(ParseWorker):
    def __init__(self, timeout: int):
        super().__init__(timeout, worker=ocr_loop)
        self.lock = RLock()
        self.loaded = False

    def extract(self, stream, extension, check_cancel):
        with self.lock:
            result = super().extract(stream, extension, check_cancel)
            if result.status == "ok":
                self.loaded = True
            return result

    def stop(self):
        with self.lock:
            super().stop()
            self.loaded = False
