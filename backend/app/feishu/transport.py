"""Feishu's official WS framing over a guarded, same-host HTTPS/WSS transport."""

import asyncio
import http.client
import ipaddress
import json
import logging
import re
import socket
import ssl
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import BoundedSemaphore, Thread, Timer
from time import monotonic
from urllib.parse import parse_qs, quote, urlsplit
from uuid import UUID, uuid4

API_HOST = "open.feishu.cn"
DISCOVERY_PATH = "/callback/ws/endpoint"
WS_HOST = "msg-frontier.feishu.cn"
FAKE_IP = ipaddress.ip_network("198.18.0.0/15")
CHUNK = 256 * 1024
MAX_CONTROL = 128 * 1024
DISCOVERY_TIMEOUT = 5
_DNS_SLOTS = BoundedSemaphore(4)
_WS_LOG = logging.Logger("lifevault-feishu-private-transport")
_WS_LOG.addHandler(logging.NullHandler())
_WS_LOG.propagate = False
ID = re.compile(r"[A-Za-z0-9_-]{1,200}")


class FeishuUnavailable(Exception):
    pass


class Oversize(FeishuUnavailable):
    pass


class FeishuRateLimited(FeishuUnavailable):
    def __init__(self, retry_after=None):
        super().__init__("FEISHU_RATE_LIMITED")
        self.retry_after = retry_after


class FeishuDeliveryUnknown(FeishuUnavailable):
    pass


class FeishuSendRejected(FeishuUnavailable):
    pass


def resolve(host):
    if host not in (API_HOST, WS_HOST):
        raise FeishuUnavailable("FEISHU_HOST_BLOCKED")
    if not _DNS_SLOTS.acquire(blocking=False):
        raise FeishuUnavailable("FEISHU_DNS_BUSY")
    result = Queue(maxsize=1)

    def lookup():
        try:
            result.put(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM))
        except OSError:
            result.put(None)
        finally:
            _DNS_SLOTS.release()

    Thread(target=lookup, name="lifevault-feishu-dns", daemon=True).start()
    try:
        records = result.get(timeout=DISCOVERY_TIMEOUT)
    except Empty:
        raise TimeoutError from None
    if not records:
        raise FeishuUnavailable("FEISHU_DNS_EMPTY")
    addresses = []
    for answer in records:
        address = ipaddress.ip_address(answer[4][0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        fake = isinstance(address, ipaddress.IPv4Address) and address in FAKE_IP
        if not fake and (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or address.is_link_local
            or address.is_loopback
            or address.is_unspecified
            or (isinstance(address, ipaddress.IPv6Address) and address.scope_id)
        ):
            raise FeishuUnavailable("FEISHU_ADDRESS_BLOCKED")
        addresses.append(str(address))
    if not addresses:
        raise FeishuUnavailable("FEISHU_DNS_EMPTY")
    return addresses[0]


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, address, deadline):
        super().__init__(API_HOST, timeout=DISCOVERY_TIMEOUT, context=ssl.create_default_context())
        self.address = address
        self.deadline = deadline
        self.transport_socket = None

    def remaining(self):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        return min(remaining, 5)

    def interrupt(self):
        if self.transport_socket is not None:
            try:
                self.transport_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def connect(self):
        family = socket.AF_INET6 if ":" in self.address else socket.AF_INET
        raw = socket.socket(family, socket.SOCK_STREAM)
        try:
            raw.settimeout(self.remaining())
            raw.connect((self.address, 443))
            raw.settimeout(self.remaining())
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            self.transport_socket = self.sock
        except BaseException:
            raw.close()
            raise

    def send(self, data):
        if self.sock is None:
            self.connect()
        self.sock.settimeout(self.remaining())
        super().send(data)


def connect_ws(url, **kwargs):
    from websockets.asyncio.client import connect

    class GuardedConnection(connect):
        def process_redirect(self, exc):
            # The opening ticket belongs to the original, verified Feishu endpoint.
            return exc

    return GuardedConnection(url, **kwargs)


def checked_ws_url(url):
    try:
        if not isinstance(url, str) or len(url) > 4096:
            raise ValueError
        parsed = urlsplit(url)
        if (
            parsed.scheme != "wss"
            or parsed.netloc not in (WS_HOST, f"{WS_HOST}:443")
            or parsed.path != "/ws/v2"
            or parsed.fragment
            or any(ord(char) < 33 for char in url)
        ):
            raise ValueError
        service = int(parse_qs(parsed.query, max_num_fields=20)["service_id"][0])
        if not 0 < service < 2**31:
            raise ValueError
        return service
    except (ValueError, KeyError, IndexError):
        raise FeishuUnavailable("FEISHU_WS_INVALID") from None


class Transport:
    def __init__(self, config):
        self.config = config
        self._token = None
        self._token_expiry = 0

    @contextmanager
    def request(
        self, method, path, *, body=None, headers=None, limit=MAX_CONTROL, timeout=30, media=False
    ):
        deadline = monotonic() + timeout
        connection = PinnedHTTPS(resolve(API_HOST), deadline)
        timer = Timer(max(0.001, deadline - monotonic()), connection.interrupt)
        timer.daemon = True
        try:
            connection.connect()
            connection.remaining()
            timer.start()
            connection.request(method, path, body=body, headers=headers or {})
            connection.sock.settimeout(connection.remaining())
            with connection.getresponse() as response:
                proactive = path == "/open-apis/im/v1/messages?receive_id_type=chat_id"
                if response.status == 429 and proactive:
                    hint = response.getheader("Retry-After", "")
                    raise FeishuRateLimited(min(3600, int(hint)) if hint.isdecimal() else None)
                if response.status != 200 and not (proactive and response.status == 400):
                    if proactive and response.status in {301, 302, 303, 307, 308, 401, 403, 404}:
                        raise FeishuSendRejected("FEISHU_SEND_REJECTED")
                    raise FeishuUnavailable("FEISHU_HTTP_FAILED")
                if (
                    media
                    and response.getheader("Content-Type", "").split(";")[0] == "application/json"
                    and not response.getheader("Content-Disposition")
                ):
                    raise FeishuUnavailable("FEISHU_MEDIA_FAILED")
                declared = response.getheader("Content-Length")
                if declared is not None and int(declared) > limit:
                    raise Oversize("FEISHU_OVERSIZE")

                def chunks():
                    total = 0
                    while True:
                        connection.transport_socket.settimeout(connection.remaining())
                        chunk = response.read1(min(CHUNK, limit - total + 1))
                        if not chunk:
                            if declared is not None and total != int(declared):
                                raise FeishuUnavailable("FEISHU_TRUNCATED")
                            break
                        total += len(chunk)
                        if total > limit:
                            raise Oversize("FEISHU_OVERSIZE")
                        yield chunk

                yield chunks()
        finally:
            timer.cancel()
            connection.close()

    def json_request(self, method, path, *, payload=None, headers=None, body=None, timeout=15):
        headers = dict(headers or {})
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        with self.request(method, path, body=body, headers=headers, timeout=timeout) as chunks:
            data = json.loads(b"".join(chunks))
        if not isinstance(data, dict) or data.get("code") != 0:
            raise FeishuUnavailable("FEISHU_PROVIDER_FAILED")
        return data

    def discover(self):
        result = self.json_request(
            "POST",
            DISCOVERY_PATH,
            timeout=DISCOVERY_TIMEOUT,
            payload={
                "AppID": self.config.feishu_app_id,
                "AppSecret": self.config.feishu_app_secret,
            },
            headers={"locale": "zh"},
        )["data"]
        url = result["URL"]
        return url, checked_ws_url(url), result.get("ClientConfig") or {}

    def authorization(self):
        if monotonic() >= self._token_expiry:
            response = self.json_request(
                "POST",
                "/open-apis/auth/v3/tenant_access_token/internal",
                payload={
                    "app_id": self.config.feishu_app_id,
                    "app_secret": self.config.feishu_app_secret,
                },
                timeout=DISCOVERY_TIMEOUT,
            )
            self._token = response["tenant_access_token"]
            self._token_expiry = monotonic() + max(30, int(response["expire"]) - 60)
        return {"Authorization": f"Bearer {self._token}"}

    def download(self, message_id, key, kind, limit):
        if not ID.fullmatch(message_id) or not ID.fullmatch(key) or kind not in {"image", "file"}:
            raise FeishuUnavailable("FEISHU_INVALID_RESOURCE")
        return self.request(
            "GET",
            f"/open-apis/im/v1/messages/{message_id}/resources/{key}?type={kind}",
            headers=self.authorization(),
            limit=limit,
            media=True,
        )

    def upload(self, descriptor, filename, size, *, image=False):
        boundary = uuid4().hex
        resource = "image" if image else "file"
        fields = (
            {"image_type": "message"} if image else {"file_type": "stream", "file_name": filename}
        )
        prefix = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            for key, value in fields.items()
        )
        prefix += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{resource}"; '
            f'filename="{quote(Path(filename).name, safe=".")}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        suffix = f"\r\n--{boundary}--\r\n".encode()

        def stream():
            yield prefix
            remaining = size
            while remaining:
                chunk = descriptor.read(min(remaining, CHUNK))
                if not chunk:
                    raise FeishuUnavailable("FEISHU_FILE_CHANGED")
                remaining -= len(chunk)
                yield chunk
            yield suffix

        data = self.json_request(
            "POST",
            f"/open-apis/im/v1/{resource}s",
            body=stream(),
            headers={
                **self.authorization(),
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(prefix) + size + len(suffix)),
            },
            timeout=40,
        )["data"]
        return data[f"{resource}_key"]

    def reply(self, message_id, kind, content, reply_id):
        if not ID.fullmatch(message_id):
            raise FeishuUnavailable("FEISHU_INVALID_MESSAGE")
        payload = {
            "msg_type": kind,
            "content": json.dumps(content, ensure_ascii=False),
            "uuid": reply_id,
        }
        return self.json_request(
            "POST",
            f"/open-apis/im/v1/messages/{message_id}/reply",
            payload=payload,
            headers=self.authorization(),
        )["data"]["message_id"]

    def send(self, chat_id, text, delivery_uuid):
        if chat_id not in self.config.feishu_allowed_chat_ids or not ID.fullmatch(chat_id):
            raise FeishuSendRejected("FEISHU_RECIPIENT_DENIED")
        try:
            key = str(UUID(delivery_uuid))
        except (ValueError, TypeError, AttributeError):
            raise FeishuSendRejected("FEISHU_INVALID_UUID") from None
        # Token acquisition happens before attempting the delivery, so it is safe to retry.
        try:
            headers = self.authorization()
        except (OSError, ValueError, KeyError, FeishuUnavailable) as exc:
            raise FeishuRateLimited() from exc
        headers["Content-Type"] = "application/json"
        payload = json.dumps(
            {
                "receive_id": chat_id,
                "msg_type": "text",
                "uuid": key,
                "content": json.dumps({"text": text}, ensure_ascii=False),
            },
            ensure_ascii=False,
        ).encode()
        try:
            with self.request(
                "POST",
                "/open-apis/im/v1/messages?receive_id_type=chat_id",
                body=payload,
                headers=headers,
                timeout=10,
            ) as chunks:
                data = json.loads(b"".join(chunks))
            if data["code"] == 230020:
                raise FeishuRateLimited()
            if data["code"] != 0:
                raise FeishuSendRejected("FEISHU_SEND_REJECTED")
            if not data["data"]["message_id"]:
                raise ValueError
            return data["data"]["message_id"]
        except (FeishuRateLimited, FeishuSendRejected):
            raise
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            TypeError,
            KeyError,
            FeishuUnavailable,
        ):
            raise FeishuDeliveryUnknown("FEISHU_DELIVERY_UNKNOWN") from None


async def receive_events(transport, ingest, connected):
    from lark_oapi.ws.pb.pbbp2_pb2 import Frame

    # Shielding here is intentionally avoided so stop/reconnect can cancel discovery.
    url, service, config = await asyncio.wait_for(
        asyncio.to_thread(transport.discover), DISCOVERY_TIMEOUT
    )
    address = await asyncio.wait_for(asyncio.to_thread(resolve, WS_HOST), DISCOVERY_TIMEOUT)
    fragments = {}
    async with connect_ws(
        url,
        host=address,
        port=443,
        server_hostname=WS_HOST,
        ssl=ssl.create_default_context(),
        logger=_WS_LOG,
        proxy=None,
        open_timeout=DISCOVERY_TIMEOUT,
        close_timeout=2,
        max_size=MAX_CONTROL,
    ) as ws:
        connected()
        interval = min(120, max(5, int(config.get("PingInterval", 30))))
        ping_due = monotonic()
        pong_by = None
        while True:
            now = monotonic()
            if pong_by is not None and now >= pong_by:
                raise FeishuUnavailable("FEISHU_PONG_TIMEOUT")
            if now >= ping_due:
                ping = Frame(service=service, method=0, SeqID=0, LogID=0)
                ping.headers.add(key="type", value="ping")
                await ws.send(ping.SerializeToString())
                ping_due = now + interval
                if pong_by is None:
                    pong_by = now + max(10, interval * 2)
            receive_by = min(ping_due, pong_by or ping_due)
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(0.01, receive_by - monotonic()))
            except TimeoutError:
                continue
            if not isinstance(raw, bytes):
                continue
            frame = Frame.FromString(raw)
            headers = {header.key: header.value for header in frame.headers}
            if frame.method == 0 and headers.get("type") == "pong":
                pong_by = None
                if frame.payload:
                    interval = min(
                        120, max(5, int(json.loads(frame.payload).get("PingInterval", interval)))
                    )
                continue
            if frame.method != 1 or headers.get("type") != "event":
                continue
            size = int(headers.get("sum", "1"))
            seq = int(headers.get("seq", "0"))
            payload = frame.payload
            if size > 1:
                now = monotonic()
                fragments = {key: val for key, val in fragments.items() if val[0] > now}
                key = headers["message_id"]
                if not 0 <= seq < size <= 8 or (len(fragments) >= 16 and key not in fragments):
                    continue
                _, parts = fragments.setdefault(key, (now + 5, [None] * size))
                if len(parts) != size:
                    continue
                parts[seq] = payload
                if None in parts:
                    continue
                payload = b"".join(parts)
                del fragments[key]
                if len(payload) > MAX_CONTROL:
                    continue
            start = monotonic()
            try:
                accepted = await asyncio.wait_for(
                    asyncio.to_thread(ingest, json.loads(payload)), 2.4
                )
            except (TimeoutError, ValueError):
                accepted = False
            frame.headers.add(key="biz_rt", value=str(int((monotonic() - start) * 1000)))
            frame.payload = b'{"code":200}' if accepted else b'{"code":500}'
            await ws.send(frame.SerializeToString())
