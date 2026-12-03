from time import monotonic, sleep

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select

from app.ai.embedder import BUILTIN_ID
from app.extractors.ocr import OCR_ID
from app.models.tables import asset_chunks, asset_contents, asset_embeddings
from tests.conftest import API


def embed(vault, source_id):
    response = vault.client.post(f"{API}/sources/{source_id}/embed", headers=vault.csrf)
    assert response.status_code == 202, response.text
    job = vault.wait(response.json()["id"])
    assert (job["job_type"], job["status"]) == ("embed_text", "completed"), job


def vectors(vault, asset_id):
    with vault.client.app.state.db.read() as conn:
        return (
            conn.execute(
                select(asset_embeddings).where(
                    asset_embeddings.c.asset_id == asset_id,
                )
            )
            .mappings()
            .all()
        )


def test_embed_chunk_blob_and_vector_invalidation(vault):
    path = vault.root / "long.txt"
    path.write_text("电机驱动芯片 " * 120 + "turntable")
    (vault.root / "keeper.txt").write_text("保留")
    source = vault.register()
    vault.scan(source)
    item = next(item for item in vault.assets() if item["filename"] == path.name)
    # The ordinary scan emits a background embedding job without a separate API call.
    deadline = monotonic() + 10
    while not vectors(vault, item["id"]) and monotonic() < deadline:
        sleep(0.04)
    originals = vectors(vault, item["id"])
    assert len(originals) >= 2
    assert all(row["model_id"] == BUILTIN_ID and row["dim"] == 384 for row in originals)
    assert all(
        np.isclose(np.linalg.norm(np.frombuffer(row["vector_blob"], dtype="<f4")), 1)
        for row in originals
    )
    with vault.client.app.state.db.read() as conn:
        pieces = (
            conn.execute(
                select(asset_chunks.c.text_content)
                .where(
                    asset_chunks.c.asset_id == item["id"],
                )
                .order_by(asset_chunks.c.chunk_index)
            )
            .scalars()
            .all()
        )
    assert len(pieces[0]) == 500 and pieces[0][-80:] == pieces[1][:80]

    path.write_text("后续用于光学测量的样品")
    vault.scan(source)
    embed(vault, source)
    refreshed = vectors(vault, item["id"])
    assert len(refreshed) == 1 and refreshed[0]["content_hash"] != originals[0]["content_hash"]
    path.unlink()
    vault.scan(source)
    assert vectors(vault, item["id"]) == []
    with vault.client.app.state.db.read() as conn:
        assert (
            conn.scalar(select(asset_chunks.c.id).where(asset_chunks.c.asset_id == item["id"]))
            is None
        )


def test_search_modes_explanations_and_disabled_model_fallback(vault):
    (vault.root / "motors.txt").write_text("电机驱动芯片与马达控制", encoding="utf-8")
    (vault.root / "apple.txt").write_text("苹果与樱桃", encoding="utf-8")
    source = vault.register()
    vault.scan(source)
    embed(vault, source)
    response = vault.client.get(f"{API}/search", params={"q": "电机"})
    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "hybrid"
    for mode in ("hybrid", "keyword", "semantic"):
        found = vault.search("电机", mode=mode)
        assert found["mode_used"] == mode, found
        item = found["items"][0]
        assert item["asset"]["filename"] == "motors.txt"
        explanation = item["explanation"]
        assert explanation["match_type"] == mode
        assert set(explanation["matched_terms"]) == {"电机"}
        assert 0 <= explanation["keyword_score"] <= 1
        assert 0 <= explanation["semantic_score"] <= 1
    paused = vault.client.post(f"{API}/models/{BUILTIN_ID}/unload", headers=vault.csrf)
    assert paused.status_code == 200 and not paused.json()["loaded"]
    disabled = vault.client.post(f"{API}/models/{BUILTIN_ID}/disable", headers=vault.csrf)
    assert disabled.status_code == 200
    for mode in ("hybrid", "semantic"):
        results = vault.search("电机", mode=mode)
        assert (results["mode_used"], results["fallback_used"], results["fallback_reason"]) == (
            "keyword_fallback",
            True,
            "no_embedding_model_enabled",
        )
        assert results["items"][0]["explanation"]["match_type"] == "keyword"


def test_history_setting_and_authenticated_clear(vault):
    vault.search("first query")
    history = f"{API}/search/history"
    assert vault.client.get(history).json()["items"][0]["query"] == "first query"
    settings = vault.client.patch(
        f"{API}/settings",
        json={"search_history_enabled": False},
        headers=vault.csrf,
    )
    assert settings.status_code == 200 and not settings.json()["search_history_enabled"]
    vault.search("private query")
    assert [item["query"] for item in vault.client.get(history).json()["items"]] == ["first query"]
    assert vault.client.delete(history).status_code == 403
    assert vault.client.delete(history, headers=vault.csrf).status_code == 204
    assert vault.client.get(history).json() == {"items": []}


def rendered(label):
    image = Image.new("RGB", (1150, 250), "white")
    draw = ImageDraw.Draw(image)
    draw.text((60, 72), label, fill="black", font=ImageFont.load_default(size=80))
    return image


def test_real_ocr_for_png_and_image_only_pdf(vault):
    rendered("LIFEVAULT TEXT").save(vault.root / "words.png")
    rendered("SCANNED DOCUMENT").save(vault.root / "scanned.pdf", resolution=150)
    source = vault.register()
    vault.scan(source)
    records = {asset["filename"]: asset for asset in vault.assets()}
    image, pdf = records["words.png"], records["scanned.pdf"]
    assert pdf["extraction_status"] == "no_text_extracted"
    overview = vault.client.get(f"{API}/ocr/status").json()
    assert overview["available"] and overview["counts"]["none"] == 2
    route = f"{API}/ocr/assets/{image['id']}"
    assert vault.client.post(route).status_code == 403
    requested = vault.client.post(route, headers=vault.csrf)
    assert (
        requested.status_code == 202 and vault.wait(requested.json()["id"])["status"] == "completed"
    )
    batch = vault.client.post(f"{API}/ocr/batch", headers=vault.csrf, json={"source_id": source})
    assert batch.status_code == 202 and vault.wait(batch.json()["id"])["status"] == "completed"

    for item, phrase in ((image, "lifevault text"), (pdf, "scanned document")):
        detail = vault.client.get(f"{API}/assets/{item['id']}").json()
        assert detail["ocr_status"] == "completed" and detail["text_source"] == "ocr", detail
        results = vault.search(phrase)
        assert results["total"] == 1 and results["items"][0]["asset"]["id"] == item["id"]
    assert vault.search("scanned document")["items"][0]["matched_page"] == 1
    vault.scan(source, "full")
    with vault.client.app.state.db.read() as conn:
        status = conn.scalar(
            select(asset_contents.c.ocr_status).where(asset_contents.c.asset_id == pdf["id"])
        )
        assert status == "completed"
    unloaded = vault.client.post(f"{API}/models/{OCR_ID}/unload", headers=vault.csrf)
    assert unloaded.status_code == 200 and not unloaded.json()["loaded"]


def test_ocr_large_image_auto_downscale_and_bomb_guard():
    import pytest

    from app.extractors.ocr import MAX_OCR_EDGE, prepare_ocr_image

    large_phone_photo = Image.new("RGB", (3072, 4096), "white")
    prepared = prepare_ocr_image(large_phone_photo)
    assert max(prepared.size) == MAX_OCR_EDGE
    assert prepared.size == (1800, 2400)

    class _FakeHugeImage:
        width = 10000
        height = 9000

    with pytest.raises(ValueError, match="80MP"):
        prepare_ocr_image(_FakeHugeImage())
