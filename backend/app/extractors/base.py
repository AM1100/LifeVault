from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import BinaryIO

MAX_TEXT = 300_000
MAX_PDF_PAGES = 1_000


@dataclass
class Extraction:
    status: str = "ok"
    text: str = ""
    pages: list[dict] | None = None
    metadata: dict = field(default_factory=dict)
    thumbnail: bytes | None = None
    thumbnail_extension: str = ".webp"
    error: str | None = None


class BaseExtractor(ABC):
    @abstractmethod
    def extract(self, stream: BinaryIO) -> Extraction: ...
