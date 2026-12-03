"""Bounded, read-only text extraction from Office Open XML packages."""

import posixpath
import re
from collections.abc import Iterator
from io import SEEK_END
from struct import Struct
from typing import BinaryIO
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as DeflateError

from app.extractors.base import MAX_TEXT, BaseExtractor, Extraction

OFFICE_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

MAX_ENTRIES = 1_024
MAX_PACKAGE_BYTES = 32 * 1024 * 1024
MAX_DIRECTORY_BYTES = 1024 * 1024
MAX_EXPANDED_BYTES = 16 * 1024 * 1024
MAX_XML_ELEMENTS = 180_000
MAX_XML_DEPTH = 80
MAX_SHARED_STRINGS = 50_000
MAX_SHEETS = 24
MAX_ROWS_PER_SHEET = 1_000
MAX_CELLS = 24_000
MAX_SLIDES = 240
READ_SIZE = 64 * 1024

EOCD = Struct("<4sHHHHIIH")
EOCD_MAGIC = b"PK\x05\x06"
HEADERS_FOOTERS = re.compile(r"word/(header|footer)([0-9]+)\.xml")
WORKSHEETS = re.compile(r"xl/worksheets/sheet([0-9]+)\.xml")
SLIDES = re.compile(r"ppt/slides/slide([0-9]+)\.xml")


class InvalidOffice(ValueError):
    pass


class OfficeLimit(InvalidOffice):
    pass


def check_directory(stream: BinaryIO) -> int:
    """Bound the directory before ZipFile allocates its entry table."""
    package_size = stream.seek(0, SEEK_END)
    if package_size > MAX_PACKAGE_BYTES:
        raise OfficeLimit
    stream.seek(max(0, package_size - (65_535 + EOCD.size)))
    tail_offset = stream.tell()
    tail = stream.read()
    position = tail.rfind(EOCD_MAGIC)
    while position >= 0:
        if position + EOCD.size <= len(tail):
            _, disk, start_disk, disk_count, count, size, offset, comment = EOCD.unpack_from(
                tail, position
            )
            if position + EOCD.size + comment == len(tail):
                if count > MAX_ENTRIES or size > MAX_DIRECTORY_BYTES:
                    raise OfficeLimit
                if (
                    disk
                    or start_disk
                    or disk_count != count
                    or offset + size != tail_offset + position
                ):
                    raise InvalidOffice
                return count
        position = tail.rfind(EOCD_MAGIC, 0, position)
    raise InvalidOffice


class OfficeTreeBuilder(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.elements = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.elements += 1
        if self.depth > MAX_XML_DEPTH or self.elements > MAX_XML_ELEMENTS or len(attrs) > 128:
            raise OfficeLimit
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, name, public_id, system_id):
        # Office parts need no DTDs. Reject the declaration before expanding entities.
        raise InvalidOffice


class OfficePackage:
    def __init__(self, archive: ZipFile, expected_count: int):
        entries = archive.infolist()
        if (
            len(entries) > MAX_ENTRIES
            or sum(item.file_size for item in entries) > MAX_EXPANDED_BYTES
        ):
            raise OfficeLimit
        self.archive = archive
        self.parts = {item.filename: item for item in entries}
        if len(self.parts) != len(entries) or len(entries) != expected_count:
            raise InvalidOffice
        for item in entries:
            if (
                item.orig_filename != item.filename
                or item.flag_bits & 1
                or item.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
                or item.filename.startswith("/")
                or "\\" in item.filename
                or ".." in item.filename.split("/")
            ):
                raise InvalidOffice
        self.remaining = MAX_EXPANDED_BYTES
        self.checked = set()

    def blocks(self, path: str) -> Iterator[bytes]:
        item = self.parts.get(path)
        if item is None:
            raise InvalidOffice
        size = 0
        with self.archive.open(item) as stream:
            while block := stream.read(min(READ_SIZE, self.remaining + 1)):
                size += len(block)
                self.remaining -= len(block)
                if self.remaining < 0 or size > item.file_size:
                    raise OfficeLimit
                yield block
        if size != item.file_size:
            raise InvalidOffice
        self.checked.add(path)

    def xml(self, path: str, root_name: str) -> ET.Element:
        parser = ET.XMLParser(target=OfficeTreeBuilder())
        for block in self.blocks(path):
            parser.feed(block)
        root = parser.close()
        if local(root.tag) != root_name:
            raise InvalidOffice
        return root

    def verify_remaining(self) -> None:
        # ZIP integrity checks are performed while reading each entry, including unused media.
        for path in self.parts.keys() - self.checked:
            for _ in self.blocks(path):
                pass

    def numbered(self, pattern: re.Pattern) -> list[str]:
        found = [
            (match.groups(), name) for name in self.parts if (match := pattern.fullmatch(name))
        ]
        return [
            name
            for groups, name in sorted(
                found, key=lambda item: (*item[0][:-1], int(item[0][-1]), item[1])
            )
        ]

    def ordered(
        self, owner: str, root: str, item_name: str, kind: str, pattern: re.Pattern
    ) -> list[str]:
        if owner not in self.parts:
            return self.numbered(pattern)
        items = list(elements(self.xml(owner, root), item_name))
        if not items:
            return []
        base, filename = posixpath.split(owner)
        refs = self.xml(f"{base}/_rels/{filename}.rels", "Relationships")
        refs_by_id = {row.attrib["Id"]: row.attrib for row in elements(refs, "Relationship")}
        names = []
        for element in items:
            relationship_id = next(
                (
                    value
                    for key, value in element.attrib.items()
                    if key.startswith("{") and local(key) == "id"
                ),
                None,
            )
            if relationship_id is None or relationship_id not in refs_by_id:
                raise InvalidOffice
            ref = refs_by_id[relationship_id]
            if ref.get("TargetMode", "").casefold() == "external":
                continue
            if ref.get("Type", "").rsplit("/", 1)[-1] not in {"", kind}:
                continue
            target = ref["Target"]
            if not target or target.startswith("//") or any(char in target for char in ":?#\\"):
                raise InvalidOffice
            name = posixpath.normpath(target[1:] if target.startswith("/") else f"{base}/{target}")
            if not pattern.fullmatch(name) or name not in self.parts or name in names:
                raise InvalidOffice
            names.append(name)
        return names


def local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def elements(root: ET.Element, name: str) -> Iterator[ET.Element]:
    return (element for element in root.iter() if local(element.tag) == name)


def run_text(root: ET.Element) -> str:
    def pieces(node: ET.Element) -> Iterator[str]:
        for child in node:
            name = local(child.tag)
            if name == "t" and child.text:
                yield child.text
            elif name in {"tab", "br", "cr"}:
                yield "\t" if name == "tab" else "\n"
            elif name not in {"p", "rPh"}:
                yield from pieces(child)

    return "".join(pieces(root))


def paragraphs(root: ET.Element) -> Iterator[str]:
    found = False
    for paragraph in elements(root, "p"):
        found = True
        yield run_text(paragraph)
    if not found:
        yield run_text(root)


class Output:
    def __init__(self):
        self.parts = []
        self.remaining = MAX_TEXT
        self.truncated = False

    def append(self, value: str, *, separator="\n", keep_empty=False) -> str:
        if not value and not keep_empty:
            return ""
        prefix = separator if self.parts else ""
        available = max(0, self.remaining - len(prefix))
        kept = value[:available]
        chunk = (prefix + kept)[: self.remaining]
        self.parts.append(chunk)
        self.remaining -= len(chunk)
        self.truncated |= len(chunk) < len(prefix) + len(value)
        return kept

    def result(self, *, metadata=None, pages=None) -> Extraction:
        text = "".join(self.parts)
        return Extraction(
            status="ok" if text.strip() else "no_text_extracted",
            text=text,
            pages=pages,
            metadata={"truncated": self.truncated, **(metadata or {})},
        )


def extract_word(package: OfficePackage) -> Extraction:
    output = Output()
    for filename, root in [
        ("word/document.xml", "document"),
        *(
            (name, "hdr" if HEADERS_FOOTERS.fullmatch(name)[1] == "header" else "ftr")
            for name in package.numbered(HEADERS_FOOTERS)
        ),
    ]:
        for paragraph in paragraphs(package.xml(filename, root)):
            output.append(paragraph)
            if output.truncated:
                return output.result()
    return output.result()


def cell_text(cell: ET.Element, shared: list[str], clipped: bool) -> str:
    kind = cell.get("t")
    if kind == "inlineStr":
        return run_text(cell)
    value = next(((child.text or "") for child in cell if local(child.tag) == "v"), "")
    if not value:
        return ""
    if kind == "s":
        index = int(value)
        if 0 <= index < len(shared):
            return shared[index]
        if not clipped or index < 0:
            raise InvalidOffice
        return ""
    if kind == "b":
        return {"0": "FALSE", "1": "TRUE"}.get(value, "")
    return value


def extract_workbook(package: OfficePackage) -> Extraction:
    shared = []
    clipped = False
    if "xl/sharedStrings.xml" in package.parts:
        for item in elements(package.xml("xl/sharedStrings.xml", "sst"), "si"):
            if len(shared) == MAX_SHARED_STRINGS:
                clipped = True
                break
            shared.append(run_text(item))
    names = package.ordered("xl/workbook.xml", "workbook", "sheet", "worksheet", WORKSHEETS)
    if not names and "xl/workbook.xml" not in package.parts:
        raise InvalidOffice
    output = Output()
    output.truncated = clipped or len(names) > MAX_SHEETS
    remaining_cells = MAX_CELLS
    for filename in names[:MAX_SHEETS]:
        if not output.remaining or not remaining_cells:
            output.truncated = True
            break
        worksheet = package.xml(filename, "worksheet")
        for row_number, row in enumerate(elements(worksheet, "row")):
            if row_number == MAX_ROWS_PER_SHEET or not output.remaining or not remaining_cells:
                output.truncated = True
                break
            separator = "\n"
            for cell in (child for child in row if local(child.tag) == "c"):
                if not output.remaining or not remaining_cells:
                    output.truncated = True
                    break
                remaining_cells -= 1
                if value := cell_text(cell, shared, clipped):
                    output.append(value, separator=separator)
                    separator = "\t"
    return output.result(metadata={"sheet_count": len(names)})


def extract_presentation(package: OfficePackage) -> Extraction:
    names = package.ordered("ppt/presentation.xml", "presentation", "sldId", "slide", SLIDES)
    if not names and "ppt/presentation.xml" not in package.parts:
        raise InvalidOffice
    output = Output()
    output.truncated = len(names) > MAX_SLIDES
    pages = []
    for index, filename in enumerate(names[:MAX_SLIDES], 1):
        if not output.remaining:
            output.truncated = True
            break
        slide = "\n".join(filter(None, paragraphs(package.xml(filename, "sld"))))
        pages.append({"page": index, "text": output.append(slide, keep_empty=True)})
    return output.result(metadata={"page_count": len(names)}, pages=pages)


class OfficeExtractor(BaseExtractor):
    def __init__(self, extension: str):
        self.extension = extension

    def extract(self, stream: BinaryIO) -> Extraction:
        try:
            count = check_directory(stream)
            with ZipFile(stream) as archive:
                package = OfficePackage(archive, count)
                extract = {
                    ".docx": extract_word,
                    ".xlsx": extract_workbook,
                    ".pptx": extract_presentation,
                }[self.extension]
                result = extract(package)
                package.verify_remaining()
                return result
        except OfficeLimit:
            return Extraction(status="failed", error="Office package exceeds extraction limits.")
        except (
            BadZipFile,
            DeflateError,
            ET.ParseError,
            EOFError,
            LookupError,
            OSError,
            ValueError,
        ):
            return Extraction(status="failed", error="Office package is invalid or corrupt.")
