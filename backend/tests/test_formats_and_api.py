from io import BytesIO
from time import sleep

from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)
from sqlalchemy import text

from app.extractors import worker
from app.extractors.worker import ParseWorker
from tests.conftest import API


def pdf_image_or_text(path, pages):
    writer = PdfWriter()
    for value in pages:
        page = writer.add_blank_page(width=300, height=300)
        if value:
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            page[NameObject("/Resources")] = DictionaryObject(
                {
                    NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
                }
            )
            content = DecodedStreamObject()
            content.set_data(f"BT /F1 12 Tf 12 200 Td ({value}) Tj ET".encode())
            page.replace_contents(content)
    writer.write(path)


def test_pdf_page_metadata_scanned_pdf_and_range(vault):
    pdf = vault.root / "article.pdf"
    pdf_image_or_text(pdf, ["First page", "Second page turbocharger"])
    pdf_image_or_text(vault.root / "scan.pdf", [None])
    source = vault.register()
    assert vault.scan(source)["failed_files"] == 0
    assets = {item["filename"]: item for item in vault.assets(file_type=".pdf")}
    assert assets["scan.pdf"]["extraction_status"] == "no_text_extracted"
    assert assets["article.pdf"]["extraction_status"] == "ok"
    article = assets["article.pdf"]["id"]
    details = vault.client.get(f"{API}/assets/{article}").json()
    assert details["metadata"]["page_count"] == 2
    content = vault.client.get(f"{API}/assets/{article}/content").json()
    assert content == {
        "content": "First page\nSecond page turbocharger",
        "truncated": False,
        "page_count": 2,
        "extraction_status": "ok",
    }
    hit = vault.search("turbocharger")["items"][0]
    assert hit["matched_page"] == 2 and "<mark>turbocharger</mark>" in hit["snippet"]
    preview = vault.client.get(f"{API}/assets/{article}/preview", headers={"Range": "bytes=0-4"})
    assert preview.status_code == 206 and preview.content == b"%PDF-"
    assert preview.headers["content-disposition"].startswith("inline")
    assert preview.headers["content-range"].startswith("bytes 0-4/")
    assert preview.headers["content-type"] == "application/pdf"
    assert (
        vault.client.get(
            f"{API}/assets/{article}/preview", headers={"Range": "bytes=999999-"}
        ).status_code
        == 416
    )
    download = vault.client.get(f"{API}/assets/{article}/download")
    assert download.headers["content-disposition"].startswith("attachment")
    assert download.content == pdf.read_bytes()
    assert vault.client.get(f"{API}/assets/{article}/thumbnail").status_code == 404


def test_image_exif_thumbnail_preview_and_failure_isolation(vault):
    image_file = vault.root / "camera.jpg"
    image = Image.new("RGB", (640, 480), "orange")
    exif = Image.Exif()
    exif[272] = "LifeVault Test Camera"
    image.save(image_file, exif=exif)
    (vault.root / "large.txt").write_bytes(b"x" * (vault.config.max_bytes + 1))
    (vault.root / "broken.png").write_bytes(b"malformed bytes")
    (vault.root / "empty.txt").touch()
    (vault.root / "sample.c").write_text('char *marker = "CodeOnly";')
    stats = vault.scan(vault.register())
    assert stats["failed_files"] == 2 and stats["succeeded_files"] == 3
    records = {item["filename"]: item for item in vault.assets()}
    for name in ("large.txt", "broken.png"):
        assert records[name]["extraction_status"] == "failed"
    assert records["empty.txt"]["extraction_status"] == "ok"
    assert vault.search("CodeOnly")["total"] == 1
    camera = records["camera.jpg"]["id"]
    details = vault.client.get(f"{API}/assets/{camera}").json()
    assert details["metadata"] == {
        "width": 640,
        "height": 480,
        "exif": {"model": "LifeVault Test Camera"},
    }
    thumbnail = vault.client.get(f"{API}/assets/{camera}/thumbnail")
    assert thumbnail.status_code == 200 and thumbnail.headers["content-type"] in {
        "image/webp",
        "image/png",
    }
    with Image.open(BytesIO(thumbnail.content)) as thumb:
        assert thumb.size == (320, 240) and len(thumb.getexif()) == 0
    assert vault.client.get(f"{API}/assets/{camera}/preview").content == image_file.read_bytes()
    code_id = records["sample.c"]["id"]
    assert vault.client.get(f"{API}/assets/{code_id}/preview").status_code == 415


def hang_parser(_channel):
    sleep(10)


def test_parse_timeout_stops_the_child_process(tmp_path, monkeypatch):
    source = tmp_path / "source.txt"
    source.write_text("test")
    monkeypatch.setattr(worker, "parse_loop", hang_parser)
    parser = ParseWorker(timeout=1)
    try:
        with source.open("rb") as stream:
            result = parser.extract(stream, ".txt", lambda: None)
        assert result.status == "failed" and "time limit" in result.error
        assert parser.process is None
    finally:
        parser.stop()


def test_settings_tags_and_stats_endpoints(vault):
    client, headers = vault.client, vault.csrf
    initial = client.get(f"{API}/settings").json()
    assert initial["theme"] == "dark"
    assert initial["index_max_workers"] == 1 and initial["version"] == "0.4.1-rc.1"
    (vault.root / "alpha.txt").write_text("alpha beta")
    (vault.root / "beta.md").write_text("alpha gamma")
    source = vault.register()
    vault.scan(source)
    assert client.get(f"{API}/sources").json()["items"][0]["asset_count"] == 2
    assert client.get(f"{API}/sources/{source}").json()["id"] == source
    first, second = (item["id"] for item in vault.assets(sort_by="name", sort_order="asc"))
    tags = [
        client.post(f"{API}/tags", headers=headers, json={"name": name, "color": "#123456"}).json()[
            "id"
        ]
        for name in ("Alpha", "Beta")
    ]
    assert client.post(f"{API}/tags", headers=headers, json={"name": "Alpha"}).status_code == 409
    assert (
        client.patch(f"{API}/tags/{tags[0]}", headers=headers, json={"name": "Renamed"}).status_code
        == 200
    )
    batch = client.post(
        f"{API}/assets/batch/tags",
        headers=headers,
        json={
            "asset_ids": [first, second],
            "tag_id": tags[0],
            "action": "add",
        },
    )
    assert batch.json() == {"updated": 2}
    assert (
        client.put(
            f"{API}/assets/{first}/tags", headers=headers, json={"tag_ids": tags}
        ).status_code
        == 200
    )
    assert [item["id"] for item in vault.assets(tag_ids=",".join(tags))] == [first]
    assert vault.search("alpha", tag_ids=",".join(tags))["total"] == 1
    assert client.get(f"{API}/assets/{first}").status_code == 200
    overview = client.get(f"{API}/stats").json()
    assert overview["total_assets"] == 2 and overview["by_category"]["notes"] == 2
    assert (
        overview["recent_accessed"][0]["id"] == first
        and overview["recent_jobs"][0]["source_id"] == source
    )
    assert (
        client.get(
            f"{API}/jobs", params={"source_id": source, "status": "completed", "job_type": "scan"}
        ).json()["total"]
        == 1
    )
    assert (
        client.patch(
            f"{API}/settings",
            headers=headers,
            json={
                "theme": "light",
                "default_view_mode": "grid",
                "exclude_patterns_global": ["beta.*"],
            },
        ).json()["theme"]
        == "light"
    )
    assert vault.search("gamma")["total"] == 0 and (vault.root / "beta.md").exists()
    assert client.delete(f"{API}/tags/{tags[1]}", headers=headers).status_code == 204
    assert client.get(f"{API}/tags").json()["items"][0]["asset_count"] == 1
    assert (
        client.patch(
            f"{API}/sources/{source}", headers=headers, json={"enabled": False}
        ).status_code
        == 200
    )
    assert vault.search("alpha")["total"] == 0
    assert (
        client.post(
            f"{API}/sources/{source}/scan", headers=headers, json={"mode": "full"}
        ).status_code
        == 403
    )
    assert (
        client.patch(f"{API}/sources/{source}", headers=headers, json={"enabled": True}).status_code
        == 200
    )
    assert vault.search("alpha")["total"] == 1
    assert client.delete(f"{API}/sources/{source}", headers=headers).status_code == 204
    assert client.get(f"{API}/assets/{first}").status_code == 404
    assert (vault.root / "alpha.txt").exists()


def test_sqlite_pragmas_and_migration(vault):
    with vault.client.app.state.db.read() as conn:
        expected = {
            "journal_mode": "wal",
            "synchronous": 1,
            "foreign_keys": 1,
            "busy_timeout": 5000,
            "temp_store": 2,
        }
        for key, value in expected.items():
            assert conn.exec_driver_sql(f"PRAGMA {key}").scalar() == value
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0007"
        assert "unicode61" in conn.scalar(
            text(
                "SELECT sql FROM sqlite_master WHERE name = 'assets_fts'",
            )
        )


def test_disposition_sanitizes_original_name_for_download_and_inline_preview(vault):
    from urllib.parse import unquote

    filename = '测试"\r\nInjected: 1.pdf'
    original = vault.root / filename
    pdf_image_or_text(original, ["Safe PDF"])
    vault.scan(vault.register())
    item = vault.assets()[0]
    for route, kind in (("preview", "inline"), ("download", "attachment")):
        response = vault.client.get(f"{API}/assets/{item['id']}/{route}")
        assert response.status_code == 200 and response.content == original.read_bytes()
        header = response.headers["content-disposition"]
        assert header.startswith(f'{kind}; filename="__')
        assert "\r" not in header and "\n" not in header
        fallback, extended = header.split("; filename*=UTF-8''", maxsplit=1)
        assert fallback.count('"') == 2
        assert unquote(extended) == "测试___Injected: 1.pdf"
        assert "injected" not in response.headers
        assert response.headers["x-frame-options"] == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in response.headers["content-security-policy"]


def test_page_limit_applies_to_assets_search_and_jobs(vault):
    for route, params in (("assets", {}), ("search", {"q": "example"}), ("jobs", {})):
        for page, status in ((1_000, 200), (1_001, 422), (1_000_000, 422)):
            response = vault.client.get(
                f"{API}/{route}",
                params={**params, "page": page, "page_size": 100},
            )
            assert response.status_code == status
            if status == 422:
                assert response.json()["error"]["details"]["fields"] == ["page"]


def test_alembic_autogenerate_preserves_fts_tables(vault):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with vault.client.app.state.db.read() as conn:
        config.attributes["connection"] = conn
        command.check(config)
