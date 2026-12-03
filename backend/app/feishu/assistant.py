import json
import os
import re
from contextlib import contextmanager
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, or_, select
from starlette.datastructures import UploadFile

from app.ai.gateway import SENSITIVE_TEXT, fit_input_field
from app.ai.routing import qa_tier
from app.core.errors import ApiError
from app.database.engine import utcnow
from app.feishu import l0, store
from app.feishu.contracts import command, grounded, safe_text
from app.feishu.transport import FeishuUnavailable, Oversize
from app.inbox.ingest import ChunkReader, image_extension, save_uploads, upload_name
from app.models.tables import asset_contents, assets, data_sources, index_jobs, organize_logs
from app.repositories.assets import asset_query, asset_row, summaries, upload_source_id
from app.repositories.settings import preferences
from app.search.engine import search
from app.search.phrases import search_phrase
from app.search.tokenizer import query_tokens
from app.services.assets import open_original
from app.services.organize import MOVE_ACTIONS, move_asset, safe_parts

INBOX = "_inbox"
MIB = 1024 * 1024
IMAGE_LIMIT = 10_000_000
FILE_LIMIT = 30_000_000
LINK = re.compile(r"(?:https?://|www\.)[^\s]+|<[^>]+>", re.IGNORECASE)
IMAGE_HINT = re.compile(r"(?:[那这](?:一)?张图|(?:图片|照片|截图|图像)(?:[里中]|[\s。！？?!]*$))")
PDF_HINT = re.compile(r"(?<![a-z0-9])pdf(?![a-z0-9])", re.IGNORECASE)
CODE_HINT = re.compile(r"代码(?:[里中]|(?:文件|示例)?[\s。！？?!]*$)")
TYPE_ONLY = {"图片", "照片", "截图", "图像", "文件", "文档", "pdf", "pdf文件", "代码", "代码文件"}
CANDIDATE_LIMIT = 9
SEND_REQUEST = re.compile(
    r"回传|发送|发给我|发我|给我发|发一下|下载|send (?:me|the)", re.IGNORECASE
)
NO_SEND_REQUEST = re.compile(
    r"(?:不要|不用|别)(?:再|给我)?(?:发|回传|下载)|(?:怎么|如何)(?:发|下载|回传)|"
    r"\b(?:don't|do not|how to)\s+send\b",
    re.IGNORECASE,
)
RECENT_REFERENCE = re.compile(
    r"(?:请)?(?:帮我|给我)?(?:把)?(?:再)?(?:发(?:一下|我|给我)?|发送|回传|下载)?\s*"
    r"(?:刚才那[张个份]|上一[张个份]|刚(?:刚)?发的)(?:照片|图片|截图|图|文件|文档)?"
    r"(?:再)?(?:发(?:我|给我|一下)?|回传)?(?:一下|吧|给我)?[。！!？?]*"
)


def search_scope(message):
    constraints = []
    if IMAGE_HINT.search(message):
        constraints.append(assets.c.category == "images")
    if PDF_HINT.search(message):
        constraints.append(assets.c.extension == ".pdf")
    if CODE_HINT.search(message):
        constraints.append(assets.c.category == "code")
    # Mixed requests can mention more than one type.
    return or_(*constraints) if constraints else None


def text_only(value, maximum=240):
    return LINK.sub("", safe_text(value, maximum))


def display_filename(asset):
    return text_only(asset["filename"], 255)


def display_summary(asset, maximum=160):
    summary = " ".join(text_only(asset["summary"] or "", maximum).split())
    return "" if SENSITIVE_TEXT.search(summary) else summary


def candidate_line(asset):
    directory = " ".join(text_only(asset["directory"], 160).split()) or "根目录"
    summary = display_summary(asset)
    return f"{display_filename(asset)} ({directory})" + (f" — {summary}" if summary else "")


def archive_receipt(asset, *, offer_undo=False):
    path = text_only(asset["relative_path"], 380)
    lines = [f"已归档 {path}"]
    summary = display_summary(asset)
    if summary:
        label = "AI 摘要" if asset.get("summary_source") == "ai" else "摘要"
        lines.append(f"{label}：{summary}")
    names = [text_only(tag["name"], 30) for tag in asset["tags"][:12]]
    if any(names):
        lines.append(f"标签：{'、'.join(filter(None, names))}")
    if offer_undo:
        lines.append("回复「撤销」可移回收件箱。")
    return "\n".join(lines)


def web_origin(value):
    try:
        url = urlsplit(value)
        if (
            url.scheme in {"http", "https"}
            and url.hostname
            and not url.username
            and not url.password
            and not url.query
            and not url.fragment
            and url.path in ("", "/")
            and url.port != 0
            and not any(char.isspace() or char == "\\" for char in value)
        ):
            return value.rstrip("/")
    except ValueError:
        pass
    return ""


def image_type(descriptor):
    try:
        with Image.open(descriptor) as image:
            if image.width * image.height > 24_000_000 or max(image.size) > (
                2000 if image.format == "GIF" else 12000
            ):
                return None
            return {
                "PNG": ".png",
                "JPEG": ".jpg",
                "WEBP": ".webp",
                "GIF": ".gif",
                "BMP": ".bmp",
                "TIFF": ".tiff",
                "ICO": ".ico",
            }.get(image.format)
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
        return None
    finally:
        descriptor.seek(0)


class Assistant:
    def __init__(self, worker):
        self.worker = worker
        self.db = worker.db
        self.guard = worker.guard
        self.transport = worker.transport
        self.runner = worker.runner

    def reply(self, row, message, *, kind="text", purpose="main"):
        if not self.worker.permitted(row):
            raise FeishuUnavailable("FEISHU_DISABLED")
        if not row["message_id"]:
            return None
        with self.db.write() as conn:
            store.change(conn, row, effect_state="replying")
        return self.transport.reply(
            row["message_id"],
            kind,
            {"text": message} if kind == "text" else message,
            str(uuid5(NAMESPACE_URL, f"lifevault:feishu:{row['id']}:{purpose}")),
        )

    def read_settings(self):
        with self.db.read() as conn:
            return preferences(conn)

    @contextmanager
    def live_file(self, asset_id):
        with self.db.read() as conn:
            row = asset_row(conn, asset_id)
            descriptor = open_original(conn, self.guard, row)
        with descriptor:
            info = os.fstat(descriptor.fileno())
            metadata = json.loads(row["metadata_json"])
            if (
                info.st_size != row["size_bytes"]
                or info.st_mtime_ns != row["mtime_ns"]
                or metadata.get("_ctime_ns") not in (None, info.st_ctime_ns)
            ):
                raise FeishuUnavailable("FEISHU_FILE_CHANGED")
            yield row, descriptor

    def lookup(self, query=None, *, request=""):
        scope = search_scope(request)
        scope_conditions = [scope] if scope is not None else []
        with self.db.read() as conn:
            if query is None or search_phrase(query).casefold() in TYPE_ONLY:
                eligible = asset_query().with_only_columns(assets.c.id).where(*scope_conditions)
                total = conn.scalar(select(func.count()).select_from(eligible.subquery()))
                ids = list(
                    conn.scalars(
                        eligible.order_by(assets.c.updated_at.desc(), assets.c.id).limit(
                            2 * CANDIDATE_LIMIT
                        )
                    )
                )
            else:
                data = search(
                    conn,
                    query[:256],
                    [data_sources.c.enabled.is_(True), *scope_conditions],
                    1,
                    2 * CANDIDATE_LIMIT,
                    self.guard.upload_root,
                    mode="keyword",
                )
                ids = [item["asset"]["id"] for item in data["items"]]
                total = data["total"]
        return self.available_candidates(ids, limit=CANDIDATE_LIMIT), total

    def available_candidates(self, ids, *, limit):
        result = []
        for identifier in ids:
            try:
                with self.live_file(identifier) as (row, _):
                    result.append(row)
            except (ApiError, FeishuUnavailable, OSError):
                pass
            if len(result) == limit:
                break
        return result

    def list_candidates(self, row, matches, total, *, fallback=False):
        prefix = "AI 暂不可用，以下为本地关键词结果。\n" if fallback else ""
        text = "\n".join(f"{i}. {candidate_line(item)}" for i, item in enumerate(matches, 1))
        if text and total > CANDIDATE_LIMIT:
            text += f"\n（共 {total} 条，仅展示前 {len(matches)} 条，可补充关键词缩小范围）"
        reply_id = self.reply(
            row, prefix + (f"{text}\n回复编号获取文件。" if text else "未找到可用文件。")
        )
        with self.db.write() as conn:
            session = store.session(conn, row)
            store.save_session(
                conn,
                row,
                revision=session.get("revision", 0) + 1,
                candidate_asset_ids_json=json.dumps([match["id"] for match in matches]),
                candidate_reply_message_id=reply_id,
                candidates_expire_at=utcnow() + timedelta(minutes=15),
            )

    def deliver_search(self, row, text, matches, total, settings, *, fallback=False):
        if (
            total == len(matches) == 1
            and SEND_REQUEST.search(text)
            and not NO_SEND_REQUEST.search(text)
        ):
            return self.send_asset(row, matches[0]["id"], settings)
        self.list_candidates(row, matches, total, fallback=fallback)
        return None

    def send_recent_reference(self, row, session, text, settings):
        with self.db.read() as conn:
            managed_source = upload_source_id(conn, self.guard.upload_root)
            query = (
                asset_query()
                .with_only_columns(assets.c.id)
                .where(assets.c.source_id == managed_source)
            )
            if "张" in text or IMAGE_HINT.search(text):
                query = query.where(assets.c.category == "images")
            preferred = session.get("last_action_asset_id")
            if preferred:
                query = query.order_by((assets.c.id == preferred).desc())
            ids = conn.scalars(
                query.order_by(
                    func.coalesce(assets.c.organized_at, assets.c.created_at).desc(),
                    assets.c.id,
                ).limit(2 * CANDIDATE_LIMIT)
            ).all()
        available = self.available_candidates(ids, limit=1)
        if not available:
            self.reply(row, "没有找到这次可回传的托管文件，请补充文件名或关键词。")
            return None
        return self.send_asset(row, available[0]["id"], settings)

    def note_disabled(self):
        message = (
            "飞书笔记保存未启用，可在 Web 端「设置 → 飞书文件助手」开启「显式备忘文本存为笔记」。"
        )
        origin = web_origin(self.worker.config.feishu_web_base_url)
        return message + (f"\n{origin}/settings" if origin else "")

    def link(self, asset):
        origin = web_origin(self.worker.config.feishu_web_base_url)
        return f"{origin}/assets/{asset['id']}" if origin else ""

    def send_asset(self, row, identifier, settings):
        try:
            with self.live_file(identifier) as (asset, descriptor):
                size = os.fstat(descriptor.fileno()).st_size
                maximum = min(settings["max_return_file_mb"] * MIB, FILE_LIMIT)
                filename = display_filename(asset)
                if size == 0 or size > maximum:
                    summary = text_only(asset["summary"] or asset["suggested_summary"] or "")
                    link = self.link(asset)
                    if size == 0:
                        description = f"{filename} 是空文件。"
                    else:
                        description = f"{filename}（{size / MIB:.1f} MiB）超过回传上限。"
                    self.reply(
                        row,
                        "\n".join(
                            filter(
                                None,
                                (
                                    description,
                                    summary,
                                    link or "请在 LifeVault 网页查找该文件。",
                                ),
                            )
                        ),
                    )
                    return asset
                image = (
                    asset["category"] == "images"
                    and size <= IMAGE_LIMIT
                    and image_type(descriptor) is not None
                )
                if not self.worker.permitted(row):
                    raise FeishuUnavailable("FEISHU_DISABLED")
                key = self.transport.upload(descriptor, filename or "file", size, image=image)
        except (ApiError, FileNotFoundError):
            self.reply(row, "文件暂不可用，请重新搜索。")
            return None
        with self.live_file(identifier):
            kind = "image" if image else "file"
            self.reply(row, {f"{kind}_key": key}, kind=kind)
        return asset

    def select(self, row, payload, session, index, settings):
        ids = json.loads(session.get("candidate_asset_ids_json", "[]"))
        expires = session.get("candidates_expire_at")
        parent = payload.get("parent_id")
        reply_id = session.get("candidate_reply_message_id")
        if (
            not expires
            or expires <= utcnow()
            or not 1 <= index <= len(ids)
            or (parent and reply_id and parent != reply_id)
        ):
            self.reply(row, "候选列表已失效，请重新搜索或回复「最近」。")
            return None
        return self.send_asset(row, ids[index - 1], settings)

    def archive_action(self, row, payload, session, *, undo):
        try:
            if undo:
                move_id = session.get("last_archive_log_id")
                identifier = session.get("last_action_asset_id")
                if not move_id or not identifier:
                    raise ValueError
                with self.db.read() as conn:
                    recent_move = conn.scalar(
                        select(organize_logs.c.id).where(
                            organize_logs.c.id == move_id,
                            organize_logs.c.created_at >= utcnow() - timedelta(hours=24),
                        )
                    )
                if not recent_move:
                    raise ValueError
                options = {"action": "undo", "expected_move_id": move_id}
            else:
                action = json.loads(session.get("pending_action_json") or "null")
                expires = session.get("pending_expires_at")
                if (
                    not action
                    or not expires
                    or expires <= utcnow()
                    or action["revision"] != session["revision"]
                    or (payload.get("parent_id") and payload["parent_id"] != action["reply_id"])
                ):
                    raise ValueError
                identifier = action["asset_id"]
                with self.db.read() as conn:
                    candidate = asset_row(conn, identifier)
                    if (
                        candidate["updated_at"].isoformat() != action["updated_at"]
                        or candidate["directory"] != INBOX
                    ):
                        raise ValueError
                options = {
                    "action": "accept_review",
                    "expected": (candidate["updated_at"], candidate["relative_path"]),
                }
            if not self.worker.permitted(row):
                return None
            with self.db.write() as conn:
                store.change(conn, row, effect_state="prepared")
            moved = move_asset(self.db, self.guard, identifier, actor="user_feishu", **options)
            self.runner.notify()
        except (ApiError, ValueError):
            self.reply(row, "没有可执行的归档操作，请在 LifeVault 网页检查。")
            return None
        with self.db.write() as conn:
            log_id = conn.scalar(
                select(organize_logs.c.id)
                .where(
                    organize_logs.c.asset_id == identifier,
                    organize_logs.c.action.in_(MOVE_ACTIONS),
                    organize_logs.c.to_path == moved["relative_path"],
                )
                .order_by(organize_logs.c.created_at.desc(), organize_logs.c.id.desc())
                .limit(1)
            )
            store.save_session(
                conn,
                row,
                pending_action_json=None,
                pending_expires_at=None,
                last_action_asset_id=None if undo else identifier,
                last_archive_log_id=None if undo else log_id,
            )
        self.reply(row, "已撤销归档。" if undo else archive_receipt(moved, offer_undo=True))
        return moved

    def publish(self, row, session, payload, note=None):
        if not self.worker.permitted(row) or self.guard.upload_root is None:
            self.reply(row, "托管收件箱未启用。")
            return False
        kind = row["message_type"]
        maximum = min(self.worker.config.max_bytes, IMAGE_LIMIT if kind == "image" else FILE_LIMIT)
        with self.db.write() as conn:
            store.change(conn, row, effect_state="prepared")
        try:
            if note is not None:
                self.save_inbox(row, session, BytesIO(note.encode()), "飞书笔记.md", maximum)
            else:
                with self.transport.download(
                    row["message_id"], payload["key"], kind, maximum
                ) as chunks:
                    stream = ChunkReader(chunks)
                    prefix = stream.peek(16)
                    if not prefix:
                        raise FeishuUnavailable("FEISHU_EMPTY_ATTACHMENT")
                    if kind == "image":
                        extension = image_extension(prefix)
                        if extension is None:
                            self.reply(row, "图片格式或分辨率不受支持。")
                            return False
                        name = f"飞书图片{extension}"
                    else:
                        name = payload.get("name") or "飞书附件"
                    self.save_inbox(row, session, stream, name, maximum)
        except Oversize:
            self.reply(row, "附件超过收件箱接收上限。")
            return False
        except ApiError as exc:
            if exc.status == 413:
                self.reply(row, "附件超过收件箱接收上限。")
                return False
            if exc.code == "INBOX_TYPE_MISMATCH":
                self.reply(row, "附件内容和文件类型不符。")
                return False
            raise
        self.runner.notify()
        self.reply(row, "已保存到 LifeVault 收件箱，正在索引。")
        with self.db.write() as conn:
            store.change(
                conn,
                row,
                status="retry_wait",
                effect_state="applied",
                next_attempt_at=utcnow() + timedelta(seconds=2),
                lease_until=None,
            )
        return True

    def save_inbox(self, row, session, stream, name, maximum):
        original = Path(upload_name(name))
        short_stem = original.stem.encode()[:160].decode(errors="ignore") or "附件"
        extension = original.suffix.encode()[:40].decode(errors="ignore")
        unique_name = f"{short_stem}-{row['id'][:12]}{extension}"

        def record(conn, source_id, job_id, files):
            store.change(
                conn,
                row,
                effect_state="applied",
                payload_json=None,
                effect_ref_json=json.dumps(
                    {
                        "source_id": source_id,
                        "scan_id": job_id,
                        "relative": files[0].relative_path,
                        "session_revision": session.get("revision", 0),
                        "intent": "save_note"
                        if row["message_type"] == "text"
                        else "receive_attachment",
                    }
                ),
            )

        if not self.worker.permitted(row):
            raise FeishuUnavailable("FEISHU_DISABLED")
        save_uploads(
            self.db,
            self.guard,
            maximum,
            [UploadFile(stream, filename=unique_name)],
            INBOX,
            after_publish=record,
            channel={"text": "feishu_note", "image": "feishu_image"}.get(
                row["message_type"], "feishu_file"
            ),
            origin_key=row["id"],
        )

    def follow_up(self, row, session, settings):
        reference = json.loads(row["effect_ref_json"])
        with self.db.read() as conn:
            candidates = (
                conn.execute(
                    asset_query()
                    .where(
                        assets.c.source_id == reference["source_id"],
                        or_(
                            assets.c.relative_path == reference["relative"],
                            assets.c.id.in_(
                                select(organize_logs.c.asset_id).where(
                                    organize_logs.c.from_path == reference["relative"],
                                    organize_logs.c.created_at >= row["received_at"],
                                )
                            ),
                        ),
                    )
                    .limit(2)
                )
                .mappings()
                .all()
            )
            asset = candidates[0] if len(candidates) == 1 else None
            log = None
            if asset and asset["organize_status"] == "auto_organized":
                log = (
                    conn.execute(
                        select(organize_logs)
                        .where(
                            organize_logs.c.asset_id == asset["id"],
                            organize_logs.c.action == "auto_move",
                            organize_logs.c.from_path == reference["relative"],
                            organize_logs.c.to_path == asset["relative_path"],
                        )
                        .order_by(organize_logs.c.created_at.desc())
                        .limit(1)
                    )
                    .mappings()
                    .first()
                )
        fresh = session.get("revision", 0) == reference["session_revision"]
        if log:
            if fresh:
                with self.db.write() as conn:
                    store.save_session(
                        conn, row, last_action_asset_id=asset["id"], last_archive_log_id=log["id"]
                    )
            if settings["auto_archive_reply"]:
                with self.db.read() as conn:
                    item = summaries(conn, [asset], self.guard.upload_root)[0]
                self.reply(row, archive_receipt(item, offer_undo=fresh), purpose="archive")
        elif asset and asset["organize_status"] == "pending_review" and asset["suggested_folder"]:
            suggested = asset["suggested_folder"]
            try:
                parts = safe_parts(suggested, settings["ai_max_folder_depth"])
                fresh = fresh and bool(parts) and parts[0] in settings["managed_top_folders"]
            except ApiError:
                fresh = False
            reply_id = self.reply(
                row,
                (
                    f"建议归档到 {text_only(suggested)}。回复「确认」采纳。"
                    if fresh
                    else "归档建议已就绪，请在网页审核。"
                ),
                purpose="review",
            )
            if fresh:
                with self.db.write() as conn:
                    revision = session.get("revision", 0) + 1
                    store.save_session(
                        conn,
                        row,
                        revision=revision,
                        pending_action_json=json.dumps(
                            {
                                "asset_id": asset["id"],
                                "updated_at": asset["updated_at"].isoformat(),
                                "revision": revision,
                                "reply_id": reply_id,
                            }
                        ),
                        pending_expires_at=utcnow() + timedelta(minutes=10),
                    )
        elif row["received_at"] + timedelta(minutes=5) > utcnow() and (
            asset is None
            or (
                asset["organize_status"] == "unorganized"
                and settings["ai_organize_enabled"]
                and self.runner.agy.configured
            )
        ):
            with self.db.write() as conn:
                store.change(
                    conn,
                    row,
                    status="retry_wait",
                    next_attempt_at=utcnow() + timedelta(seconds=4),
                    lease_until=None,
                )
            return
        store.finish(self.db, row, "completed", intent=reference["intent"], asset=asset)

    def answer(self, row, question, query, matches, settings, *, authorized_once=False):
        snippets = []
        references = {}
        anchors = []
        terms = query_tokens(search_phrase(query))
        for match in matches[:3]:
            try:
                with self.live_file(match["id"]) as (asset, _), self.db.read() as conn:
                    content = (
                        conn.execute(
                            select(asset_contents).where(asset_contents.c.asset_id == asset["id"])
                        )
                        .mappings()
                        .first()
                    )
                    pages = json.loads(content["pages_json"] or "[]") if content else []
                    samples = [
                        (page.get("page"), page.get("text", ""), False)
                        for page in pages
                        if isinstance(page, dict)
                    ]
                    if not samples and content:
                        samples = [(None, content["raw_text"] or "", False)]
                    samples.sort(
                        key=lambda item: sum(term in item[1].casefold() for term in terms),
                        reverse=True,
                    )
                    if asset["summary"]:
                        description = (None, asset["summary"], True)
                        if asset["category"] == "images":
                            samples.insert(0, description)
                        else:
                            samples.insert(1, description)
                    usable = 0
                    for page, sample, is_summary in samples:
                        if usable == 2:
                            break
                        position = next(
                            (
                                sample.casefold().find(term)
                                for term in terms
                                if term in sample.casefold()
                            ),
                            0,
                        )
                        excerpt = safe_text(sample[max(0, position - 100) :], 600)
                        if not excerpt or SENSITIVE_TEXT.search(excerpt):
                            continue
                        identifier = f"S{len(snippets) + 1}"
                        snippets.append({"id": identifier, "text": excerpt})
                        folded = excerpt.casefold()
                        anchors.append(
                            next((folded.index(term) for term in terms if term in folded), 0)
                        )
                        references[identifier] = (asset, page, is_summary)
                        usable += 1
            except (ApiError, FeishuUnavailable, OSError):
                continue
        if not snippets:
            self.reply(row, "现有文件中没有足够证据回答。")
            return
        tier = qa_tier(question, {asset["id"] for asset, _, _ in references.values()})
        model = settings["agy_l3_model"] if tier == "L3" else settings["agy_l2_model"]

        def clip_snippets(length):
            clipped = []
            for snippet, anchor in zip(snippets, anchors, strict=True):
                text = snippet["text"]
                # Expand around the matched term, keeping any complete short snippet as-is.
                start = max(0, min(anchor - length // 4, len(text) - length))
                clipped.append({**snippet, "text": text[start : start + length]})
            return clipped

        # Give every selected source room in the request, including cross-document citations.
        snippets = fit_input_field(
            tier,
            {"question": question},
            "snippets",
            max(len(snippet["text"]) for snippet in snippets),
            clip_snippets,
        )
        if not snippets[0]["text"]:
            raise ApiError(
                413, "AI_INPUT_LIMIT", "The question leaves no room for external evidence."
            )
        result = self.runner.agy.feishu_qa(
            model,
            {
                "question": question,
                "snippets": snippets,
                "_asset_paths": [asset["relative_path"] for asset, _, _ in references.values()],
                "_authorized_once": authorized_once,
                "_authorization_key": f"feishu:{row['id']}" if authorized_once else None,
            },
            tier=tier,
        )
        claims = grounded(result, {item["id"]: item["text"] for item in snippets})
        lines = []
        try:
            for claim in claims:
                sources = []
                for citation in claim.citations:
                    asset, page, is_summary = references[citation.snippet_id]
                    with self.live_file(asset["id"]) as (live, _):
                        if live["updated_at"] != asset["updated_at"]:
                            raise FeishuUnavailable("FEISHU_FILE_CHANGED")
                    sources.append(
                        f"{display_filename(asset)}"
                        + (f" 第 {page} 页" if page else "")
                        + (
                            "（图片摘要）"
                            if is_summary and asset["category"] == "images"
                            else "（摘要）"
                            if is_summary
                            else ""
                        )
                        + (f" {self.link(asset)}" if self.link(asset) else "")
                    )
                text = text_only(claim.text)
                if text and not SENSITIVE_TEXT.search(text):
                    lines.append(f"{text}\n出处 {'、'.join(dict.fromkeys(sources))}")
        except (ApiError, FeishuUnavailable, OSError):
            lines = []
        self.reply(row, "\n".join(lines) if lines else "现有文件中没有足够证据回答。")

    def handle_text(self, row, payload, session, settings):
        text = payload["text"]
        if local := l0.handle(self, row, text, settings):
            return local, None, False, False
        authorized = re.fullmatch(r"授权本次问答[：:\s]+(.+)", text, flags=re.DOTALL)
        if authorized:
            question = authorized[1].strip()
            matches, total = self.lookup(question, request=question)
            try:
                self.answer(row, question, question, matches, settings, authorized_once=True)
                return "qa_with_citations", None, False, False
            except ApiError:
                asset = self.deliver_search(row, question, matches, total, settings, fallback=True)
                return "search_and_send", asset, False, True
        intent, argument = command(text)
        if intent == "save_note":
            if settings["save_text_as_note"]:
                return intent, None, self.publish(row, session, payload, note=argument), False
            self.reply(row, self.note_disabled())
        elif intent == "system_status":
            with self.db.read() as conn:
                pending = store.count_pending(conn)
                jobs = conn.scalar(
                    select(func.count())
                    .select_from(index_jobs)
                    .where(index_jobs.c.status.in_(("pending", "scanning", "parsing")))
                )
            self.reply(
                row,
                f"LifeVault 飞书助手在线。待处理飞书消息 {max(0, pending - 1)}，运行或等待的后台任务 {jobs}。",
            )
        elif intent == "recent_files":
            self.list_candidates(row, *self.lookup())
        elif intent == "select_candidate":
            return intent, self.select(row, payload, session, argument, settings), False, False
        elif intent in {"confirm_pending", "undo_last"}:
            result = self.archive_action(row, payload, session, undo=intent == "undo_last")
            return intent, result, False, False
        elif intent == "reset_session":
            with self.db.write() as conn:
                store.save_session(
                    conn,
                    row,
                    candidate_asset_ids_json="[]",
                    candidate_reply_message_id=None,
                    candidates_expire_at=None,
                    turn_summaries_json="[]",
                    pending_action_json=None,
                    pending_expires_at=None,
                    last_action_asset_id=None,
                    last_archive_log_id=None,
                    revision=session.get("revision", 0) + 1,
                )
            self.reply(row, "已清空当前会话。")
        elif RECENT_REFERENCE.fullmatch(text):
            return (
                "search_and_send",
                self.send_recent_reference(row, session, text, settings),
                False,
                False,
            )
        else:
            return self.handle_natural(row, session, text, settings)
        return intent, None, False, False

    def handle_natural(self, row, session, text, settings):
        model = settings["agy_l2_model"]
        try:
            decision = self.runner.agy.feishu_intent(
                model,
                {
                    "text": text,
                    "candidate_count": len(
                        json.loads(session.get("candidate_asset_ids_json", "[]"))
                    ),
                    "has_pending_action": bool(session.get("pending_action_json")),
                    "recent_turns": json.loads(session.get("turn_summaries_json", "[]"))[-3:],
                },
            )
            intent = decision.intent
            if intent in {"search_and_send", "qa_with_citations"}:
                matches, total = self.lookup(decision.query, request=text)
                if (
                    not matches
                    and search_phrase(decision.query).casefold() != search_phrase(text).casefold()
                ):
                    matches, total = self.lookup(text, request=text)
                if intent == "qa_with_citations":
                    self.answer(row, text, decision.query, matches, settings)
                else:
                    return (
                        intent,
                        self.deliver_search(row, text, matches, total, settings),
                        False,
                        False,
                    )
            elif intent == "recent_files":
                self.list_candidates(row, *self.lookup())
            else:
                self.reply(
                    row,
                    {
                        "select_candidate": "请回复候选文件的编号。",
                        "undo_last": "请回复「撤销」执行。",
                        "confirm_pending": "请回复「确认」执行。",
                        "system_status": "LifeVault 飞书助手在线。",
                        "save_note": (
                            "请回复「保存笔记」并附上要保存的文本。"
                            if settings["save_text_as_note"]
                            else self.note_disabled()
                        ),
                    }[intent],
                )
            return intent, None, False, False
        except ApiError:
            matches, total = self.lookup(text, request=text)
            asset = self.deliver_search(row, text, matches, total, settings, fallback=True)
            return "search_and_send", asset, False, True

    def dispatch(self, row):
        if not self.worker.permitted(row):
            store.finish(self.db, row, "rejected")
            return
        with self.db.read() as conn:
            session = store.session(conn, row)
            settings = preferences(conn, self.worker.config)
        if row["effect_ref_json"] and row["effect_state"] == "applied":
            self.follow_up(row, session, settings)
            return
        payload = json.loads(row["payload_json"])
        if row["message_type"] == "text":
            intent, asset, waiting, fallback = self.handle_text(row, payload, session, settings)
        else:
            intent, asset, fallback = "receive_attachment", None, False
            waiting = self.publish(row, session, payload)
        if waiting:
            return
        status = "fallback" if fallback else "completed"
        if intent != "reset_session":
            with self.db.write() as conn:
                latest = store.session(conn, row)
                turns = json.loads(latest.get("turn_summaries_json", "[]"))
                store.save_session(
                    conn, row, turn_summaries_json=json.dumps([*turns, f"{intent}: {status}"][-3:])
                )
        store.finish(self.db, row, status, intent=intent, asset=asset)
