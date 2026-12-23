"""Local message-archive and Datasette integration.

The archive is deliberately separate from the offline report: raw message text
never needs to be embedded in an HTML payload.  Datasette supplies the table,
filtering and row views; this module only writes a stable schema and manages a
loopback ASGI server.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import secrets
import socket
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import CONVERSATION_KINDS, MESSAGE_KINDS, Dataset, get_zoneinfo

__all__ = ["conversation_ref", "write_archive", "ReaderError", "ReaderManager"]

ARCHIVE_SCHEMA_VERSION = 1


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
                config = uvicorn.Config(
                    datasette.app(), host=self.host, port=port, log_level="warning", access_log=False,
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
