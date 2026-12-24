"""Integration tests for the local import/filter/report workbench."""
from __future__ import annotations

import http.client
import io
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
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
        assert payload["relations"]["contact_insights"][0]["reader_ref"] == contact["reader_ref"]
        assert payload["relations"]["longest_chat_streak"]["reader_ref"] == contact["reader_ref"]
        assert payload["time"]["conversation_sessions"]["most_active"]["reader_ref"] == contact["reader_ref"]
        assert f"/reader/report/{result['report_id']}" in html
    finally:
        workspace.close()


def test_workspace_restores_cached_dataset_and_ui_state_without_original(source_dir: Path, tmp_path: Path):
    cache = tmp_path / "cache"
    workspace = ImportWorkspace(state_dir=cache)
    imported = workspace.inspect(source_dir)
    marketing = next(row for row in imported["inventory"] if row["suspected_marketing"])
    selection = _selection(imported, exclude_conversation_ids=[marketing["id"]])
    workspace.preview(imported["session_id"], selection)
    workspace.save_ui_state(imported["session_id"], {"report": {"title": "恢复后的报告", "top_n": 7}})
    session_id = imported["session_id"]
    workspace.close()
    source_dir.rename(tmp_path / "original-unavailable")

    restored = ImportWorkspace(state_dir=cache)
    try:
        current = restored.current()["session"]
        assert current["restored"] is True
        assert current["session_id"] == session_id
        assert current["messages"] == 6
        assert current["saved_state"]["selection"]["exclude_conversation_ids"] == [marketing["id"]]
        assert current["saved_state"]["report"]["title"] == "恢复后的报告"
        assert current["saved_state"]["report"]["top_n"] == 7
        assert restored.preview(session_id, selection)["kept_messages"] == 3
    finally:
        restored.close()


def test_new_import_and_demo_cannot_be_overwritten_by_stale_session(source_dir: Path, tmp_path: Path):
    workspace = ImportWorkspace(state_dir=tmp_path / "cache")
    try:
        first = workspace.inspect(source_dir)
        second = workspace.inspect(source_dir)
        assert first["session_id"] != second["session_id"]
        with pytest.raises(WebError, match="失效"):
            workspace.save_ui_state(first["session_id"], {"report": {"title": "旧标签页"}})

        demo = workspace.demo()
        assert demo["persistence"]["enabled"] is False
        assert workspace.current()["session"]["session_id"] == second["session_id"]
        active_id = second["session_id"]
    finally:
        workspace.close()

    restored = ImportWorkspace(state_dir=tmp_path / "cache")
    try:
        assert restored.current()["session"]["session_id"] == active_id
    finally:
        restored.close()


def test_concurrent_imports_leave_live_and_disk_on_same_generation(source_dir: Path, tmp_path: Path):
    workspace = ImportWorkspace(state_dir=tmp_path / "cache")
    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            imported = list(executor.map(lambda _: workspace.inspect(source_dir), range(8)))
        live = workspace.current()["session"]
        assert live["session_id"] in {row["session_id"] for row in imported}
        loaded = workspace.store.load()
        assert loaded is not None
        state, dataset = loaded
        assert state["session_id"] == live["session_id"]
        assert len(dataset.messages) == live["messages"] == 6
        assert workspace._persistent_sessions == {live["session_id"]}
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


def test_workspace_withholds_reader_refs_for_same_name_conversations(tmp_path: Path):
    root = tmp_path / "ambiguous"
    root.mkdir()
    for username, content in (("wxid_one", "甲"), ("wxid_two", "乙")):
        (root / f"{username}.json").write_text(_document(
            {"username": username, "displayName": "同名联系人", "isGroup": False},
            [
                {"createTime": _ts("2025-01-01 10:00:00"), "isSent": False, "renderType": "emoji", "content": "[表情]"},
                {"createTime": _ts("2025-01-01 10:01:00"), "isSent": True, "renderType": "emoji", "content": "[表情]"},
                {"createTime": _ts("2025-01-01 10:02:00"), "isSent": False, "renderType": "text", "content": content},
            ],
        ), encoding="utf-8")
    workspace = ImportWorkspace()
    try:
        imported = workspace.inspect(root, format="wda-json")
        workspace.generate(imported["session_id"], {
            "selection": _selection(imported), "sections": ["relations"],
            "output": str(tmp_path / "ambiguous.html"),
        })
        payload = _payload_from_report(tmp_path / "ambiguous.html")
        assert len(payload["relations"]["top_contacts"]) == 2
        assert all("reader_ref" not in row for row in payload["relations"]["top_contacts"])
        assert all("reader_ref" not in row for row in payload["relations"]["contact_insights"])
        assert "reader_ref" not in payload["relations"]["longest_chat_streak"]
        assert all("reader_ref" not in row for row in payload["conversations"])
        assert "reader_ref" not in payload["time"]["conversation_sessions"]["most_active"]
        sticker_streak = payload["content"]["small_counts"]["sticker_streak"]
        assert sticker_streak["messages"] == 2 and "reader_ref" not in sticker_streak
        assert "conversation__exact=" not in (tmp_path / "ambiguous.html").read_text(encoding="utf-8")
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
        assert payload["time"]["conversation_sessions"] == {}
        assert payload["relations"]["quick_responses"] == {}
        assert payload["content"]["small_counts"]["sticker_streak"] == {}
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
