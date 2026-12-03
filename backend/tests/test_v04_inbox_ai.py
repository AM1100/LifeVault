import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from PIL import Image
from sqlalchemy import select, update
from starlette.datastructures import UploadFile

from app.ai.agy_client import AgyClient
from app.ai.gateway import BREAKER, INPUT_LIMIT, input_usage
from app.core.config import DEFAULT_AGY_L2_MODEL as L2
from app.core.config import DEFAULT_AGY_L3_MODEL as L3
from app.core.errors import ApiError
from app.inbox.ingest import ChunkReader, stage_upload, target_directory
from app.indexer.local_inbox import receive_local
from app.models.tables import (
    agy_call_logs,
    ai_admissions,
    asset_contents,
    data_sources,
    inbox_items,
    scheduler_state,
)
from tests import test_ooxml_extractors as ooxml
from tests import test_upload as uploads
from tests import test_v03_feishu as feishu
from tests.conftest import API

managed = uploads.upload_vault
fake_feishu = feishu.bot


def list_items(vault, **filters):
    response = vault.client.get(f"{API}/inbox/items", params=filters)
    assert response.status_code == 200, response.text
    return response.json()


def settings(vault, **values):
    response = vault.client.patch(f"{API}/settings", headers=vault.csrf, json=values)
    assert response.status_code == 200, response.text
    return response.json()


def test_web_duplicate_name_content_and_idempotency(managed):
    route = f"{API}/assets/upload"
    headers = {**managed.csrf, "Idempotency-Key": "stable-upload"}
    a = managed.client.post(route, headers=headers, files={"files": ("memo.txt", b"matching data")})
    assert a.status_code == 201, a.text
    replay = managed.client.post(
        route, headers=headers, files={"files": ("memo.txt", b"matching data")}
    )
    assert replay.json() == a.json()
    b = uploads.upload(managed, ("memo.txt", b"matching data"))
    assert b.status_code == 201, b.text
    managed.wait(b.json()["job_id"])
    items = list_items(managed, channel="web_upload")
    assert items["total"] == 2
    by_name = {item["filename"]: item for item in items["items"]}
    assert by_name["memo-1.txt"]["duplicate_of_asset_id"] == by_name["memo.txt"]["asset_id"]
    expected = hashlib.sha256(b"matching data").hexdigest()
    assert {item["sha256"] for item in items["items"]} == {expected}
    assert all(
        (managed.root / item["relative_path"]).read_bytes() == b"matching data"
        for item in items["items"]
    )


@pytest.mark.parametrize(
    ("filename", "content", "code"),
    [
        ("capture.png", b"plain text posing as an image", 415),
        ("document.txt", b"\x7fELF unknown program", 415),
        ("document.txt", b"Z" * (1024 * 1024 + 1), 413),
    ],
)
def test_inbox_rejects_spoofed_type_and_oversize(managed, filename, content, code):
    response = uploads.upload(managed, (filename, content))
    assert response.status_code == code, response.text
    assert not list((managed.root / "_inbox").glob("*"))


def test_managed_paths_do_not_follow_symlink_or_traversal(managed, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (managed.root / "linked").symlink_to(outside, target_is_directory=True)
    assert uploads.upload(managed, ("test.txt", b"fixture"), subdir="../outside").status_code == 400
    assert uploads.upload(managed, ("test.txt", b"fixture"), subdir="linked").status_code in {
        400,
        403,
    }
    assert list(outside.iterdir()) == []


def test_disk_and_mount_guards_fail_without_publishing(managed, monkeypatch):
    original = os.fstatvfs
    with monkeypatch.context() as patch:
        patch.setattr(
            os,
            "fstatvfs",
            lambda fd: SimpleNamespace(
                f_bavail=0,
                f_frsize=4096,
                f_fsid=original(fd).f_fsid,
            ),
        )
        result = uploads.upload(managed, ("disk.txt", b"fixture"))
        assert result.status_code == 507, result.text
    result = uploads.upload(managed, ("ok.txt", b"fixture"))
    assert result.status_code == 201, result.text
    managed.wait(result.json()["job_id"])
    with managed.client.app.state.db.write() as conn:
        conn.execute(update(data_sources).values(expected_device_id="unexpected-device"))
    rejected = uploads.upload(managed, ("wrong.txt", b"fixture"))
    assert rejected.status_code == 409, rejected.text
    assert not (managed.root / "_inbox" / "wrong.txt").exists()


def test_interrupted_stream_is_audited_without_partial_file(managed):
    def chunks():
        yield b"first piece"
        raise OSError("fixture download interrupted")

    service = managed.client.app.state.inbox
    with pytest.raises(ApiError):
        service.ingest(
            1024,
            [UploadFile(ChunkReader(chunks()), filename="partial.txt")],
            None,
            channel="feishu_file",
            origin_key="feishu-interrupted",
        )
    assert not list((managed.root / "_inbox").iterdir())
    [failed] = list_items(managed, status="FAILED")["items"]
    assert failed["asset_id"] is None and failed["failure_reason"] == "INBOX_RECEIVE_FAILED"


@pytest.mark.parametrize("published", [False, True])
def test_recovery_before_and_after_publish_reconciles_owned_intent(managed, published):
    service = managed.client.app.state.inbox
    with target_directory(service.guard, "_inbox") as (root, fd):
        source, _ = service.source_for(root)
        [row], _ = service.reserve(source, "_inbox", ["recover.txt"], "web_upload", "recovery-case")
        temp = row["staged_relative_path"].split("/")[-1]
        with ExitStack() as staging:
            size, digest, _, _ = stage_upload(
                fd, staging, UploadFile(io.BytesIO(b"saved digest")), 4096, temp
            )
            staging.pop_all()
        service.persist(row, sha256=digest, size_bytes=size, relative_path="_inbox/recover.txt")
        if published:
            os.link(temp, "recover.txt", src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)

    service.recover()
    service.recover()
    db = managed.client.app.state.db
    with db.read() as conn:
        [receipt] = conn.execute(select(inbox_items)).mappings()
    assert receipt["staged_relative_path"] is None
    assert not list((managed.root / "_inbox").glob("*.part"))
    if published:
        assert receipt["asset_id"] is not None
        assert (managed.root / "_inbox" / "recover.txt").read_bytes() == b"saved digest"
    else:
        assert receipt["status"] == "FAILED" and receipt["error_message"] == "RECOVERY_REQUIRED"
        assert not (managed.root / "_inbox" / "recover.txt").exists()


def test_authorized_local_drop_is_copied_once_without_touching_source(managed, tmp_path):
    source = tmp_path / "authorized-drop"
    source.mkdir()
    file = source / "local.txt"
    file.write_bytes(b"local stream")
    (source / "linked.txt").symlink_to(file)
    cfg = replace(managed.config, local_inbox_dir=source)
    service = managed.client.app.state.inbox
    now = file.stat().st_ctime_ns + 2_000_000_000
    assert receive_local(service, cfg.local_inbox_dir, cfg.max_bytes, at=now) == 1
    assert receive_local(service, cfg.local_inbox_dir, cfg.max_bytes, at=now) == 0
    assert file.read_bytes() == b"local stream"
    assert list_items(managed, channel="local_watch")["total"] == 1
    with pytest.raises(ValueError):
        replace(managed.config, local_inbox_dir=managed.root)


def test_feishu_file_image_and_note_share_the_same_receipt_service(fake_feishu, monkeypatch):
    vault, worker = fake_feishu
    monkeypatch.setattr(
        worker.runner.agy,
        "analyze",
        lambda *a: (_ for _ in ()).throw(
            ApiError(503, "AGY_UNAVAILABLE", "fixture offline"),
        ),
    )
    response = vault.client.patch(
        f"{API}/feishu/settings",
        headers=vault.csrf,
        json={"save_text_as_note": True, "auto_archive_reply": False},
    )
    assert response.status_code == 200, response.text
    feishu.act(
        worker,
        {"file_key": "fixture", "file_name": "lecture.txt"},
        kind="file",
        event="phase4_file",
        message="om_phase4_file",
    )
    png = io.BytesIO()
    Image.new("RGB", (12, 12), "blue").save(png, format="PNG")
    worker.transport.parts = [png.getvalue()[:10], png.getvalue()[10:]]
    feishu.act(
        worker,
        {"image_key": "img_fixture"},
        kind="image",
        event="phase4_image",
        message="om_phase4_image",
    )
    feishu.act(worker, "保存笔记 这条来自统一收件箱", event="phase4_note", message="om_phase4_note")
    items = list_items(vault)["items"]
    assert {item["channel"] for item in items} == {"feishu_file", "feishu_image", "feishu_note"}
    assert len(items) == 3 and all(item["sha256"] and item["asset_id"] for item in items)


def test_review_api_confirms_and_rejects_only_previewed_items(managed):
    result = uploads.upload(managed, ("archive.txt", b"archive"), ("reject.txt", b"remain")).json()
    managed.wait(result["job_id"])
    by_name = {item["filename"]: item for item in list_items(managed)["items"]}
    archive = by_name["archive.txt"]["item_id"]
    reject = by_name["reject.txt"]["item_id"]
    route = f"{API}/inbox"
    detail = managed.client.get(f"{route}/items/{archive}").json()
    assert detail["ocr_status"] is not None and detail["index_status"] == "indexed"
    body = {"item_ids": [reject], "action": "reject"}
    assert (
        managed.client.post(f"{route}/batch/apply", headers=managed.csrf, json=body).status_code
        == 409
    )
    preview = managed.client.post(f"{route}/batch/preview", headers=managed.csrf, json=body).json()
    assert preview["items"][0]["can_apply"]
    applied = managed.client.post(f"{route}/batch/apply", headers=managed.csrf, json=body).json()
    assert applied["applied"] == 1 and applied["failed"] == 0
    response = managed.client.post(
        f"{route}/items/{archive}/confirm",
        headers=managed.csrf,
        json={"target_folder": "Documents"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ARCHIVED"
    assert (managed.root / "Documents" / "archive.txt").read_bytes() == b"archive"
    assert (managed.root / "_inbox" / "reject.txt").read_bytes() == b"remain"


def bridge_config(config):
    return replace(
        config, agy_bridge_url="http://fixture.invalid", agy_bridge_token="fixture-token"
    )


def bridge_output(model, output):
    return {"structured_output": output, "meta": {"model": model}}


@pytest.mark.parametrize("policy", ["deny", "metadata_only", "snippet", "explicit_once"])
def test_policy_views_and_sensitive_data_never_sent(managed, monkeypatch, policy):
    settings(managed, ai_data_policy=policy)
    client = AgyClient(bridge_config(managed.config), managed.client.app.state.db)
    requests = []
    suggestion = {
        "target_folder": "Documents",
        "is_new_folder": False,
        "tags": ["test", "fixture"],
        "summary": "Fixture only",
        "confidence": 0.4,
        "reason": "Fixture",
    }

    def request(path, body, **kwargs):
        requests.append(body)
        return bridge_output(L2, suggestion)

    monkeypatch.setattr(client, "request", request)
    context = {
        "filename": "ordinary.txt",
        "content_excerpt": "private fixture paragraph",
        "image_base64": "dGVzdA==",
        "_asset_paths": ["notes/ordinary.txt"],
    }
    if policy == "deny" or policy == "explicit_once":
        with pytest.raises(ApiError, match="not authorized"):
            client.analyze(L2, context)
    if policy != "deny":
        values = {
            **context,
            "_authorized_once": True,
            "_trigger_source": "user",
            "_authorization_key": "fixture-once",
        }
        assert client.analyze(L2, values).target_folder == "Documents"
        sent = requests[-1]["context"]
        assert ("private fixture paragraph" in sent["content_excerpt"]) == (
            policy != "metadata_only"
        )
        assert ("image_base64" in sent) == (policy != "metadata_only")
        assert not any(key.startswith("_") for key in sent)
        with pytest.raises(ApiError, match="already used"):
            client.analyze(L2, values)
        with pytest.raises(ApiError, match="Sensitive"):
            client.analyze(L2, {**values, "_asset_paths": ["keys/secret.pem"]})
    assert len(requests) == (0 if policy == "deny" else 1)


def test_gateway_budget_circuit_and_distinct_user_background_allowance(managed, monkeypatch):
    settings(managed, ai_daily_bg_l2_limit=1, ai_daily_user_l2_limit=8, ai_circuit_failures=3)
    client = AgyClient(bridge_config(managed.config), managed.client.app.state.db)
    calls = []
    fail = False

    def request(path, body, **kwargs):
        calls.append((path, kwargs["timeout"]))
        if fail:
            raise ApiError(504, "AGY_TIMEOUT", "fixture timeout")
        return bridge_output(L2, {"intent": "recent_files"})

    monkeypatch.setattr(client, "request", request)
    client.feishu_intent(L2, {"text": "fixture", "_trigger_source": "background"})
    with pytest.raises(ApiError) as limit:
        client.feishu_intent(L2, {"text": "fixture", "_trigger_source": "background"})
    assert limit.value.code == "AI_BUDGET_EXCEEDED"
    client.feishu_intent(L2, {"text": "quiet fixture"})
    fail = True
    for _ in range(3):
        with pytest.raises(ApiError) as fault:
            client.feishu_intent(L2, {"text": "fixture timeout"})
        assert fault.value.code == "AGY_TIMEOUT"
    with pytest.raises(ApiError) as closed:
        client.feishu_intent(L2, {"text": "fixture"})
    assert closed.value.code == "AI_CIRCUIT_OPEN"
    assert len(calls) == 5 and all(timeout == 60 for _, timeout in calls)
    with client.db.read() as conn:
        until = conn.scalar(
            select(scheduler_state.c.next_run_at).where(scheduler_state.c.key == BREAKER)
        )
        assert until is not None
        assert (
            conn.scalar(
                select(agy_call_logs.c.fallback_reason).where(
                    agy_call_logs.c.fallback_reason == "AI_CIRCUIT_OPEN"
                )
            )
            == "AI_CIRCUIT_OPEN"
        )


def test_gateway_concurrency_retry_charge_l3_and_invalid_schema(managed, monkeypatch):
    settings(managed, ai_daily_l3_limit=3)
    db = managed.client.app.state.db
    first = AgyClient(bridge_config(managed.config), db)
    second = AgyClient(bridge_config(managed.config), db)
    started, proceed = Event(), Event()
    calls = []

    def first_request(path, body, **kwargs):
        calls.append(kwargs["timeout"])
        started.set()
        assert proceed.wait(5)
        if len(calls) == 1:
            raise ApiError(503, "AGY_UNAVAILABLE", "fixture reconnect", {"retryable": True})
        return bridge_output(L3, {"status": "insufficient_evidence", "claims": []})

    def invalid(*args, **kwargs):
        return bridge_output(L3, {"status": "run_shell", "commands": ["id"]})

    monkeypatch.setattr(first, "request", first_request)
    monkeypatch.setattr(second, "request", invalid)
    context = {"question": "compare fixtures", "snippets": []}
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(first.feishu_qa, L3, context, tier="L3")
        assert started.wait(5)
        try:
            with pytest.raises(ApiError) as busy:
                second.feishu_qa(L3, context, tier="L3")
            assert busy.value.code == "AGY_BUSY"
        finally:
            proceed.set()
        assert running.result(timeout=5).status == "insufficient_evidence"
    assert calls[0] == 120 and 0 < calls[1] <= 120 and len(calls) == 2
    with pytest.raises(ApiError) as refused:
        second.feishu_qa(L3, context, tier="L3")
    assert refused.value.code == "AGY_INVALID_RESPONSE"
    with pytest.raises(ApiError) as limit:
        first.feishu_qa(L3, context, tier="L3")
    assert limit.value.code == "AI_BUDGET_EXCEEDED"
    with db.read() as conn:
        assert len(conn.execute(select(ai_admissions)).all()) == 3
        assert (
            conn.scalar(
                select(agy_call_logs.c.retry_count).where(agy_call_logs.c.status == "success")
            )
            == 1
        )


def test_l0_l1_and_keyword_fallback_when_bridge_is_out(fake_feishu, monkeypatch):
    vault, worker = fake_feishu
    (vault.root / "local.txt").write_text("phasefourfallback local search", encoding="utf-8")
    vault.scan(vault.register())
    attempts = []

    def offline(path, *args, **kwargs):
        attempts.append(path)
        raise ApiError(502, "AGY_AUTH_FAILED", "fixture invalid authentication")

    monkeypatch.setattr(worker.runner.agy, "request", offline)
    feishu.act(worker, "状态", message="om_phase4_status", event="phase4_status")
    assert vault.search("phasefourfallback", mode="hybrid")["total"] == 1
    assert attempts == []
    feishu.act(worker, "phasefourfallback", message="om_phase4_fallback", event="phase4_fallback")
    assert attempts == ["/feishu/intent"]
    assert any("本地关键词结果" in item[2].get("text", "") for item in feishu.replies(worker))


def test_retry_failed_index_queues_one_recovery_job(managed):
    from app.models.tables import assets

    uploaded = uploads.upload(managed, ("retry.txt", b"retryable local text")).json()
    managed.wait(uploaded["job_id"])
    [item] = list_items(managed)["items"]
    db = managed.client.app.state.db
    with db.write() as conn:
        conn.execute(
            update(inbox_items)
            .where(inbox_items.c.id == item["item_id"])
            .values(status="FAILED", error_message="INBOX_INDEX_FAILED")
        )
        conn.execute(
            update(assets).where(assets.c.id == item["asset_id"]).values(index_status="failed")
        )
    response = managed.client.post(
        f"{API}/inbox/items/{item['item_id']}/retry", headers=managed.csrf
    )
    assert response.status_code == 200, response.text
    managed.wait(response.json()["job_id"])
    current = managed.client.get(f"{API}/inbox/items/{item['item_id']}").json()
    assert current["asset_id"] == item["asset_id"]
    assert current["status"] == "PENDING_REVIEW" and current["index_status"] == "indexed"


def test_consumed_budget_survives_database_restore(managed, monkeypatch):
    settings(managed, ai_daily_user_l2_limit=1)
    state = managed.client.app.state
    snapshot = state.backups.create(7)
    client = AgyClient(bridge_config(managed.config), state.db)
    monkeypatch.setattr(
        client, "request", lambda *a, **k: bridge_output(L2, {"intent": "recent_files"})
    )
    client.feishu_intent(L2, {"text": "fixture"})
    state.backups.restore(snapshot["id"])
    with pytest.raises(ApiError) as failure:
        client.feishu_intent(L2, {"text": "fixture again"})
    assert failure.value.code == "AI_BUDGET_EXCEEDED"


def test_feishu_single_request_consent_routes_locally_before_qa(fake_feishu, monkeypatch):
    vault, worker = fake_feishu
    (vault.root / "note.txt").write_text("phase4consent includes a safe excerpt.", encoding="utf-8")
    vault.scan(vault.register())
    settings(vault, ai_data_policy="explicit_once")
    requests = []

    def request(path, payload, **kwargs):
        requests.append((path, payload))
        first = payload["snippets"][0]
        return bridge_output(
            L2,
            {
                "status": "answered",
                "claims": [
                    {
                        "text": "已找到证据。",
                        "citations": [{"snippet_id": first["id"], "quote": first["text"][:20]}],
                    }
                ],
            },
        )

    monkeypatch.setattr(worker.runner.agy, "request", request)
    feishu.act(
        worker, "phase4consent", message="om_phase4_unauthorized", event="phase4_unauthorized"
    )
    assert not requests
    feishu.act(
        worker,
        "授权本次问答：phase4consent",
        message="om_phase4_authorized",
        event="phase4_authorized",
    )
    assert [path for path, _ in requests] == ["/feishu/qa"]
    assert all(not key.startswith("_") for key in requests[0][1])


def chinese_deck(first, last):
    parts = ooxml.presentation_parts()
    parts["ppt/slides/slide10.xml"] = ooxml.slide_xml(first)
    parts["ppt/slides/slide2.xml"] = ooxml.slide_xml(last)
    return ooxml.package(parts).getvalue()


def test_long_chinese_powerpoint_is_organized_with_l2_budget(fake_feishu, monkeypatch):
    vault, worker = fake_feishu
    folders = ["Documents", *(f"{index:02d}" + ("教学归档资料" * 13)[:78] for index in range(29))]
    settings(vault, managed_top_folders=folders)
    intro, conclusion = "项目背景与研究目标", "课程结论和复习提纲"
    body = ("教学讲义与课堂练习" * 780)[: 7000 - len(intro) - len(conclusion)]
    requests = []

    def request(path, payload, **kwargs):
        assert path == "/analyze"
        requests.append(payload["context"])
        return bridge_output(
            L2,
            {
                "target_folder": "Documents",
                "is_new_folder": False,
                "tags": ["课件", "教学"],
                "summary": "中文课程讲义",
                "confidence": 0.6,
                "reason": "课堂资料",
            },
        )

    monkeypatch.setattr(worker.runner.agy, "request", request)
    uploaded = uploads.upload(vault, ("课程讲义.pptx", chinese_deck(intro + body, conclusion)))
    assert uploaded.status_code == 201, uploaded.text
    vault.wait(uploaded.json()["job_id"])

    deadline = monotonic() + 10
    while monotonic() < deadline:
        [asset] = vault.assets()
        if asset["organize_status"] in {"pending_review", "failed"}:
            break
        sleep(0.04)
    assert asset["organize_status"] == "pending_review", asset
    assert asset["suggested_summary"] == "中文课程讲义"
    with worker.db.read() as conn:
        indexed = conn.scalar(
            select(asset_contents.c.raw_text).where(
                asset_contents.c.asset_id == asset["id"],
            )
        )
    assert len(indexed) >= 7000
    [context] = requests
    public_excerpt = context["content_excerpt"]
    assert public_excerpt.startswith(intro) and public_excerpt.endswith(conclusion)
    assert 0 < len(public_excerpt) < 4000
    assert context["allowed_top_folders"] == folders[: len(context["allowed_top_folders"])]
    assert 0 < len(context["allowed_top_folders"]) < len(folders)
    assert all(
        used <= limit for used, limit in zip(input_usage(context), INPUT_LIMIT["L2"], strict=True)
    )

    with pytest.raises(ApiError) as rejected:
        worker.runner.agy.analyze(L2, {**context, "content_excerpt": indexed})
    assert (rejected.value.status, rejected.value.code) == (413, "AI_INPUT_LIMIT")
    assert len(requests) == 1


@pytest.mark.parametrize(("tier", "document_count"), [("L2", 1), ("L3", 3)])
def test_chinese_qa_keeps_each_source_within_selected_gateway_budget(
    fake_feishu, monkeypatch, tier, document_count
):
    vault, worker = fake_feishu
    find = "电机驱动芯片"
    padding = "课件章节导读" * 21
    first = (padding + find + "额定电压和运行条件记录" * 90)[:680]
    second = (padding + find + "实验数据和复核意见摘要" * 90)[:680]
    for number in range(document_count):
        (vault.root / f"specification-{number}.pptx").write_bytes(chinese_deck(first, second))
    vault.scan(vault.register())
    question = ("请问这份材料记载了哪些实验条件" * 140)[:1900] + "？"
    monkeypatch.setattr(
        worker.runner.agy,
        "feishu_intent",
        lambda *args: SimpleNamespace(
            intent="qa_with_citations",
            query=find,
        ),
    )
    captured = []

    def request(path, payload, **kwargs):
        assert path == "/feishu/qa"
        captured.append(payload)
        snippet = payload["snippets"][-1]
        return bridge_output(
            L3 if tier == "L3" else L2,
            {
                "status": "answered",
                "claims": [
                    {
                        "text": "课件列出实验条件。",
                        "citations": [{"snippet_id": snippet["id"], "quote": snippet["text"][:10]}],
                    }
                ],
            },
        )

    monkeypatch.setattr(worker.runner.agy, "request", request)
    feishu.act(worker, question, message="om_budget_qa", event="event_budget_qa")
    [sent] = captured
    model = sent.pop("model")
    assert model == (L3 if tier == "L3" else L2)
    assert sent["question"] == question
    assert len(sent["snippets"]) == 2 * document_count
    assert all(0 < len(snippet["text"]) < 600 for snippet in sent["snippets"])
    assert all(find in snippet["text"] for snippet in sent["snippets"])
    assert sent["snippets"][-1]["id"] == f"S{2 * document_count}"
    assert all(
        used <= limit for used, limit in zip(input_usage(sent), INPUT_LIMIT[tier], strict=True)
    )
    assert "课件列出实验条件。" in feishu.replies(worker)[-1][2]["text"]
