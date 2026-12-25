"""Tests for private, versioned workspace snapshots."""
from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import weanalyse.workspace_store as workspace_store
from weanalyse.models import Dataset, MediaRef, Message, SourceInfo
from weanalyse.workspace_store import WorkspaceStore, default_workspace_dir


def _message(
    timestamp: int,
    text: str,
    *,
    conversation_id: str = "wxid_chat",
    is_self: bool | None = False,
    kind: str = "text",
    media: MediaRef | None = None,
) -> Message:
    return Message(
        timestamp=timestamp,
        conversation_id=conversation_id,
        conversation_name="会话 <b>&\n名称",
        conversation_kind="friend",
        is_self=is_self,
        sender="发送者 <script>alert('name')</script>",
        kind=kind,
        text=text,
        media=media,
    )


def _media() -> MediaRef:
    return MediaRef(
        provider="wechat4",
        source_root="D:/xwechat_files",
        account="wxid_private",
        conversation_id="wxid_chat",
        local_id=42,
        local_type=3,
        shard="message/message_7.db",
        server_id=9001,
    )


def _dataset(path: Path, messages: list[Message] | None = None) -> Dataset:
    return Dataset(
        messages=messages or [_message(1_700_000_000, "hello")],
        source=SourceInfo(
            format="wechatmsg-csv",
            path=str(path),
            label="原始导出",
            note="源文件注释\n保留原样",
        ),
        warnings=["第一条警告", "<script>alert('warning')</script>"],
    )


def test_default_workspace_dir_honours_platform_conventions(tmp_path, monkeypatch):
    override = tmp_path / "override"
    monkeypatch.setenv("WEANALYSE_WORKSPACE_DIR", str(override))
    assert default_workspace_dir() == override

    monkeypatch.delenv("WEANALYSE_WORKSPACE_DIR")
    monkeypatch.setattr(workspace_store.platform, "system", lambda: "Windows")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-app-data"))
    assert default_workspace_dir() == tmp_path / "local-app-data" / "WeAnalyse" / "workspace"

    monkeypatch.setattr(workspace_store.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert default_workspace_dir() == tmp_path / "xdg" / "weanalyse" / "workspace"

    home = tmp_path / "home"
    monkeypatch.delenv("XDG_DATA_HOME")
    monkeypatch.setattr(workspace_store.Path, "home", classmethod(lambda cls: home))
    assert default_workspace_dir() == home / ".local" / "share" / "weanalyse" / "workspace"


def test_round_trip_recovers_after_original_source_disappears(tmp_path):
    original_path = tmp_path / "exports" / "chat.csv"
    original_path.parent.mkdir()
    original_path.write_text("sensitive source", encoding="utf-8")
    large_text = "第一行\n第二行\r\n" * 20_000
    xss_text = "<script>alert('xss')</script><img src=x onerror=alert(1)>&\"'\nend"
    original = _dataset(
        original_path,
        [
            _message(1_700_000_000, large_text, is_self=None, kind="system"),
            _message(1_700_000_000, xss_text, conversation_id="wxid_other", is_self=True),
            _message(1_700_000_001, "最后一条", is_self=False, kind="image", media=_media()),
        ],
    )
    store = WorkspaceStore(tmp_path / "workspace")
    caller_state = {
        "timezone": "UTC",
        "session_id": "session-123",
        "schema_version": 999,
        "messages": -1,
        "saved_at": "caller-cannot-forge-this",
        "ui": {"selected": [1, True, None], "html": xss_text},
    }

    saved = store.save(original, caller_state)
    original_path.unlink()

    assert saved["schema_version"] == 2
    assert saved["messages"] == 3
    assert saved["saved_at"].endswith("Z")
    assert saved["saved_at"] != caller_state["saved_at"]
    assert Path(saved["snapshot"]).name == saved["snapshot"]
    assert saved["dataset_source"] == {
        "format": original.source.format,
        "path": str(original_path),
        "label": original.source.label,
        "note": original.source.note,
    }
    assert saved["warnings"] == original.warnings

    snapshot_path = store.root / saved["snapshot"]
    assert snapshot_path.read_bytes().startswith(b"SQLite format 3\x00")
    with sqlite3.connect(snapshot_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
        stored_media = connection.execute("SELECT media_json FROM messages WHERE position = 2").fetchone()
        assert json.loads(stored_media[0])["shard"] == "message/message_7.db"

    loaded = store.load()
    assert loaded is not None
    state, restored = loaded
    assert state == saved
    assert restored == original
    assert restored.messages[0].is_self is None
    assert restored.messages[1].text == xss_text
    assert restored.messages[2].media == _media()
    assert [message.timestamp for message in restored.messages] == [
        1_700_000_000,
        1_700_000_000,
        1_700_000_001,
    ]
    assert not original_path.exists()


def test_load_v1_snapshot_remains_compatible(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    saved = store.save(
        _dataset(tmp_path / "source.csv", [_message(123, "v1 正文", kind="image", media=_media())]),
        {"session_id": "v1-session"},
    )
    snapshot_path = store.root / saved["snapshot"]
    with sqlite3.connect(snapshot_path) as connection:
        connection.execute("ALTER TABLE messages DROP COLUMN media_json")
        connection.execute("PRAGMA user_version = 1")
    state = dict(saved, schema_version=1)
    (store.root / "state.json").write_text(json.dumps(state), encoding="utf-8")

    loaded = store.load()

    assert loaded is not None
    state, restored = loaded
    assert state["schema_version"] == 1
    assert restored.messages[0].text == "v1 正文"
    assert restored.messages[0].kind == "image"
    assert restored.messages[0].media is None


def test_corrupt_media_json_only_drops_reference(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    saved = store.save(
        _dataset(tmp_path / "source.csv", [_message(123, "正文仍然可读", kind="image", media=_media())]),
        {},
    )
    with sqlite3.connect(store.root / saved["snapshot"]) as connection:
        connection.execute("UPDATE messages SET media_json = ?", ("{not-json",))

    loaded = store.load()

    assert loaded is not None
    restored = loaded[1]
    assert restored.messages[0].text == "正文仍然可读"
    assert restored.messages[0].kind == "image"
    assert restored.messages[0].media is None


def test_atomic_state_failure_preserves_previous_snapshot(tmp_path, monkeypatch):
    store = WorkspaceStore(tmp_path / "workspace")
    original = _dataset(tmp_path / "old.csv", [_message(1, "old secret")])
    old_state = store.save(original, {"session_id": "old-session"})
    state_bytes = (store.root / "state.json").read_bytes()

    def fail_replace(source, destination):
        raise OSError("injected atomic replace failure")

    with monkeypatch.context() as patcher:
        patcher.setattr(workspace_store.os, "replace", fail_replace)
        with pytest.raises(OSError, match="injected atomic replace failure"):
            store.save(
                _dataset(tmp_path / "new.csv", [_message(2, "new secret")]),
                {"session_id": "new-session"},
            )

    assert (store.root / "state.json").read_bytes() == state_bytes
    assert [path.name for path in store.root.glob("snapshot-*.sqlite3")] == [old_state["snapshot"]]
    assert not list(store.root.glob(".state-*.tmp"))
    loaded = store.load()
    assert loaded is not None
    state, restored = loaded
    assert state == old_state
    assert restored.messages[0].text == "old secret"


def test_update_state_does_not_rewrite_snapshot(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    saved = store.save(
        _dataset(tmp_path / "source.csv"),
        {"session_id": "stable-session", "timezone": "Asia/Shanghai"},
    )
    snapshot_path = store.root / saved["snapshot"]
    snapshot_bytes = snapshot_path.read_bytes()
    snapshot_mtime = snapshot_path.stat().st_mtime_ns

    updated = store.update_state(
        {
            "timezone": "UTC",
            "selection": {"start": "2025-01-01", "nested": [1, False, None]},
            "snapshot": "../attacker.sqlite3",
            "dataset_source": {"path": "attacker"},
            "warnings": [],
            "messages": 999,
            "schema_version": 999,
            "saved_at": "forged",
        }
    )

    assert snapshot_path.read_bytes() == snapshot_bytes
    assert snapshot_path.stat().st_mtime_ns == snapshot_mtime
    assert updated["snapshot"] == saved["snapshot"]
    assert updated["dataset_source"] == saved["dataset_source"]
    assert updated["warnings"] == saved["warnings"]
    assert updated["messages"] == 1
    assert updated["schema_version"] == 2
    assert updated["saved_at"] != "forged"
    assert updated["timezone"] == "UTC"
    loaded = store.load()
    assert loaded is not None
    assert loaded[0]["selection"] == {"start": "2025-01-01", "nested": [1, False, None]}


def test_clear_removes_only_owned_state_and_snapshots(tmp_path):
    original_path = tmp_path / "original.csv"
    original_path.write_text("do not delete", encoding="utf-8")
    root = tmp_path / "workspace"
    store = WorkspaceStore(root)
    store.save(_dataset(original_path), {})
    unrelated = root / "notes.txt"
    unrelated.write_text("keep me", encoding="utf-8")
    unrelated_snapshot = root / "snapshot-not-owned.sqlite3"
    unrelated_snapshot.write_text("keep this too", encoding="utf-8")
    nested = root / "nested"
    nested.mkdir()
    (nested / "data.json").write_text("{}", encoding="utf-8")

    store.clear()

    assert root.is_dir()
    assert not (root / "state.json").exists()
    assert not list(root.glob("snapshot-[0-9a-f]*.sqlite3"))
    assert unrelated.read_text(encoding="utf-8") == "keep me"
    assert unrelated_snapshot.read_text(encoding="utf-8") == "keep this too"
    assert (nested / "data.json").is_file()
    assert original_path.read_text(encoding="utf-8") == "do not delete"
    assert store.load() is None
    store.clear()  # Idempotent when state is already absent.


def test_load_rejects_snapshot_path_traversal(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    saved = store.save(_dataset(tmp_path / "source.csv"), {})
    state_path = store.root / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    unsafe_names = [
        "../outside.sqlite3",
        "..\\outside.sqlite3",
        "nested/snapshot.sqlite3",
        str(tmp_path / "outside.sqlite3"),
        "C:\\outside.sqlite3",
        ".",
        "..",
    ]

    for unsafe_name in unsafe_names:
        state["snapshot"] = unsafe_name
        state_path.write_text(json.dumps(state), encoding="utf-8")
        assert store.load() is None
    assert saved["snapshot"] != unsafe_names[-1]


def test_load_rejects_malformed_or_inconsistent_state(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    store.save(_dataset(tmp_path / "source.csv"), {})
    state_path = store.root / "state.json"

    state_path.write_text("{not json", encoding="utf-8")
    assert store.load() is None

    saved = store.save(_dataset(tmp_path / "source.csv"), {})
    state = dict(saved, schema_version=999)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    assert store.load() is None

    saved = store.save(_dataset(tmp_path / "source.csv"), {})
    state = dict(saved, messages=2)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    assert store.load() is None


def test_load_rejects_corrupt_sqlite_snapshot(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    saved = store.save(_dataset(tmp_path / "source.csv"), {})
    (store.root / saved["snapshot"]).write_bytes(b"not a SQLite database")
    assert store.load() is None


def test_concurrent_state_updates_are_serialized(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    saved = store.save(_dataset(tmp_path / "source.csv"), {})
    snapshot_path = store.root / saved["snapshot"]
    snapshot_bytes = snapshot_path.read_bytes()

    def update(index: int) -> None:
        store.update_state({f"key_{index}": {"index": index}})

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(update, range(12)))

    loaded = store.load()
    assert loaded is not None
    state, _ = loaded
    assert [state[f"key_{index}"]["index"] for index in range(12)] == list(range(12))
    assert snapshot_path.read_bytes() == snapshot_bytes


def test_independent_store_instances_cannot_delete_each_others_committed_snapshot(tmp_path):
    root = tmp_path / "workspace"
    stores = [WorkspaceStore(root), WorkspaceStore(root)]

    def save(index):
        return stores[index % 2].save(
            _dataset(tmp_path / f"source-{index}.csv", [_message(index + 1, f"message-{index}")]),
            {"session_id": f"session-{index}"},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(save, range(12)))

    loaded = stores[0].load()
    assert loaded is not None
    state, dataset = loaded
    assert (root / state["snapshot"]).is_file()
    assert len(list(root.glob("snapshot-*.sqlite3"))) == 1
    assert dataset.messages[0].text.startswith("message-")


def test_post_commit_cleanup_failure_does_not_report_save_failure(tmp_path, monkeypatch):
    store = WorkspaceStore(tmp_path / "workspace")
    store.save(_dataset(tmp_path / "old.csv", [_message(1, "old")]), {"session_id": "old"})
    monkeypatch.setattr(store, "_cleanup_snapshots", lambda **kwargs: (_ for _ in ()).throw(OSError("busy")))

    saved = store.save(_dataset(tmp_path / "new.csv", [_message(2, "new")]), {"session_id": "new"})

    assert saved["session_id"] == "new"
    loaded = store.load()
    assert loaded is not None and loaded[1].messages[0].text == "new"


def test_stale_process_cannot_update_a_newer_session_or_snapshot(tmp_path):
    root = tmp_path / "workspace"
    first = WorkspaceStore(root)
    second = WorkspaceStore(root)
    old_state = first.save(_dataset(tmp_path / "a.csv", [_message(1, "A")]), {"session_id": "A"})
    new_state = second.save(_dataset(tmp_path / "b.csv", [_message(2, "B")]), {"session_id": "B"})

    with pytest.raises(ValueError, match="活动会话"):
        first.update_state({**old_state, "selection": {"old": True}})
    with pytest.raises(ValueError, match="活动会话|快照"):
        second.update_state({**new_state, "session_id": "A", "snapshot": old_state["snapshot"]})

    loaded = second.load()
    assert loaded is not None
    assert loaded[0]["session_id"] == "B"
    assert loaded[1].messages[0].text == "B"


def test_non_json_metadata_fails_before_replacing_old_state(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace")
    saved = store.save(_dataset(tmp_path / "source.csv"), {})
    state_bytes = (store.root / "state.json").read_bytes()

    with pytest.raises(ValueError, match="JSON-compatible"):
        store.save(_dataset(tmp_path / "source.csv"), {"not_json": object()})

    assert (store.root / "state.json").read_bytes() == state_bytes
    assert store.load() is not None
    assert (store.root / saved["snapshot"]).is_file()
