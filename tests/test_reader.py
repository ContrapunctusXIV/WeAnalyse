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
    status, body, _headers = _get_with_headers(url)
    return status, body


def _get_with_headers(url: str) -> tuple[int, str, dict[str, str]]:
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    connection.request("GET", parts.path + ("?" + parts.query if parts.query else ""))
    response = connection.getresponse()
    body = response.read().decode("utf-8")
    status = response.status
    headers = {key.lower(): value for key, value in response.getheaders()}
    connection.close()
    return status, body, headers


def _api(base: str, path: str, **params: object) -> str:
    parts = urlsplit(base)
    query = "?" + urlencode(params) if params else ""
    return f"{parts.scheme}://{parts.netloc}{path}{query}"


@pytest.fixture(scope="module")
def reader_url(tmp_path_factory: pytest.TempPathFactory):
    pytest.importorskip("datasette")
    archive_path = tmp_path_factory.mktemp("chat-reader") / "messages.sqlite"
    archive = write_archive(_dataset(), archive_path)
    manager = ReaderManager()
    try:
        yield manager.open_archive(archive["path"])
    finally:
        manager.close()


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


def test_chat_ui_static_assets_deep_links_and_xss_safety(reader_url: str):
    status, html, headers = _get_with_headers(reader_url + "?text__contains=%3Cscript%3Ealert(1)%3C/script%3E")
    assert status == 200
    assert headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert '<html lang="zh-CN">' in html
    assert 'id="conversation-search"' in html and 'id="message-search"' in html
    assert 'id="back-to-conversations"' in html and 'id="load-earlier"' in html
    assert '<script>alert(1)</script>' not in html
    assert '<input' in html and "发送" not in html

    origin = _api(reader_url, "")
    status, css, css_headers = _get_with_headers(origin + "/reader-static/reader.css")
    assert status == 200 and css_headers["content-type"].startswith("text/css")
    assert "prefers-reduced-motion" in css and "body.chat-open" in css
    status, javascript, js_headers = _get_with_headers(origin + "/reader-static/reader.js")
    assert status == 200 and js_headers["content-type"].startswith("text/javascript")
    assert "textContent" in javascript and "createTextNode" in javascript
    assert "innerHTML" not in javascript and "outerHTML" not in javascript
    assert "insertAdjacentHTML" not in javascript and "eval(" not in javascript
    for deep_link in (
        "conversation_ref__exact", "conversation__exact", "text__contains", "sender__exact",
        "kind__exact", "kind__not", "direction__exact", "timestamp__gte", "timestamp__lte",
        "_sort_desc", "replaceState",
    ):
        assert deep_link in javascript


def test_reader_rejects_foreign_host_before_custom_and_datasette_routes(reader_url: str):
    parts = urlsplit(reader_url)
    for path in (parts.path, "/reader-api/messages", "/-/versions.json", parts.path + ".json"):
        connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
        connection.request("GET", path, headers={"Host": f"rebound.example:{parts.port}"})
        response = connection.getresponse()
        body = response.read().decode("utf-8")
        assert response.status == 403 and "只允许通过本机阅读器地址访问" in body
        connection.close()

    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    connection.request("GET", "/reader-api/messages", headers={"Host": f"localhost:{parts.port}"})
    response = connection.getresponse()
    assert response.status == 200
    response.read()
    connection.close()


def test_reader_api_conversations_search_counts_and_pagination(reader_url: str):
    status, body, headers = _get_with_headers(_api(reader_url, "/reader-api/conversations", limit=1))
    assert status == 200 and headers["content-type"].startswith("application/json")
    payload = json.loads(body)
    assert payload["has_more"] is True and payload["next_offset"] == 1
    first = payload["conversations"][0]
    assert first["conversation"] == "测试群" and first["message_count"] == 2
    assert first["latest_local_time"].startswith("2025-01-03T12:00:00")
    status, body = _get(_api(reader_url, "/reader-api/conversations", limit=1, offset=1))
    second_payload = json.loads(body)
    assert status == 200 and second_payload["has_more"] is False
    assert second_payload["conversations"][0]["conversation"] == "林夏"
    assert second_payload["conversations"][0]["message_count"] == 2

    status, body = _get(_api(reader_url, "/reader-api/conversations", q="林夏"))
    assert status == 200
    assert [row["conversation"] for row in json.loads(body)["conversations"]] == ["林夏"]
    status, body = _get(_api(reader_url, "/reader-api/conversations", q="%"))
    assert status == 200 and json.loads(body)["conversations"] == []


def test_reader_api_messages_chinese_search_filters_and_cursor(reader_url: str):
    status, body = _get(_api(reader_url, "/reader-api/messages", q="今天", _sort_desc="timestamp"))
    payload = json.loads(body)
    assert status == 200 and [row["id"] for row in payload["messages"]] == [2, 1]
    assert all("今天" in row["text"] for row in payload["messages"])
    assert payload["has_earlier"] is False and payload["next_before_id"] is None

    status, body = _get(_api(reader_url, "/reader-api/messages", q="元宝"))
    xss_payload = json.loads(body)
    assert status == 200 and xss_payload["messages"][0]["text"] == "元宝 <script>"
    status, body = _get(_api(reader_url, "/reader-api/messages", q="%"))
    assert status == 200 and json.loads(body)["messages"] == []

    status, body = _get(_api(reader_url, "/reader-api/messages", limit=2, _sort_desc="timestamp"))
    first_page = json.loads(body)
    assert status == 200 and [row["id"] for row in first_page["messages"]] == [3, 2]
    assert first_page["has_more"] is True and first_page["next_before_id"] == 2
    status, body = _get(_api(
        reader_url, "/reader-api/messages", limit=2, _sort_desc="timestamp", before_id=2,
    ))
    second_page = json.loads(body)
    assert status == 200 and [row["id"] for row in second_page["messages"]] == [1, 4]
    assert second_page["has_earlier"] is False

    friend_ref = conversation_ref("wxid_friend")
    status, body = _get(_api(
        reader_url,
        "/reader-api/messages",
        conversation_ref=friend_ref,
        q="今天",
        sender="林夏",
        kind="text",
        timestamp_gte=_ts("2025-01-02 00:00:00"),
        timestamp_lte=_ts("2025-01-02 23:59:59"),
    ))
    filtered = json.loads(body)
    assert status == 200 and [row["id"] for row in filtered["messages"]] == [2]
    assert filtered["messages"][0]["direction"] == "received"
    status, body = _get(_api(reader_url, "/reader-api/messages", conversation="测试群", kind="other"))
    assert status == 200 and [row["id"] for row in json.loads(body)["messages"]] == [4]
    status, body = _get(_api(
        reader_url, "/reader-api/messages", direction="sent", kind="text", kind_not="system",
    ))
    assert status == 200 and [row["id"] for row in json.loads(body)["messages"]] == [1]
    status, body = _get(_api(reader_url, "/reader-api/messages", kind_not="text"))
    assert status == 200 and [row["id"] for row in json.loads(body)["messages"]] == [4]

    status, body = _get(_api(reader_url, "/reader-api/messages", limit=2, _sort="id", before_id=3))
    ascending = json.loads(body)
    assert status == 200 and [row["id"] for row in ascending["messages"]] == [4]


@pytest.mark.parametrize("limit", ["0", "201", "-1", "abc", "1.5"])
def test_reader_api_rejects_invalid_limit(reader_url: str, limit: str):
    status, body = _get(_api(reader_url, "/reader-api/messages", limit=limit))
    assert status == 400 and "limit" in json.loads(body)["error"]


def test_reader_api_whitelist_and_read_only_methods(reader_url: str):
    for params in (
        {"limit": "1&limit=2"},
        {"_sort": "text;DROP TABLE messages"},
        {"conversation_ref": "x"},
        {"kind": "not-a-kind"},
        {"kind_not": "not-a-kind"},
        {"direction": "self"},
        {"timestamp_gte": "20", "timestamp_lte": "10"},
    ):
        status, body = _get(_api(reader_url, "/reader-api/messages", **params))
        assert status == 400 and json.loads(body)["error"]
    status, body = _get(_api(reader_url, "/reader-api/messages", q="你好") + "&_where=1%3D1")
    assert status == 400 and "_where" in body
    status, body = _get(_api(reader_url, "/reader-api/messages", before_id=9999))
    assert status == 400 and "before_id" in body

    parts = urlsplit(_api(reader_url, "/reader-api/messages"))
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    connection.request("POST", parts.path, body=b"DELETE FROM messages")
    response = connection.getresponse()
    assert response.status == 405 and response.getheader("Allow") == "GET, HEAD"
    response.read()
    connection.close()
    status, body = _get(_api(reader_url, "/reader-api/messages", q="你好"))
    assert status == 200 and len(json.loads(body)["messages"]) == 1
