from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest
from sqlalchemy import update

from app.extractors import ooxml
from app.extractors.formats import CODE_TYPES, asset_type, extractor_for
from app.models.tables import assets
from tests.conftest import API

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
PRESENTATION = "http://schemas.openxmlformats.org/presentationml/2006/main"
DRAWING = "http://schemas.openxmlformats.org/drawingml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"


def package(parts, path=None, *, compression=ZIP_DEFLATED):
    target = path if path is not None else BytesIO()
    with ZipFile(target, "w", compression=compression) as archive:
        for name, body in parts.items():
            archive.writestr(name, body)
    if path is None:
        target.seek(0)
    return target


def relationships(*relations):
    attrs = "".join(
        f'<Relationship Id="{identifier}" Type="{OFFICE_REL}/{kind}" Target="{target}"/>'
        for identifier, kind, target in relations
    )
    return f'<Relationships xmlns="{PACKAGE_REL}">{attrs}</Relationships>'


def office_parts(main, content_type, parts):
    manifest = (
        f'<Types xmlns="{CONTENT_TYPES}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/{main}" ContentType="{content_type}"/>'
        "</Types>"
    )
    return {
        "[Content_Types].xml": manifest,
        "_rels/.rels": relationships(("rId1", "officeDocument", main)),
        **parts,
    }


def word_document(text, *, header="", footer=""):
    word_parts = {
        "word/document.xml": (
            f'<w:document xmlns:w="{WORD}" xmlns:r="{OFFICE_REL}"><w:body>'
            f'<w:p><w:r><w:t>{text}</w:t></w:r><w:r><w:t xml:space="preserve"> continuation</w:t></w:r></w:p>'
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>TableMilestone</w:t></w:r></w:p></w:tc>"
            "</w:tr></w:tbl>"
            '<w:sectPr><w:headerReference w:type="default" r:id="rIdHeader"/>'
            '<w:footerReference w:type="default" r:id="rIdFooter"/></w:sectPr></w:body></w:document>'
        ),
        "word/_rels/document.xml.rels": relationships(
            ("rIdHeader", "header", "header1.xml"),
            ("rIdFooter", "footer", "footer1.xml"),
        ),
        "word/header1.xml": f'<w:hdr xmlns:w="{WORD}"><w:p><w:r><w:t>{header}</w:t></w:r></w:p></w:hdr>',
        "word/footer1.xml": f'<w:ftr xmlns:w="{WORD}"><w:p><w:r><w:t>{footer}</w:t></w:r></w:p></w:ftr>',
    }
    return office_parts(
        "word/document.xml",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
        word_parts,
    )


def workbook_parts():
    parts = {
        "xl/workbook.xml": (
            f'<workbook xmlns="{SHEET}" xmlns:r="{OFFICE_REL}"><sheets>'
            '<sheet name="First" sheetId="1" r:id="rFirst"/><sheet name="Second" '
            'sheetId="2" r:id="rSecond"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": relationships(
            ("rFirst", "worksheet", "worksheets/sheet2.xml"),
            ("rSecond", "worksheet", "worksheets/sheet1.xml"),
            ("rStrings", "sharedStrings", "sharedStrings.xml"),
        ),
        "xl/sharedStrings.xml": (
            f'<sst xmlns="{SHEET}"><si><r><t>Shared</t></r><r><t>Forecast</t></r>'
            '<rPh sb="0" eb="1"><t>IgnoredPhonetic</t></rPh></si></sst>'
        ),
        "xl/worksheets/sheet2.xml": (
            f'<worksheet xmlns="{SHEET}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
            '<c r="B1"><v>730125</v></c><c r="C1"><f>DoNotEvaluate()</f><v>461092</v></c>'
            "</row></sheetData></worksheet>"
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{SHEET}"><sheetData><row r="1"><c r="A1" t="inlineStr">'
            "<is><t>InlineBudget</t></is></c></row></sheetData></worksheet>"
        ),
    }
    return office_parts(
        "xl/workbook.xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
        parts,
    )


def slide_xml(text):
    return (
        f'<p:sld xmlns:p="{PRESENTATION}" xmlns:a="{DRAWING}"><p:cSld><p:spTree>'
        f"<p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>"
        "</p:spTree></p:cSld></p:sld>"
    )


def presentation_parts():
    parts = {
        "ppt/presentation.xml": (
            f'<p:presentation xmlns:p="{PRESENTATION}" xmlns:r="{OFFICE_REL}">'
            '<p:sldIdLst><p:sldId id="256" r:id="rFirst"/><p:sldId id="257" r:id="rSecond"/>'
            "</p:sldIdLst></p:presentation>"
        ),
        "ppt/_rels/presentation.xml.rels": relationships(
            ("rFirst", "slide", "slides/slide10.xml"),
            ("rSecond", "slide", "slides/slide2.xml"),
        ),
        "ppt/slides/slide2.xml": slide_xml("SecondDeckPlan"),
        "ppt/slides/slide10.xml": slide_xml("FirstDeckPlan"),
    }
    return office_parts(
        "ppt/presentation.xml",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
        parts,
    )


def test_ooxml_and_extended_text_index_search_and_download(vault):
    package(
        word_document("WordMilestone", header="TeamHeader", footer="TeamFooter"),
        vault.root / "notes.docx",
    )
    package(workbook_parts(), vault.root / "budget.xlsx")
    package(presentation_parts(), vault.root / "deck.pptx")
    (vault.root / "settings.yaml").write_text("mode: YAMLRuntimeSetting", encoding="utf-8")
    (vault.root / "task.sh").write_text("#!/bin/bash\nprintf ShellJobMarker", encoding="utf-8")
    (vault.root / "export.csv").write_text("name,amount\nCsvInvoice,31", encoding="utf-8")
    assert vault.scan(vault.register())["succeeded_files"] == 6
    records = {item["filename"]: item for item in vault.assets()}

    for name, marker in [
        ("notes.docx", "WordMilestone"),
        ("notes.docx", "TableMilestone"),
        ("notes.docx", "TeamHeader"),
        ("notes.docx", "TeamFooter"),
        ("budget.xlsx", "SharedForecast"),
        ("budget.xlsx", "730125"),
        ("budget.xlsx", "461092"),
        ("budget.xlsx", "InlineBudget"),
        ("settings.yaml", "YAMLRuntimeSetting"),
        ("task.sh", "ShellJobMarker"),
        ("export.csv", "CsvInvoice"),
    ]:
        assert vault.search(marker)["items"][0]["asset"]["id"] == records[name]["id"]
    assert vault.search("DoNotEvaluate")["total"] == 0
    assert vault.search("IgnoredPhonetic")["total"] == 0

    slides = vault.client.get(f"{API}/assets/{records['deck.pptx']['id']}/content").json()
    assert slides["content"] == "FirstDeckPlan\nSecondDeckPlan" and slides["page_count"] == 2
    assert vault.search("SecondDeckPlan")["items"][0]["matched_page"] == 2
    sheet = vault.client.get(f"{API}/assets/{records['budget.xlsx']['id']}/content").json()
    assert sheet["content"] == "SharedForecast\t730125\t461092\nInlineBudget"

    for name in ["notes.docx", "budget.xlsx", "deck.pptx", "export.csv"]:
        assert records[name]["category"] == "documents"
        assert records[name]["extraction_status"] == "ok"
    for name in ["notes.docx", "budget.xlsx", "deck.pptx"]:
        mime_type = ooxml.OFFICE_TYPES[Path(name).suffix]
        assert records[name]["mime_type"] == mime_type
        download = vault.client.get(f"{API}/assets/{records[name]['id']}/download")
        assert download.headers["Content-Type"] == mime_type
        assert download.content == (vault.root / name).read_bytes()
    assert records["settings.yaml"]["category"] == records["task.sh"]["category"] == "code"


def test_requested_extensions_use_text_extractors():
    suffixes = (
        ".sh .bash .yaml .yml .toml .sql .html .htm .css .go .rs .java .jsx .tsx .h .hpp "
        ".ini .conf .xml"
    ).split()
    for suffix in suffixes:
        assert asset_type(suffix, "") == ("code", CODE_TYPES[suffix])
        assert extractor_for(suffix).extract(BytesIO(b"Sample text")).text == "Sample text"
    assert asset_type(".csv", "") == ("documents", "text/csv")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_xml_rejects_dtds_before_expanding_entities(encoding):
    xml = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE document [<!ENTITY fixture "PrivateEntityMarker">]>'
        f'<w:document xmlns:w="{WORD}"><w:body><w:p><w:r><w:t>&fixture;</w:t></w:r>'
        "</w:p></w:body></w:document>"
    ).encode(encoding)
    result = extractor_for(".docx").extract(package({"word/document.xml": xml}))
    assert result.status == "failed" and result.text == ""
    assert "PrivateEntityMarker" not in result.error


def test_zip_entry_budget_and_corrupt_archives():
    zipped = package({f"item{index}.xml": "<entry/>" for index in range(ooxml.MAX_ENTRIES + 1)})
    assert (
        extractor_for(".docx").extract(zipped).error == "Office package exceeds extraction limits."
    )
    damaged = package(word_document("WordMilestone"), compression=ZIP_STORED)
    bad_crc = BytesIO(damaged.getvalue().replace(b"WordMilestone", b"WordCorrupted", 1))
    assert extractor_for(".docx").extract(bad_crc).status == "failed"
    stored_media = package(
        {**word_document("ValidDocument"), "word/media/image.bin": b"ValidMedia"},
        compression=ZIP_STORED,
    )
    bad_media = BytesIO(stored_media.getvalue().replace(b"ValidMedia", b"FaultMedia", 1))
    assert extractor_for(".docx").extract(bad_media).status == "failed"
    assert extractor_for(".docx").extract(BytesIO(b"not a zip")).status == "failed"


def test_zip_bomb_failure_isolated_from_healthy_indexing(vault):
    parts = word_document("MustNotAppear")
    # Quietly hiding the large payload in an XML part we never open must still fail admission.
    parts["word/media/oversized.bin"] = b"x" * ooxml.MAX_EXPANDED_BYTES
    package(parts, vault.root / "oversized.docx")
    assert (vault.root / "oversized.docx").stat().st_size < vault.config.max_bytes
    (vault.root / "safe.yaml").write_text("value: SafeSibling", encoding="utf-8")
    assert vault.scan(vault.register())["failed_files"] == 1
    items = {item["filename"]: item for item in vault.assets()}
    assert (
        items["oversized.docx"]["extraction_status"]
        == items["oversized.docx"]["index_status"]
        == "failed"
    )
    assert vault.search("MustNotAppear")["total"] == 0
    assert vault.search("SafeSibling")["total"] == 1


def test_ooxml_text_row_and_sheet_limits(monkeypatch):
    monkeypatch.setattr(ooxml, "MAX_TEXT", 30)
    limited = extractor_for(".docx").extract(package(word_document("ExtendedWord" * 30)))
    assert len(limited.text) == 30 and limited.metadata["truncated"]

    monkeypatch.setattr(ooxml, "MAX_TEXT", 200)
    monkeypatch.setattr(ooxml, "MAX_ROWS_PER_SHEET", 1)
    monkeypatch.setattr(ooxml, "MAX_SHEETS", 1)
    parts = workbook_parts()
    parts["xl/worksheets/sheet2.xml"] = parts["xl/worksheets/sheet2.xml"].replace(
        "</sheetData>", '<row r="2"><c t="inlineStr"><is><t>LateRow</t></is></c></row></sheetData>'
    )
    limited = extractor_for(".xlsx").extract(package(parts))
    assert limited.status == "ok" and limited.metadata == {"truncated": True, "sheet_count": 2}
    assert "SharedForecast" in limited.text and "LateRow" not in limited.text
    assert "InlineBudget" not in limited.text


def test_existing_unsupported_document_is_reindexed_without_touching_file(vault):
    package(word_document("ExistingOfficeIndex"), vault.root / "present.docx")
    source = vault.register()
    vault.scan(source)
    [item] = vault.assets()
    with vault.client.app.state.db.write() as conn:
        conn.execute(
            update(assets)
            .where(assets.c.id == item["id"])
            .values(
                category="other",
                mime_type="application/octet-stream",
                extraction_status="unsupported",
            )
        )
    job = vault.scan(source)
    assert job["processed_files"] == 1
    [indexed] = vault.assets()
    assert indexed["id"] == item["id"] and indexed["category"] == "documents"
    assert indexed["extraction_status"] == "ok"
