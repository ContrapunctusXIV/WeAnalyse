"""Tests for the local SQLite/Datasette message reader."""
from __future__ import annotations

import http.client
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import pytest

from weanalyse.models import Dataset, Message, SourceInfo
from weanalyse.reader import ReaderManager, conversation_ref, write_archive

TZ = ZoneInfo("Asia/Shanghai")


def _ts(value: str) -> int:
    return int(datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp())


def _dataset() -> Dataset:
    messages = [
        Message(_ts("2025-01-01 10:00:00"), "wxid_friend", "林夏", "friend", True, "我", "text", "我们今天一起吃饭"),
        Message(_ts("2025-01-02 11:00:00"), "wxid_friend", "林夏", "friend", False, "林夏", "text", "今天天气很好"),
        Message(_ts("2025-01-03 12:00:00"), "room@chatroom", "测试群", "group", False, "群友", "text", "你好世界"),
        Message("bad", "room@chatroom", "测试群", "group", None, "未知", "other", "元宝 <script>"),
    ]
    return Dataset(messages, SourceInfo("wda-json", "inline", "测试"), [])


def test_archive_schema_chinese_contains_and_atomic_rewrite(tmp_path: Path):
    path = tmp_path / "messages.sqlite"
    result = write_archive(_dataset(), path)
    assert result["messages"] == 4 and result["bytes"] > 0
    assert conversation_ref("wxid_friend") == conversation_ref("wxid_friend")
    assert conversation_ref("wxid_friend") != conversation_ref("room@chatroom")
    connection = sqlite3.connect(path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(messages)")}
        assert "conversation_id" not in columns
        assert connection.execute("SELECT count(*) FROM messages WHERE text LIKE '%今天%'").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM messages WHERE text LIKE '%元宝%'").fetchone()[0] == 1
        assert connection.execute("SELECT local_time FROM messages WHERE id=1").fetchone()[0].startswith("2025-01-01T10:00:00")
        assert connection.execute("SELECT timestamp, local_time FROM messages WHERE id=4").fetchone() == (None, "")
        assert connection.execute("SELECT value FROM metadata WHERE key='messages'").fetchone()[0] == "4"
    finally:
        connection.close()
    result2 = write_archive(_dataset(), path)
    assert result2["messages"] == 4


def _get(url: str) -> tuple[int, str]:
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    connection.request("GET", parts.path + ("?" + parts.query if parts.query else ""))
    response = connection.getresponse()
    body = response.read().decode("utf-8")
    status = response.status
    connection.close()
    return status, body


def test_datasette_table_search_row_and_shutdown(tmp_path: Path):
    pytest.importorskip("datasette")
    archive = write_archive(_dataset(), tmp_path / "messages.sqlite")
    manager = ReaderManager()
    try:
        base = manager.open_archive(archive["path"])
        query = urlencode({"text__contains": "今天", "_sort_desc": "timestamp"})
        status, body = _get(base + ".json?" + query)
        assert status == 200
        payload = json.loads(body)
        rows = payload if isinstance(payload, list) else payload.get("rows", [])
        if isinstance(payload, dict) and rows and isinstance(rows[0], list):
            rows = [dict(zip(payload["columns"], row)) for row in rows]
        assert len(rows) == 2
        assert all("今天" in row["text"] for row in rows)
        assert "你好世界" not in body
        status, row_html = _get(base + "/1")
        assert status == 200 and "我们今天一起吃饭" in row_html
        assert manager.open_archive(archive["path"]) == base
        status, _ = _get(base + ".json?" + urlencode({"text__contains": "元宝"}))
        assert status == 200
    finally:
        manager.close()
    with pytest.raises(OSError):
        _get(base)
