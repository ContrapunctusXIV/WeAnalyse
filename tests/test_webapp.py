"""Integration tests for the local import/filter/report workbench."""
from __future__ import annotations

import http.client
import io
import json
import re
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from weanalyse.cli import build_parser
from weanalyse.models import MESSAGE_KINDS
from weanalyse.webapp import ImportWorkspace, WebError, create_server

TZ = ZoneInfo("Asia/Shanghai")


def _ts(value: str) -> int:
    return int(datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp())


def _document(conversation: dict, messages: list[dict]) -> str:
    return json.dumps({"schemaVersion": 1, "conversation": conversation, "messages": messages}, ensure_ascii=False)


@pytest.fixture()
def source_dir(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    root.mkdir()
    (root / "friend.json").write_text(_document(
        {"username": "wxid_friend", "displayName": "林夏", "isGroup": False},
        [
            {"createTime": _ts("2025-01-01 10:00:00"), "isSent": False, "renderType": "text", "content": "周末去散步吗"},
            {"createTime": _ts("2025-01-02 11:00:00"), "isSent": True, "renderType": "image", "content": "[图片]"},
            {"createTime": _ts("2025-01-03 12:00:00"), "isSent": False, "renderType": "text", "content": "好呀"},
        ],
    ), encoding="utf-8")
    (root / "marketing.json").write_text(_document(
        {"username": "deals@chatroom", "displayName": "品牌优惠券福利群", "isGroup": True},
        [
            {"createTime": _ts("2025-01-01 09:00:00"), "isSent": False, "senderDisplayName": "优惠助手", "renderType": "link", "content": "限时秒杀 https://example.test/a"},
            {"createTime": _ts("2025-01-02 09:00:00"), "isSent": False, "senderDisplayName": "优惠助手", "renderType": "applet", "content": "领取优惠券"},
            {"createTime": _ts("2025-01-03 09:00:00"), "isSent": False, "senderDisplayName": "优惠助手", "renderType": "link", "content": "今日折扣 https://example.test/b"},
        ],
    ), encoding="utf-8")
    return root


def _selection(source: dict, **changes) -> dict:
    selection = {
        "include_conversation_ids": [],
        "exclude_conversation_ids": [],
        "conversation_kinds": ["friend", "group", "official", "unknown"],
        "message_kinds": list(MESSAGE_KINDS),
        "directions": ["sent", "received", "unknown"],
    }
    selection.update(changes)
    return selection


def _payload_from_report(path: Path) -> dict:
    html = path.read_text(encoding="utf-8")
    match = re.search(r"<script type=\"application/json\" id=\"weanalyse-data\">(.*?)</script>", html, re.S)
    assert match
    return json.loads(match.group(1))


def test_workspace_preview_and_selected_report(source_dir: Path, tmp_path: Path):
    workspace = ImportWorkspace()
    try:
        imported = workspace.inspect(source_dir)
        assert imported["messages"] == 6
        assert imported["conversations"] == 2
        assert imported["start"] == "2025-01-01"
        assert imported["end"] == "2025-01-03"
        marketing = next(row for row in imported["inventory"] if row["name"] == "品牌优惠券福利群")
        assert marketing["suspected_marketing"] is True
        assert marketing["marketing_reasons"]

        selection = _selection(imported, exclude_conversation_ids=[marketing["id"]])
        preview = workspace.preview(imported["session_id"], selection)
        assert preview["original_messages"] == 6
        assert preview["kept_messages"] == 3
        assert preview["kept_conversations"] == 1

        output = tmp_path / "nested" / "filtered.html"
        result = workspace.generate(imported["session_id"], {
            "selection": selection,
            "sections": ["overview", "method"],
            "output": str(output),
            "title": "只保留重要的人",
            "top_n": 5,
            "max_words": 20,
        })
        assert output.is_file()
        assert workspace.report(result["report_id"]) == output.resolve()
        html = output.read_text(encoding="utf-8")
        assert 'id="overview"' in html and 'id="method"' in html
        assert 'id="time"' not in html and 'id="relations"' not in html and 'id="content"' not in html
        payload = _payload_from_report(output)
        assert payload["summary"]["total_messages"] == 3
        assert [row["name"] for row in payload["conversations"]] == ["林夏"]
        assert payload["meta"]["selection"]["kept_messages"] == 3
        assert "本地工作台筛选" in payload["methodology"]["notes"][-1]
        archive = output.with_name("filtered.reader.sqlite")
        assert archive.is_file()
        assert payload["meta"]["reader"]["archive"] == archive.name
        assert payload["meta"]["reader"]["messages"] == 3
        assert result["reader_url"] == f"/reader/report/{result['report_id']}"
        contact = payload["relations"]["top_contacts"][0]
        assert len(contact["reader_ref"]) == 24
        assert payload["conversations"][0]["reader_ref"] == contact["reader_ref"]
        assert f"/reader/report/{result['report_id']}" in html
    finally:
        workspace.close()


def test_workspace_combines_message_kind_and_direction(source_dir: Path):
    workspace = ImportWorkspace()
    try:
        imported = workspace.inspect(source_dir)
        preview = workspace.preview(imported["session_id"], _selection(
            imported, message_kinds=["text"], directions=["received"],
        ))
        assert preview["kept_messages"] == 2
        assert preview["kept_conversations"] == 1
    finally:
        workspace.close()


def test_workspace_self_lens_recomputes_metrics_and_disables_response_pairs(source_dir: Path, tmp_path: Path):
    workspace = ImportWorkspace()
    try:
        imported = workspace.inspect(source_dir)
        output = tmp_path / "self.html"
        workspace.generate(imported["session_id"], {
            "selection": _selection(imported, directions=["sent"]),
            "sections": ["overview", "method"], "output": str(output),
        })
        payload = _payload_from_report(output)
        assert payload["summary"]["total_messages"] == 1
        assert payload["summary"]["sent"] == 1
        assert payload["summary"]["received"] == 0
        assert payload["relations"]["contact_insights"] == []
        assert any("本人视角" in note for note in payload["methodology"]["notes"])
        assert any("不生成 contact_insights" in note for note in payload["methodology"]["notes"])
    finally:
        workspace.close()


def test_http_reader_redirects_preserve_chinese_filters(source_dir: Path, running_server, tmp_path: Path):
    pytest.importorskip("datasette")
    pytest.importorskip("uvicorn")
    status, _, imported_body = _request(running_server, "POST", "/api/inspect", payload={"source": str(source_dir)})
    assert status == 200
    imported = json.loads(imported_body)
    connection = http.client.HTTPConnection("127.0.0.1", running_server.server_port, timeout=20)
    path = f"/reader/import/{imported['session_id']}?text__contains=%E6%95%A3%E6%AD%A5"
    connection.request("GET", path)
    response = connection.getresponse()
    location = response.getheader("Location")
    response.read()
    connection.close()
    assert response.status == 302
    assert "/messages/messages?text__contains=%E6%95%A3%E6%AD%A5" in location
    from urllib.parse import urlsplit
    parts = urlsplit(location)
    reader_connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=20)
    reader_connection.request("GET", parts.path + ".json?" + parts.query)
    reader_response = reader_connection.getresponse()
    body = reader_response.read().decode("utf-8")
    reader_connection.close()
    assert reader_response.status == 200
    payload = json.loads(body)
    assert any("周末去散步吗" in str(cell) for row in payload["rows"] for cell in row)


def test_browser_file_upload_uses_tempdir_and_cleans_up(source_dir: Path):
    workspace = ImportWorkspace()
    temporary = workspace.temp_dir
    try:
        raw = (source_dir / "friend.json").read_bytes()
        uploaded = workspace.save_upload("../messages.json", io.BytesIO(raw), len(raw))
        assert uploaded.parent == workspace.upload_dir
        assert uploaded.name.endswith("-messages.json")
        imported = workspace.inspect(uploaded)
        assert imported["messages"] == 3
        assert imported["source"]["format"] == "wda-json"
    finally:
        workspace.close()
    assert not temporary.exists()


def test_workspace_rejects_empty_result_and_bad_dates(source_dir: Path):
    workspace = ImportWorkspace()
    try:
        with pytest.raises(WebError, match="开始日期"):
            workspace.inspect(source_dir, start="2025-02-01", end="2025-01-01")
        imported = workspace.inspect(source_dir)
        with pytest.raises(WebError, match="没有剩余消息"):
            workspace.generate(imported["session_id"], {
                "selection": _selection(imported, directions=["sent"], message_kinds=["voice"]),
                "output": "unused.html",
            })
        with pytest.raises(WebError, match="失效"):
            workspace.preview("missing", _selection(imported))
    finally:
        workspace.close()


@pytest.fixture()
def running_server():
    server = create_server(port=0, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _request(server, method: str, path: str, *, token: bool = True, payload: dict | None = None):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=20)
    headers = {}
    body = None
    if token:
        headers["X-WeAnalyse-Token"] = server.token
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    content = response.read()
    result = (response.status, dict(response.getheaders()), content)
    connection.close()
    return result


def test_http_static_security_and_api_flow(running_server, source_dir: Path):
    status, headers, body = _request(running_server, "GET", "/", token=False)
    assert status == 200
    assert running_server.token.encode() in body
    assert b"%%API_TOKEN%%" not in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    status, _, _ = _request(running_server, "POST", "/api/demo", token=False)
    assert status == 403

    status, _, body = _request(running_server, "POST", "/api/inspect", payload={"source": str(source_dir)})
    assert status == 200, body
    imported = json.loads(body)
    status, _, body = _request(running_server, "POST", "/api/preview", payload={
        "session_id": imported["session_id"],
        "selection": _selection(imported, message_kinds=["text"]),
    })
    assert status == 200, body
    assert json.loads(body)["kept_messages"] == 2


def test_ui_cli_and_loopback_guard():
    args = build_parser().parse_args(["ui", "--port", "0", "--no-open", "--quiet"])
    assert args.command == "ui" and args.port == 0 and args.no_open and args.quiet
    with pytest.raises(ValueError, match="只允许"):
        create_server(host="0.0.0.0", port=0)
