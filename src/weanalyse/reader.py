"""Local message archive, lightweight chat UI and Datasette integration.

The archive is deliberately separate from the offline report: raw message text
never needs to be embedded in an HTML payload. A small ASGI wrapper supplies
the chat UI and read-only JSON endpoints; Datasette still supplies table JSON,
filtering and row views.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import html
import http.client
import json
import os
import re
import secrets
import socket
import sqlite3
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote

from .media import MediaResolver, MediaUnavailable
from .models import CONVERSATION_KINDS, MESSAGE_KIND_LABELS, MESSAGE_KINDS, Dataset, MediaRef, get_zoneinfo

__all__ = ["conversation_ref", "write_archive", "ReaderError", "ReaderManager"]

ARCHIVE_SCHEMA_VERSION = 2
MEDIA_INDEX_SCHEMA_VERSION = 1
MEDIA_REFERENCE_RE = re.compile(r"^[0-9a-f]{32}$")
MEDIA_ROUTE_PREFIX = "/reader-api/media/"
MEDIA_MIME_LIMITS = {
    "image/jpeg": 20 * 1024 * 1024,
    "image/png": 20 * 1024 * 1024,
    "image/gif": 20 * 1024 * 1024,
    "image/webp": 20 * 1024 * 1024,
    "audio/wav": 50 * 1024 * 1024,
    "audio/x-wav": 50 * 1024 * 1024,
    "video/mp4": 256 * 1024 * 1024,
}


def _media_sidecar_path(archive: Path, catalog: str) -> Path:
    return archive.with_name(f".{archive.name}.{catalog}.private-media.sqlite3")
READER_WEB_DIR = Path(__file__).resolve().parent / "web"
READER_PAGE_PATH = "/messages/messages"
READER_ASSETS = {
    "/reader-static/reader.css": ("reader.css", "text/css; charset=utf-8"),
    "/reader-static/reader.js": ("reader.js", "text/javascript; charset=utf-8"),
}
MESSAGE_SORT_COLUMNS = {
    "id": "id",
    "timestamp": "timestamp",
    "local_time": "local_time",
    "conversation": "conversation",
    "sender": "sender",
    "kind": "kind",
}

# Message.text is the only content field in the current normalized model.  For
# non-text messages it can contain either a readable summary or XML-ish source
# metadata.  Extract a small, fixed allowlist without evaluating XML,
# resolving external entities, following URLs, or treating values as local paths.
_METADATA_VALUE_LIMIT = 500
_MEDIA_PREVIEW_KINDS = {"image": "image", "sticker": "image", "voice": "audio", "video": "video"}
_MEDIA_UNAVAILABLE_REASON = "当前归档未保存可验证的本地媒体文件或路径，仅提供消息摘要与元数据，无法预览或播放。"
_METADATA_SPECS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "image": (
        ("md5", "attr", "媒体 MD5"), ("length", "attr", "文件长度参数"),
        ("hdlength", "attr", "高清文件长度参数"), ("width", "attr", "宽度参数"), ("height", "attr", "高度参数"),
    ),
    "voice": (
        ("voicelength", "attr", "语音时长参数（源值）"), ("length", "attr", "长度参数"),
        ("voiceformat", "attr", "语音格式"), ("fromusername", "attr", "发送方标识"),
    ),
    "video": (
        ("md5", "attr", "媒体 MD5"), ("length", "attr", "文件长度参数"),
        ("playlength", "attr", "播放时长参数（源值）"), ("format", "attr", "视频格式"),
    ),
    "sticker": (("desc", "attr", "表情描述"), ("md5", "attr", "表情 MD5"), ("type", "attr", "表情类型参数")),
    "link": (("title", "text", "标题"), ("des", "text", "描述"), ("url", "text", "链接（纯文本）")),
    "location": (
        ("poiname", "attr", "地点"), ("label", "attr", "位置标签"),
        ("x", "attr", "纬度（源值）"), ("y", "attr", "经度（源值）"), ("scale", "attr", "缩放参数"),
    ),
    "card": (("nickname", "attr", "名片昵称"), ("username", "attr", "名片标识")),
    "call": (("voipType", "attr", "通话类型参数"), ("voip", "attr", "通话标识参数")),
    "file": (
        ("title", "text", "文件名/标题"), ("fileext", "attr", "扩展名"), ("totallen", "attr", "文件长度参数"),
    ),
    "transfer": (("title", "text", "转账说明"), ("des", "text", "描述"), ("feedesc", "attr", "转账备注")),
    "redpacket": (("title", "text", "红包标题"), ("sendertitle", "attr", "发送者标题")),
    "quote": (("title", "text", "引用摘要"), ("displayname", "attr", "被引用者")),
    "applet": (("title", "text", "小程序标题"), ("username", "attr", "小程序标识"), ("appid", "text", "应用标识")),
    "system": (("text", "text", "系统通知文本"),),
}
_SUMMARY_KEYS = {
    "sticker": ("desc",), "link": ("title", "des"), "location": ("poiname", "label"),
    "card": ("nickname",), "file": ("title",), "transfer": ("title", "des"),
    "redpacket": ("title", "sendertitle"), "quote": ("title",), "applet": ("title",),
    "system": ("text",),
}


class _ReaderAPIError(ValueError):
    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _one_param(params: dict[str, list[str]], name: str, default: str | None = None) -> str | None:
    values = params.get(name)
    if not values:
        return default
    if len(values) != 1:
        raise _ReaderAPIError(f"参数 {name} 只能出现一次。")
    return values[0]


def _integer_param(
    params: dict[str, list[str]], name: str, default: int | None = None, *, minimum: int | None = None,
    maximum: int | None = None,
) -> int | None:
    raw = _one_param(params, name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise _ReaderAPIError(f"参数 {name} 必须是整数。") from exc
    if not -(2**63) <= value < 2**63:
        raise _ReaderAPIError(f"参数 {name} 超出 SQLite 整数范围。")
    if minimum is not None and value < minimum or maximum is not None and value > maximum:
        bounds = f"{minimum}–{maximum}" if minimum is not None and maximum is not None else "有效"
        raise _ReaderAPIError(f"参数 {name} 必须在{bounds}范围内。")
    return value


def _check_params(params: dict[str, list[str]], allowed: set[str]) -> None:
    unexpected = sorted(set(params) - allowed)
    if unexpected:
        raise _ReaderAPIError("不支持的查询参数：" + "、".join(unexpected))


def _contains_pattern(value: str) -> str:
    """Make LIKE perform a literal substring match rather than a pattern match."""
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _metadata_value(value: str) -> str:
    value = re.sub(r"\s+", " ", html.unescape(value)).strip()
    if value.startswith("<![CDATA[") and value.endswith("]]>"):
        value = value[len("<![CDATA["):-len("]]>")].strip()
    if len(value) > _METADATA_VALUE_LIMIT:
        return value[:_METADATA_VALUE_LIMIT - 1] + "…"
    return value


def _xml_attribute(raw: str, name: str) -> str:
    match = re.search(
        rf"(?<![A-Za-z0-9_:.-]){re.escape(name)}\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", raw, re.IGNORECASE,
    )
    if match is None:
        return ""
    return _metadata_value(match.group(1) if match.group(1) is not None else match.group(2))


def _xml_text(raw: str, name: str) -> str:
    match = re.search(
        rf"<{re.escape(name)}(?:\s[^>]*)?>(.*?)</{re.escape(name)}>", raw, re.IGNORECASE | re.DOTALL,
    )
    return _metadata_value(match.group(1)) if match is not None else ""


def _message_presentation(kind: str, text: str) -> dict[str, Any]:
    """Return display-only metadata; never turn source strings into resources."""
    raw = text.strip()
    is_raw_payload = raw.startswith("<") and ">" in raw
    metadata: list[dict[str, str]] = []
    if is_raw_payload:
        for key, source, label in _METADATA_SPECS.get(kind, ()):
            value = _xml_attribute(raw, key) if source == "attr" else _xml_text(raw, key)
            if value:
                metadata.append({"key": key, "label": label, "value": value})
        summary = ""
        for key in _SUMMARY_KEYS.get(kind, ()):
            match = next((item for item in metadata if item["key"] == key), None)
            if match:
                summary = match["value"]
                break
    else:
        summary = text
    presentation: dict[str, Any] = {
        "label": MESSAGE_KIND_LABELS.get(kind, MESSAGE_KIND_LABELS["other"]),
        "summary": summary,
        "metadata": metadata,
        "has_raw_payload": is_raw_payload,
    }
    if kind in _MEDIA_PREVIEW_KINDS:
        presentation["media"] = {
            "status": "unavailable",
            "kind": _MEDIA_PREVIEW_KINDS[kind],
            "reason": _MEDIA_UNAVAILABLE_REASON,
        }
    return presentation


class _ReaderASGIApp:
    """Intercept only chat UI routes and delegate everything else to Datasette."""

    def __init__(self, datasette_app: Any, archive: Path, allowed_hosts: set[str]) -> None:
        self.datasette_app = datasette_app
        self.archive = archive
        self.allowed_hosts = allowed_hosts
        self.media_key = secrets.token_urlsafe(24)
        self._media_resolver: MediaResolver | None = None
        self._media_temporary: tempfile.TemporaryDirectory | None = None
        self._media_init_lock = threading.Lock()
        self._has_media_ref = False
        self._media_catalog = ""
        self._media_sidecar: Path | None = None
        self._inspect_media_archive()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            raw_host = next(
                (value for key, value in scope.get("headers", []) if key.lower() == b"host"), b"",
            )
            try:
                host = raw_host.decode("ascii").lower()
            except UnicodeDecodeError:
                host = ""
            if host not in self.allowed_hosts:
                _status, content_type, body = self._json(
                    {"error": "只允许通过本机阅读器地址访问。"}, status=403,
                )
                await send({"type": "http.response.start", "status": 403, "headers": [
                    (b"content-type", content_type.encode("ascii")),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                ]})
                await send({"type": "http.response.body", "body": body})
                return
        path = scope.get("path", "")
        is_media = path.startswith(MEDIA_ROUTE_PREFIX)
        custom = path == READER_PAGE_PATH or path in READER_ASSETS or is_media or path in {
            "/reader-api/conversations", "/reader-api/messages",
        }
        if scope.get("type") != "http" or not custom:
            await self.datasette_app(scope, receive, send)
            return
        method = str(scope.get("method", "GET")).upper()
        extra_headers: list[tuple[bytes, bytes]] = []
        stream: tuple[Path, int, int] | None = None
        if method not in {"GET", "HEAD"}:
            status, content_type, body = self._json(
                {"error": "消息阅读器接口只支持 GET。"}, status=405,
            )
        else:
            try:
                if is_media:
                    status, content_type, body, extra_headers, stream = await asyncio.to_thread(
                        self._dispatch_media, path, scope,
                    )
                else:
                    status, content_type, body = await asyncio.to_thread(self._dispatch, path, scope)
            except _ReaderAPIError as exc:
                status, content_type, body = self._json({"error": str(exc)}, status=exc.status)
            except MediaUnavailable as exc:
                status = {"not_found": 404, "timeout": 504, "unsupported": 415}.get(exc.code, 422)
                status, content_type, body = self._json({"error": exc.safe_message, "code": exc.code}, status=status)
            except (OSError, sqlite3.Error, UnicodeError, ValueError):
                status, content_type, body = self._json(
                    {"error": "读取消息数据库失败，请重新打开归档后重试。"}, status=500,
                )
        headers = extra_headers + [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(stream[2] - stream[1] + 1 if stream is not None else len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"no-referrer"),
            (
                b"content-security-policy",
                b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                b"media-src 'self' data:; "
                b"connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                b"form-action 'none'",
            ),
        ]
        if method not in {"GET", "HEAD"}:
            headers.append((b"allow", b"GET, HEAD"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        if stream is not None and method != "HEAD":
            path, start, end = stream
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = await asyncio.to_thread(handle.read, min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    await send({"type": "http.response.body", "body": chunk, "more_body": remaining > 0})
            return
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else body})

    def _dispatch(self, path: str, scope: dict[str, Any]) -> tuple[int, str, bytes]:
        if path == READER_PAGE_PATH:
            return 200, "text/html; charset=utf-8", (READER_WEB_DIR / "reader.html").read_bytes()
        if path in READER_ASSETS:
            filename, content_type = READER_ASSETS[path]
            return 200, content_type, (READER_WEB_DIR / filename).read_bytes()
        raw_query = scope.get("query_string", b"")
        try:
            params = parse_qs(
                raw_query.decode("utf-8"), keep_blank_values=True, max_num_fields=50, errors="strict",
            )
        except (UnicodeError, ValueError) as exc:
            raise _ReaderAPIError("查询字符串无效或参数过多。") from exc
        if path == "/reader-api/conversations":
            return self._json(self._conversations(params))
        return self._json(self._messages(params))

    @staticmethod
    def _json(payload: dict[str, Any], *, status: int = 200) -> tuple[int, str, bytes]:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        return status, "application/json; charset=utf-8", body

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.archive.as_uri() + "?mode=ro", uri=True, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        return connection

    def _inspect_media_archive(self) -> None:
        connection = self._connect()
        try:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(messages)")}
            self._has_media_ref = "media_ref" in columns
            if not self._has_media_ref:
                return
            metadata = dict(connection.execute("SELECT key, value FROM metadata"))
            archive_id = str(metadata.get("archive_id", ""))
            catalog = str(metadata.get("media_catalog", ""))
            if not MEDIA_REFERENCE_RE.fullmatch(archive_id) or not MEDIA_REFERENCE_RE.fullmatch(catalog):
                return
            sidecar = _media_sidecar_path(self.archive, catalog)
            if not sidecar.is_file():
                return
            private = sqlite3.connect(sidecar.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                private.execute("PRAGMA query_only=ON")
                version = private.execute("PRAGMA user_version").fetchone()[0]
                private_metadata = dict(private.execute("SELECT key, value FROM metadata"))
                if version != MEDIA_INDEX_SCHEMA_VERSION or private_metadata.get("archive_id") != archive_id:
                    return
                private.execute("SELECT media_ref FROM media LIMIT 1").fetchone()
            finally:
                private.close()
            self._media_catalog = catalog
            self._media_sidecar = sidecar
        except (OSError, sqlite3.Error, ValueError):
            self._media_catalog = ""
            self._media_sidecar = None
        finally:
            connection.close()

    def _media_connect(self) -> sqlite3.Connection:
        if self._media_sidecar is None:
            raise MediaUnavailable("unavailable", "此归档没有可用的本地媒体索引。")
        connection = sqlite3.connect(self._media_sidecar.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        return connection

    def _media_availability(self, references: list[str]) -> set[str]:
        if not references or self._media_sidecar is None:
            return set()
        placeholders = ",".join("?" for _ in references)
        connection = self._media_connect()
        try:
            rows = connection.execute(
                f"SELECT media_ref FROM media WHERE media_ref IN ({placeholders})", references,
            ).fetchall()
            return {str(row[0]) for row in rows}
        finally:
            connection.close()

    def _media_record(self, reference: str) -> tuple[str, str, dict]:
        connection = self._media_connect()
        try:
            row = connection.execute(
                "SELECT provider, kind, locator_json FROM media WHERE media_ref = ?", (reference,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise MediaUnavailable("not_found", "媒体不存在或索引已失效。")
        locator = json.loads(row["locator_json"])
        if not isinstance(locator, dict):
            raise MediaUnavailable("unavailable", "媒体索引无效，无法读取该文件。")
        return str(row["provider"]), str(row["kind"]), locator

    def _resolver(self) -> MediaResolver:
        with self._media_init_lock:
            if self._media_resolver is None:
                self._media_temporary = tempfile.TemporaryDirectory(prefix="weanalyse-media-")
                self._media_resolver = MediaResolver(Path(self._media_temporary.name))
            return self._media_resolver

    @staticmethod
    def _byte_range(value: str, size: int) -> tuple[int, int]:
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", value.strip())
        if not match or size <= 0 or (not match.group(1) and not match.group(2)):
            raise _ReaderAPIError("媒体 Range 请求无效。", status=416)
        if not match.group(1):
            length = int(match.group(2))
            if length <= 0:
                raise _ReaderAPIError("媒体 Range 请求无效。", status=416)
            start, end = max(0, size - length), size - 1
        else:
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else size - 1
            end = min(end, size - 1)
        if start < 0 or start >= size or end < start:
            raise _ReaderAPIError("媒体 Range 超出文件大小。", status=416)
        return start, end

    def _dispatch_media(
        self, path: str, scope: dict[str, Any],
    ) -> tuple[int, str, bytes, list[tuple[bytes, bytes]], tuple[Path, int, int]]:
        reference = path[len(MEDIA_ROUTE_PREFIX):]
        if not MEDIA_REFERENCE_RE.fullmatch(reference):
            raise _ReaderAPIError("媒体引用无效。", status=404)
        try:
            params = parse_qs(scope.get("query_string", b"").decode("utf-8"), keep_blank_values=True, max_num_fields=5)
        except (UnicodeError, ValueError) as exc:
            raise _ReaderAPIError("媒体请求参数无效。") from exc
        _check_params(params, {"key"})
        key = _one_param(params, "key", "") or ""
        if not hmac.compare_digest(key, self.media_key):
            raise _ReaderAPIError("媒体访问令牌无效。", status=403)
        _provider, kind, locator = self._media_record(reference)
        fields = {field.name for field in dataclasses.fields(MediaRef)}
        ref = MediaRef(**{key: value for key, value in locator.items() if key in fields})
        resource = self._resolver().resolve(ref, kind)
        media_path = resource.path.resolve(strict=True)
        if media_path.is_symlink() or not media_path.is_file():
            raise MediaUnavailable("not_found", "本地媒体文件不存在或不可读取。")
        file_stat = media_path.stat()
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if reparse and getattr(file_stat, "st_file_attributes", 0) & reparse:
            raise MediaUnavailable("not_found", "本地媒体路径不安全。")
        mime = str(resource.mime).split(";", 1)[0].strip().lower()
        if mime not in MEDIA_MIME_LIMITS or file_stat.st_size > MEDIA_MIME_LIMITS[mime]:
            raise MediaUnavailable("unsupported", "媒体格式或大小超出安全限制。")
        size = file_stat.st_size
        if size <= 0:
            raise MediaUnavailable("not_found", "本地媒体文件为空或已损坏。")
        range_header = next(
            (value.decode("ascii") for key, value in scope.get("headers", []) if key.lower() == b"range"), "",
        )
        start, end = self._byte_range(range_header, size) if range_header else (0, max(0, size - 1))
        status = 206 if range_header else 200
        extra = [(b"accept-ranges", b"bytes"), (b"cross-origin-resource-policy", b"same-origin")]
        if status == 206:
            extra.append((b"content-range", f"bytes {start}-{end}/{size}".encode("ascii")))
        return status, mime, b"", extra, (media_path, start, end)

    def close(self) -> None:
        if self._media_resolver is not None:
            self._media_resolver.close()
            self._media_resolver = None
        if self._media_temporary is not None:
            self._media_temporary.cleanup()
            self._media_temporary = None

    def _conversations(self, params: dict[str, list[str]]) -> dict[str, Any]:
        _check_params(params, {"q", "conversation_kind", "limit", "offset"})
        limit = _integer_param(params, "limit", 100, minimum=1, maximum=200)
        offset = _integer_param(params, "offset", 0, minimum=0)
        kind = _one_param(params, "conversation_kind")
        if kind is not None and kind not in CONVERSATION_KINDS:
            raise _ReaderAPIError("未知会话类型。")
        query = (_one_param(params, "q", "") or "").strip()
        conditions: list[str] = []
        values: list[Any] = []
        if query:
            conditions.append("conversation LIKE ? ESCAPE '\\'")
            values.append(_contains_pattern(query))
        if kind:
            conditions.append("conversation_kind = ?")
            values.append(kind)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        sql = (
            "SELECT conversation_ref, conversation, conversation_kind, COUNT(*) AS message_count, "
            "MAX(timestamp) AS latest_timestamp, MAX(local_time) AS latest_local_time "
            "FROM messages" + where + " GROUP BY conversation_ref, conversation, conversation_kind "
            "ORDER BY latest_timestamp DESC, conversation_ref ASC LIMIT ? OFFSET ?"
        )
        values.extend([limit + 1, offset])
        connection = self._connect()
        try:
            rows = connection.execute(sql, values).fetchmany(limit + 1)
        finally:
            connection.close()
        has_more = len(rows) > limit
        conversations = [dict(row) for row in rows[:limit]]
        return {
            "conversations": conversations,
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
            "next_offset": offset + limit if has_more else None,
        }

    def _messages(self, params: dict[str, list[str]]) -> dict[str, Any]:
        _check_params(params, {
            "conversation_ref", "conversation", "q", "before_id", "timestamp_gte", "timestamp_lte",
            "sender", "kind", "kind_not", "direction", "limit", "_sort", "_sort_desc",
        })
        limit = _integer_param(params, "limit", 50, minimum=1, maximum=200)
        before_id = _integer_param(params, "before_id", minimum=1)
        timestamp_gte = _integer_param(params, "timestamp_gte")
        timestamp_lte = _integer_param(params, "timestamp_lte")
        if timestamp_gte is not None and timestamp_lte is not None and timestamp_gte > timestamp_lte:
            raise _ReaderAPIError("timestamp_gte 不能大于 timestamp_lte。")
        sort_asc = _one_param(params, "_sort")
        sort_desc = _one_param(params, "_sort_desc")
        if sort_asc is not None and sort_desc is not None:
            raise _ReaderAPIError("_sort 与 _sort_desc 不能同时使用。")
        sort = sort_desc if sort_desc is not None else (sort_asc or "timestamp")
        if sort not in MESSAGE_SORT_COLUMNS:
            raise _ReaderAPIError("不支持的消息排序字段。")
        direction = "ASC" if sort_asc is not None else "DESC"
        sort_column = MESSAGE_SORT_COLUMNS[sort]
        kind = _one_param(params, "kind")
        if kind is not None and kind not in MESSAGE_KINDS:
            raise _ReaderAPIError("未知消息类型。")
        kind_not = _one_param(params, "kind_not")
        if kind_not is not None and kind_not not in MESSAGE_KINDS:
            raise _ReaderAPIError("未知排除消息类型。")
        direction_filter = _one_param(params, "direction")
        if direction_filter is not None and direction_filter not in {"sent", "received", "unknown"}:
            raise _ReaderAPIError("未知消息方向。")
        conversation_ref_filter = _one_param(params, "conversation_ref")
        if conversation_ref_filter is not None and (
            len(conversation_ref_filter) != 24
            or any(character not in "0123456789abcdef" for character in conversation_ref_filter)
        ):
            raise _ReaderAPIError("conversation_ref 必须是 24 位小写十六进制引用。")
        conditions: list[str] = []
        values: list[Any] = []
        exact_filters = {
            "conversation_ref": conversation_ref_filter,
            "conversation": _one_param(params, "conversation"),
            "sender": _one_param(params, "sender"),
            "kind": kind,
            "direction": direction_filter,
        }
        for column, value in exact_filters.items():
            if value is not None:
                conditions.append(column + " = ?")
                values.append(value)
        if kind_not is not None:
            conditions.append("kind != ?")
            values.append(kind_not)
        query = _one_param(params, "q", "") or ""
        if query:
            conditions.append("text LIKE ? ESCAPE '\\'")
            values.append(_contains_pattern(query))
        if timestamp_gte is not None:
            conditions.append("timestamp >= ?")
            values.append(timestamp_gte)
        if timestamp_lte is not None:
            conditions.append("timestamp <= ?")
            values.append(timestamp_lte)
        connection = self._connect()
        try:
            if before_id is not None:
                anchor = connection.execute(
                    "SELECT id, " + sort_column + " FROM messages WHERE id = ?", (before_id,),
                ).fetchone()
                if anchor is None:
                    raise _ReaderAPIError("before_id 对应的消息不存在。")
                anchor_value = anchor[sort_column]
                operator = ">" if direction == "ASC" else "<"
                if anchor_value is None:
                    if direction == "ASC":
                        conditions.append(f"(({sort_column} IS NULL AND id > ?) OR {sort_column} IS NOT NULL)")
                    else:
                        conditions.append(f"({sort_column} IS NULL AND id < ?)")
                    values.append(before_id)
                else:
                    nulls = f" OR {sort_column} IS NULL" if direction == "DESC" else ""
                    conditions.append(
                        f"({sort_column} {operator} ? OR ({sort_column} = ? AND id {operator} ?){nulls})",
                    )
                    values.extend([anchor_value, anchor_value, before_id])
            where = " WHERE " + " AND ".join(conditions) if conditions else ""
            sql = (
                "SELECT id, timestamp, local_time, conversation_ref, conversation, conversation_kind, "
                "sender, direction, kind, text"
                + (", media_ref" if self._has_media_ref else ", NULL AS media_ref")
                + " FROM messages" + where
                + f" ORDER BY {sort_column} {direction}, id {direction} LIMIT ?"
            )
            values.append(limit + 1)
            rows = connection.execute(sql, values).fetchmany(limit + 1)
        finally:
            connection.close()
        has_more = len(rows) > limit
        messages = [dict(row) for row in rows[:limit]]
        references = [
            str(message.get("media_ref") or "") for message in messages
            if MEDIA_REFERENCE_RE.fullmatch(str(message.get("media_ref") or ""))
        ]
        available = self._media_availability(references)
        for message in messages:
            if message["kind"] != "text":
                message["presentation"] = _message_presentation(message["kind"], message["text"])
                media_ref = str(message.get("media_ref") or "")
                if media_ref in available and message["kind"] in _MEDIA_PREVIEW_KINDS:
                    message["presentation"]["media"] = {
                        "status": "available",
                        "kind": _MEDIA_PREVIEW_KINDS[message["kind"]],
                        "url": MEDIA_ROUTE_PREFIX + media_ref + "?key=" + quote(self.media_key),
                    }
        return {
            "messages": messages,
            "limit": limit,
            "has_more": has_more,
            "has_earlier": has_more,
            "next_before_id": messages[-1]["id"] if has_more and messages else None,
            "sort": sort,
            "direction": direction,
        }


class ReaderError(ValueError):
    """A user-readable archive or local reader error."""


def conversation_ref(conversation_id: str) -> str:
    """Return an opaque, stable reference suitable for report deep links."""
    return hashlib.sha256(str(conversation_id).encode("utf-8")).hexdigest()[:24]


def _timestamp(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return None


_ARCHIVE_COMMIT_THREAD_LOCK = threading.Lock()


@contextmanager
def _archive_commit_lock(destination: Path):
    """Serialize sidecar publication and main replacement for one archive."""
    lock_path = destination.with_name(f".{destination.name}.write.lock")
    with _ARCHIVE_COMMIT_THREAD_LOCK, lock_path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            def lock():
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

            def unlock():
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def lock():
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def unlock():
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        deadline = time.monotonic() + 30
        while True:
            try:
                lock()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("等待报告归档写入锁超时。") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            unlock()


def write_archive(dataset: Dataset, path: str | Path, *, timezone: str = "Asia/Shanghai") -> dict[str, Any]:
    """Atomically write *dataset* to a Datasette-compatible SQLite archive."""
    tz = get_zoneinfo(timezone)
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(6)}.tmp")
    archive_id = secrets.token_hex(16)
    media_sidecar = _media_sidecar_path(destination, archive_id)
    media_temporary = destination.with_name(f".{destination.name}.{archive_id}.media-tmp")
    count = 0
    media_count = 0
    connection: sqlite3.Connection | None = None
    private: sqlite3.Connection | None = None
    sidecar_committed = False
    main_committed = False
    try:
        connection = sqlite3.connect(temporary)
        connection.executescript(
            """
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY,
                timestamp INTEGER,
                local_time TEXT NOT NULL,
                conversation_ref TEXT NOT NULL,
                conversation TEXT NOT NULL,
                conversation_kind TEXT NOT NULL,
                sender TEXT NOT NULL,
                direction TEXT NOT NULL,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                media_ref TEXT
            );
            """
        )
        private = sqlite3.connect(media_temporary)
        private.executescript(
            """
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE media (
                media_ref TEXT PRIMARY KEY,
                message_id INTEGER NOT NULL UNIQUE,
                provider TEXT NOT NULL,
                kind TEXT NOT NULL,
                locator_json TEXT NOT NULL
            );
            """
        )
        batch: list[tuple] = []
        media_batch: list[tuple] = []

        def flush() -> None:
            nonlocal count, media_count
            if not batch:
                return
            connection.executemany(
                "INSERT INTO messages (id, timestamp, local_time, conversation_ref, conversation, "
                "conversation_kind, sender, direction, kind, text, media_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                batch,
            )
            if media_batch:
                private.executemany(
                    "INSERT INTO media (media_ref, message_id, provider, kind, locator_json) VALUES (?, ?, ?, ?, ?)",
                    media_batch,
                )
                media_count += len(media_batch)
                media_batch.clear()
            count += len(batch)
            batch.clear()

        for index, message in enumerate(dataset.messages, start=1):
            timestamp = _timestamp(message.timestamp)
            try:
                local_time = datetime.fromtimestamp(timestamp, tz).isoformat(timespec="seconds") if timestamp is not None else ""
            except (OverflowError, OSError, ValueError):
                local_time = ""
            direction = "sent" if message.is_self is True else ("received" if message.is_self is False else "unknown")
            kind = message.kind if message.kind in MESSAGE_KINDS else "other"
            conversation_kind = message.conversation_kind if message.conversation_kind in CONVERSATION_KINDS else "unknown"
            text = message.text if isinstance(message.text, str) else ("" if message.text is None else str(message.text))
            media_ref = ""
            media = getattr(message, "media", None)
            if isinstance(media, MediaRef):
                media_ref = secrets.token_hex(16)
                locator = dataclasses.asdict(media)
                media_batch.append((
                    media_ref, index, media.provider, kind,
                    json.dumps(locator, ensure_ascii=False, separators=(",", ":")),
                ))
            batch.append((
                index,
                timestamp,
                local_time,
                conversation_ref(message.conversation_id),
                message.conversation_name or "未命名会话",
                conversation_kind,
                message.sender or "未知",
                direction,
                kind,
                text,
                media_ref or None,
            ))
            if len(batch) >= 5000:
                flush()
        flush()
        connection.executescript(
            """
            CREATE INDEX idx_messages_conversation ON messages(conversation_ref, timestamp, id);
            CREATE INDEX idx_messages_sender ON messages(sender, timestamp, id);
            CREATE INDEX idx_messages_kind ON messages(kind, timestamp, id);
            CREATE INDEX idx_messages_timestamp ON messages(timestamp, id);
            """
        )
        metadata = {
            "schema_version": str(ARCHIVE_SCHEMA_VERSION),
            "timezone": str(timezone),
            "messages": str(count),
            "source_format": str(getattr(dataset.source, "format", "") or ""),
            "created_at": datetime.now(tz).isoformat(timespec="seconds"),
            "archive_id": archive_id,
            "media_catalog": archive_id,
            "search": "Use text__contains for substring search, including two-character Chinese terms.",
        }
        connection.executemany("INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items())
        connection.execute(f"PRAGMA user_version={ARCHIVE_SCHEMA_VERSION}")
        connection.commit()
        connection.execute("PRAGMA optimize")
        connection.close()
        connection = None
        private.executemany("INSERT INTO metadata(key, value) VALUES (?, ?)", (
            ("archive_id", archive_id), ("schema_version", str(MEDIA_INDEX_SCHEMA_VERSION)),
        ))
        private.execute(f"PRAGMA user_version={MEDIA_INDEX_SCHEMA_VERSION}")
        private.commit()
        private.close()
        private = None
        with _archive_commit_lock(destination):
            os.replace(media_temporary, media_sidecar)
            sidecar_committed = True
            os.replace(temporary, destination)
            main_committed = True
            try:
                prefix = f".{destination.name}."
                for child in destination.parent.iterdir():
                    if (
                        child != media_sidecar
                        and child.name.startswith(prefix)
                        and child.name.endswith(".private-media.sqlite3")
                    ):
                        try:
                            child.unlink()
                        except OSError:
                            pass
            except OSError:
                # The new pair is already committed.  Orphan cleanup must never
                # turn a successful archive into a main file without its index.
                pass
    except Exception:
        if connection is not None:
            connection.close()
        if private is not None:
            private.close()
        temporary.unlink(missing_ok=True)
        media_temporary.unlink(missing_ok=True)
        if sidecar_committed and not main_committed:
            media_sidecar.unlink(missing_ok=True)
        raise
    return {
        "path": str(destination),
        "messages": count,
        "bytes": destination.stat().st_size,
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "media": media_count,
        "media_index": str(media_sidecar),
    }


def _free_port(host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


class ReaderManager:
    """Own one loopback Datasette/Uvicorn instance and its mounted archive."""

    def __init__(self, *, host: str = "127.0.0.1", port: int = 0, startup_timeout: float = 60) -> None:
        if host not in {"127.0.0.1", "localhost"}:
            raise ValueError("消息阅读器只允许绑定回环地址。")
        self.host = host
        self.requested_port = port
        self.startup_timeout = max(1.0, float(startup_timeout))
        self._lock = threading.Lock()
        self._server = None
        self._app: _ReaderASGIApp | None = None
        self._datasette = None
        self._thread: threading.Thread | None = None
        self._archive: Path | None = None
        self._port: int | None = None

    @property
    def archive(self) -> Path | None:
        return self._archive

    def open_archive(self, path: str | Path) -> str:
        """Mount *path* and return the table URL, restarting only on changes."""
        archive = Path(path).expanduser().resolve()
        if not archive.is_file():
            raise ReaderError(f"消息数据库不存在：{archive}")
        with self._lock:
            if self._archive == archive and self._thread and self._thread.is_alive() and self._port:
                return self._url()
            self._close_locked()
            try:
                import uvicorn
                from datasette.app import Datasette
                from datasette.database import Database
            except ImportError as exc:
                raise ReaderError('消息阅读器依赖未安装，请运行 pip install -e ".[reader]" 后重试。') from exc

            settings = {
                "default_allow_sql": False,
                "allow_download": False,
                "allow_csv_stream": False,
                "default_cache_ttl": 0,
                "default_page_size": 50,
                "max_returned_rows": 200,
                "sql_time_limit_ms": 10000,
                "truncate_cells_html": 0,
            }
            try:
                datasette = Datasette(files=[], settings=settings, secret=secrets.token_hex(32))
                datasette.remove_database("_memory")
                datasette.add_database(
                    Database(datasette, str(archive), is_mutable=False), name="messages", route="messages"
                )
                port = self.requested_port or _free_port(self.host)
                app = _ReaderASGIApp(
                    datasette.app(), archive,
                    {f"127.0.0.1:{port}", f"localhost:{port}"},
                )
                self._app = app
                config = uvicorn.Config(
                    app, host=self.host, port=port, log_level="warning", access_log=False,
                    timeout_graceful_shutdown=2,
                )
                server = uvicorn.Server(config)
                # Uvicorn otherwise installs process signal handlers, which only
                # works on the main thread.  Lifecycle is owned by this manager.
                server.install_signal_handlers = lambda: None
                thread = threading.Thread(target=server.run, name="weanalyse-reader", daemon=True)
                self._server, self._datasette, self._thread, self._archive, self._port = server, datasette, thread, archive, port
                thread.start()
                self._wait_until_ready()
                return self._url()
            except Exception as exc:
                self._close_locked()
                if isinstance(exc, ReaderError):
                    raise
                raise ReaderError(f"消息阅读器启动失败（{type(exc).__name__}: {exc}）。") from exc

    def _wait_until_ready(self) -> None:
        assert self._port is not None
        deadline = time.monotonic() + self.startup_timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            if self._thread and not self._thread.is_alive():
                raise ReaderError("消息阅读器进程在启动阶段退出，请检查依赖与端口。")
            try:
                connection = http.client.HTTPConnection(self.host, self._port, timeout=0.5)
                connection.request("GET", "/-/versions.json")
                response = connection.getresponse()
                response.read(4096)
                connection.close()
                if response.status == 200:
                    return
                last_error = ReaderError(f"HTTP {response.status}")
            except (OSError, http.client.HTTPException) as exc:
                last_error = exc
            time.sleep(0.05)
        raise ReaderError(f"消息阅读器在 {self.startup_timeout:g} 秒内未就绪：{last_error or '未知原因'}")

    def _url(self) -> str:
        if not self._port:
            raise ReaderError("消息阅读器尚未启动。")
        return f"http://{self.host}:{self._port}/messages/messages"

    def release(self, path: str | Path) -> None:
        """Stop the server if it currently holds *path* (before replacing it)."""
        archive = Path(path).expanduser().resolve()
        with self._lock:
            if self._archive == archive:
                self._close_locked()

    def _close_locked(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=10)
        if self._app is not None:
            self._app.close()
        self._app = None
        if self._datasette is not None:
            for database in self._datasette.databases.values():
                try:
                    database.close()
                except Exception:  # noqa: BLE001 - continue closing the other files
                    pass
        self._server = None
        self._datasette = None
        self._thread = None
        self._archive = None
        self._port = None

    def close(self) -> None:
        with self._lock:
            self._close_locked()
