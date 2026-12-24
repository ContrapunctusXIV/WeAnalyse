"""Local message archive, lightweight chat UI and Datasette integration.

The archive is deliberately separate from the offline report: raw message text
never needs to be embedded in an HTML payload. A small ASGI wrapper supplies
the chat UI and read-only JSON endpoints; Datasette still supplies table JSON,
filtering and row views.
"""
from __future__ import annotations

import asyncio
import hashlib
import http.client
import json
import os
import secrets
import socket
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from .models import CONVERSATION_KINDS, MESSAGE_KINDS, Dataset, get_zoneinfo

__all__ = ["conversation_ref", "write_archive", "ReaderError", "ReaderManager"]

ARCHIVE_SCHEMA_VERSION = 1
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


class _ReaderASGIApp:
    """Intercept only chat UI routes and delegate everything else to Datasette."""

    def __init__(self, datasette_app: Any, archive: Path, allowed_hosts: set[str]) -> None:
        self.datasette_app = datasette_app
        self.archive = archive
        self.allowed_hosts = allowed_hosts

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
        custom = path == READER_PAGE_PATH or path in READER_ASSETS or path in {
            "/reader-api/conversations", "/reader-api/messages",
        }
        if scope.get("type") != "http" or not custom:
            await self.datasette_app(scope, receive, send)
            return
        method = str(scope.get("method", "GET")).upper()
        if method not in {"GET", "HEAD"}:
            status, content_type, body = self._json(
                {"error": "消息阅读器接口只支持 GET。"}, status=405,
            )
        else:
            try:
                status, content_type, body = await asyncio.to_thread(self._dispatch, path, scope)
            except _ReaderAPIError as exc:
                status, content_type, body = self._json({"error": str(exc)}, status=exc.status)
            except (OSError, sqlite3.Error, UnicodeError, ValueError):
                status, content_type, body = self._json(
                    {"error": "读取消息数据库失败，请重新打开归档后重试。"}, status=500,
                )
        headers = [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"no-referrer"),
            (
                b"content-security-policy",
                b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                b"connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                b"form-action 'none'",
            ),
        ]
        if method not in {"GET", "HEAD"}:
            headers.append((b"allow", b"GET, HEAD"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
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
                "sender, direction, kind, text FROM messages" + where
                + f" ORDER BY {sort_column} {direction}, id {direction} LIMIT ?"
            )
            values.append(limit + 1)
            rows = connection.execute(sql, values).fetchmany(limit + 1)
        finally:
            connection.close()
        has_more = len(rows) > limit
        messages = [dict(row) for row in rows[:limit]]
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


def write_archive(dataset: Dataset, path: str | Path, *, timezone: str = "Asia/Shanghai") -> dict[str, Any]:
    """Atomically write *dataset* to a Datasette-compatible SQLite archive."""
    tz = get_zoneinfo(timezone)
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(6)}.tmp")
    count = 0
    connection: sqlite3.Connection | None = None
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
                text TEXT NOT NULL
            );
            """
        )
        batch: list[tuple] = []

        def flush() -> None:
            nonlocal count
            if not batch:
                return
            connection.executemany(
                "INSERT INTO messages (id, timestamp, local_time, conversation_ref, conversation, "
                "conversation_kind, sender, direction, kind, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                batch,
            )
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
            "search": "Use text__contains for substring search, including two-character Chinese terms.",
        }
        connection.executemany("INSERT INTO metadata(key, value) VALUES (?, ?)", metadata.items())
        connection.execute(f"PRAGMA user_version={ARCHIVE_SCHEMA_VERSION}")
        connection.commit()
        connection.execute("PRAGMA optimize")
        connection.close()
        connection = None
        os.replace(temporary, destination)
    except Exception:
        if connection is not None:
            connection.close()
        temporary.unlink(missing_ok=True)
        raise
    return {
        "path": str(destination),
        "messages": count,
        "bytes": destination.stat().st_size,
        "schema_version": ARCHIVE_SCHEMA_VERSION,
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
