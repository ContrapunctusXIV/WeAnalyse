"""Private, local-only persistence for a WeAnalyse workspace.

The message body lives in a uniquely named, versioned SQLite snapshot.  A
small JSON state file is committed last with an atomic replace, so a failed
save cannot damage the previously committed workspace.
"""
from __future__ import annotations

import json
import os
import platform
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .models import Dataset, MediaRef, Message, SourceInfo

__all__ = ["WorkspaceStore", "default_workspace_dir"]

_SCHEMA_VERSION = 2
_READABLE_SCHEMA_VERSIONS = frozenset({1, 2})
_STATE_FILENAME = "state.json"
_SNAPSHOT_PATTERN = re.compile(r"snapshot-[0-9a-f]{32}\.sqlite3")
_STATE_TEMP_PATTERN = re.compile(r"\.state-[0-9a-f]{32}\.tmp")


def default_workspace_dir() -> Path:
    """Return the per-user workspace directory without creating it."""
    override = os.environ.get("WEANALYSE_WORKSPACE_DIR")
    if override:
        return Path(override).expanduser()

    if platform.system() == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data).expanduser() if local_app_data else Path.home() / "AppData" / "Local"
        return base / "WeAnalyse" / "workspace"

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data_home).expanduser() if xdg_data_home else Path.home() / ".local" / "share"
    return base / "weanalyse" / "workspace"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json_copy(state: dict[str, Any]) -> dict[str, Any]:
    """Validate and detach caller-owned JSON metadata."""
    try:
        copied = json.loads(json.dumps(state, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError("Workspace state must contain only JSON-compatible values.") from exc
    if not isinstance(copied, dict):
        raise TypeError("Workspace state must be a dictionary.")
    return copied


def _encode_state(state: dict[str, Any]) -> str:
    try:
        return json.dumps(state, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    except (TypeError, ValueError) as exc:
        raise ValueError("Workspace state must contain only JSON-compatible values.") from exc


def _encode_media(media: MediaRef | None) -> str | None:
    if media is None:
        return None
    return json.dumps(
        {
            "provider": media.provider,
            "source_root": media.source_root,
            "account": media.account,
            "conversation_id": media.conversation_id,
            "local_id": media.local_id,
            "local_type": media.local_type,
            "shard": media.shard,
            "server_id": media.server_id,
        },
        ensure_ascii=False,
        allow_nan=False,
    )


def _decode_media(encoded: object) -> MediaRef | None:
    """Discard only a damaged media reference, never its containing message."""
    if encoded is None:
        return None
    try:
        payload = json.loads(encoded)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    string_fields = ("provider", "source_root", "account", "conversation_id", "shard")
    integer_fields = ("local_id", "local_type", "server_id")
    if any(not isinstance(payload.get(field), str) for field in string_fields):
        return None
    payload["server_id"] = payload.get("server_id", 0)
    if any(type(payload.get(field)) is not int for field in integer_fields):
        return None
    return MediaRef(**{field: payload[field] for field in (*string_fields, *integer_fields)})


def _message_rows(dataset: Dataset) -> Iterator[tuple[object, ...]]:
    """Stream rows into sqlite3 without building a second row collection."""
    for position, message in enumerate(dataset.messages):
        yield (
            position,
            message.timestamp,
            message.conversation_id,
            message.conversation_name,
            message.conversation_kind,
            None if message.is_self is None else int(message.is_self),
            message.sender,
            message.kind,
            message.text,
            _encode_media(message.media),
        )


class WorkspaceStore:
    """Thread-safe persistence rooted in one caller-selected local directory."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)
        self._root = self.root.resolve()
        self._state_path = self.root / _STATE_FILENAME
        self._lock_path = self.root / ".workspace.lock"
        self._lock = threading.RLock()
        self.last_error = ""

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        """Serialize state/snapshot transactions across threads and UI processes."""
        with self._lock_path.open("a+b") as handle:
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
                        raise TimeoutError("Timed out waiting for the workspace cache lock.")
                    time.sleep(0.05)
            try:
                yield
            finally:
                handle.seek(0)
                unlock()

    def save(self, dataset: Dataset, state: dict) -> dict:
        """Commit a new SQLite snapshot and return its committed JSON state."""
        with self._lock, self._process_lock():
            snapshot_name = f"snapshot-{uuid.uuid4().hex}.sqlite3"
            snapshot_path = self.root / snapshot_name
            metadata = _json_copy(state)
            timezone_name = metadata.get("timezone") or "Asia/Shanghai"
            session_id = metadata.get("session_id") or uuid.uuid4().hex
            if not isinstance(timezone_name, str) or not isinstance(session_id, str):
                raise ValueError("Workspace timezone and session_id must be strings.")

            source = dataset.source
            committed = {
                **metadata,
                "schema_version": _SCHEMA_VERSION,
                "saved_at": _now_iso(),
                "snapshot": snapshot_name,
                "dataset_source": {
                    "format": source.format,
                    "path": source.path,
                    "label": source.label,
                    "note": source.note,
                },
                "warnings": list(dataset.warnings),
                "timezone": timezone_name,
                "session_id": session_id,
                "messages": len(dataset.messages),
            }
            encoded = _encode_state(committed)
            try:
                self._write_snapshot(snapshot_path, dataset)
                self._commit_state(encoded)
            except Exception:
                self._remove_snapshot_family(snapshot_name)
                raise

            # The new state is durable and visible before any old data is removed.
            for cleanup in (
                lambda: self._cleanup_snapshots(keep=snapshot_name), self._cleanup_state_temps,
            ):
                try:
                    cleanup()
                except OSError:
                    # The committed state is already valid; orphan cleanup can be
                    # retried later and must not be reported as a failed save.
                    pass
            self.last_error = ""
            return committed

    def load(self) -> tuple[dict, Dataset] | None:
        """Restore the current workspace, returning None for absent/bad state."""
        with self._lock, self._process_lock():
            self.last_error = ""
            state = self._read_state()
            if state is None:
                if self._state_path.exists():
                    self.last_error = "工作区缓存状态文件损坏或版本不兼容。"
                return None
            snapshot_path = self._safe_snapshot_path(state["snapshot"])
            if snapshot_path is None:
                self.last_error = "工作区缓存快照缺失或路径无效。"
                return None
            try:
                messages = self._read_messages(snapshot_path, state["messages"], state["schema_version"])
            except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
                self.last_error = f"工作区缓存快照无法读取：{exc}"
                return None

            source = state["dataset_source"]
            dataset = Dataset(
                messages=messages,
                source=SourceInfo(
                    format=source["format"],
                    path=source["path"],
                    label=source["label"],
                    note=source["note"],
                ),
                warnings=list(state["warnings"]),
            )
            return state, dataset

    def update_state(self, state: dict) -> dict:
        """Merge JSON metadata atomically without rewriting the SQLite data."""
        with self._lock, self._process_lock():
            current = self._read_state()
            if current is None:
                if not self._state_path.exists():
                    raise FileNotFoundError("There is no saved workspace state to update.")
                raise ValueError("The saved workspace state is missing or invalid.")

            incoming = _json_copy(state)
            if "session_id" in incoming and incoming["session_id"] != current["session_id"]:
                raise ValueError("另一个工作台已经切换了活动会话，本次旧状态未写入。")
            incoming_snapshot = incoming.get("snapshot")
            if (
                isinstance(incoming_snapshot, str)
                and _SNAPSHOT_PATTERN.fullmatch(incoming_snapshot)
                and incoming_snapshot != current["snapshot"]
            ):
                raise ValueError("工作区快照已经更新，本次旧状态未写入。")
            updated = {**current, **incoming}
            # Dataset-owned fields can only be changed by saving a new snapshot.
            for key in ("schema_version", "snapshot", "dataset_source", "warnings", "messages"):
                updated[key] = current[key]
            updated["saved_at"] = _now_iso()
            self._commit_state(_encode_state(updated))
            return updated

    def clear(self) -> None:
        """Remove only this store's state, snapshots and abandoned temp files."""
        with self._lock, self._process_lock():
            self._unlink(self._state_path)
            self._cleanup_snapshots(keep=None)
            self._cleanup_state_temps()
            self.last_error = ""

    def _write_snapshot(self, path: Path, dataset: Dataset) -> None:
        connection = sqlite3.connect(path)
        try:
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.execute("PRAGMA synchronous = FULL")
            with connection:
                connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
                connection.execute(
                    """
                    CREATE TABLE messages (
                        position INTEGER PRIMARY KEY,
                        timestamp INTEGER NOT NULL,
                        conversation_id TEXT NOT NULL,
                        conversation_name TEXT NOT NULL,
                        conversation_kind TEXT NOT NULL,
                        is_self INTEGER,
                        sender TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        text TEXT NOT NULL,
                        media_json TEXT
                    )
                    """
                )
                connection.executemany(
                    """
                    INSERT INTO messages (
                        position, timestamp, conversation_id, conversation_name,
                        conversation_kind, is_self, sender, kind, text, media_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    _message_rows(dataset),
                )
        finally:
            connection.close()

    @staticmethod
    def _read_messages(path: Path, expected_count: int, expected_version: int) -> list[Message]:
        # Read-only mode ensures recovery never creates or modifies a database.
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA query_only = ON")
            version = connection.execute("PRAGMA user_version").fetchone()
            if expected_version not in _READABLE_SCHEMA_VERSIONS or version != (expected_version,):
                raise ValueError("Unsupported workspace snapshot version.")
            media_column = ", media_json" if expected_version == 2 else ", NULL"
            cursor = connection.execute(
                f"""
                SELECT timestamp, conversation_id, conversation_name,
                       conversation_kind, is_self, sender, kind, text{media_column}
                FROM messages ORDER BY position
                """
            )
            messages: list[Message] = []
            for row in cursor:
                messages.append(
                    Message(
                        timestamp=row[0],
                        conversation_id=row[1],
                        conversation_name=row[2],
                        conversation_kind=row[3],
                        is_self=None if row[4] is None else bool(row[4]),
                        sender=row[5],
                        kind=row[6],
                        text=row[7],
                        media=_decode_media(row[8]),
                    )
                )
                if len(messages) > expected_count:
                    raise ValueError("Snapshot message count exceeds its state metadata.")
            if len(messages) != expected_count:
                raise ValueError("Snapshot message count does not match its state metadata.")
            return messages
        finally:
            connection.close()

    def _read_state(self) -> dict[str, Any] | None:
        try:
            state = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not self._valid_state(state):
            return None
        if self._safe_snapshot_path(state["snapshot"]) is None:
            return None
        return state

    @staticmethod
    def _valid_state(state: object) -> bool:
        if not isinstance(state, dict) or type(state.get("schema_version")) is not int:
            return False
        if state["schema_version"] not in _READABLE_SCHEMA_VERSIONS:
            return False
        if type(state.get("messages")) is not int or state["messages"] < 0:
            return False
        if any(not isinstance(state.get(key), str) or not state[key] for key in ("saved_at", "snapshot", "timezone", "session_id")):
            return False
        source = state.get("dataset_source")
        if not isinstance(source, dict) or any(not isinstance(source.get(key), str) for key in ("format", "path", "label", "note")):
            return False
        warnings = state.get("warnings")
        return isinstance(warnings, list) and all(isinstance(warning, str) for warning in warnings)

    def _safe_snapshot_path(self, name: object) -> Path | None:
        if not isinstance(name, str) or not name or name in {".", ".."} or "\x00" in name:
            return None
        if "/" in name or "\\" in name:
            return None
        candidate_name = Path(name)
        if candidate_name.is_absolute() or candidate_name.drive or candidate_name.name != name:
            return None
        candidate = self.root / name
        try:
            if candidate.is_symlink() or candidate.parent.resolve() != self._root:
                return None
            resolved = candidate.resolve(strict=True)
            if resolved.parent != self._root or not resolved.is_file():
                return None
        except OSError:
            return None
        return resolved

    def _commit_state(self, encoded: str) -> None:
        temporary = self.root / f".state-{uuid.uuid4().hex}.tmp"
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._state_path)
        finally:
            self._unlink(temporary)

    @staticmethod
    def _unlink(path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def _remove_snapshot_family(self, snapshot_name: str) -> None:
        base = self.root / snapshot_name
        self._unlink(base)
        for suffix in ("-journal", "-wal", "-shm"):
            self._unlink(self.root / (base.name + suffix))

    def _cleanup_snapshots(self, *, keep: str | None) -> None:
        try:
            children = list(self.root.iterdir())
        except FileNotFoundError:
            return
        for child in children:
            if child.name == keep:
                continue
            base_name = child.name.split("-journal", 1)[0].split("-wal", 1)[0].split("-shm", 1)[0]
            if _SNAPSHOT_PATTERN.fullmatch(base_name) and (child.is_file() or child.is_symlink()):
                self._unlink(child)

    def _cleanup_state_temps(self) -> None:
        try:
            children = list(self.root.iterdir())
        except FileNotFoundError:
            return
        for child in children:
            if _STATE_TEMP_PATTERN.fullmatch(child.name) and (child.is_file() or child.is_symlink()):
                self._unlink(child)
