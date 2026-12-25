"""Tests for the local SQLite/Datasette message reader."""
from __future__ import annotations

import base64
import concurrent.futures
import http.client
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo

import pytest

from weanalyse.media import MediaResource
from weanalyse.models import MESSAGE_KIND_LABELS, MESSAGE_KINDS, Dataset, MediaRef, Message, SourceInfo
from weanalyse.reader import ReaderManager, conversation_ref, write_archive

TZ = ZoneInfo("Asia/Shanghai")
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def _reader_browser_available() -> bool:
    if not CHROME.is_file():
        return False
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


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


def _media_request(url: str, *, method: str = "GET", headers: dict[str, str] | None = None):
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
    connection.request(method, parts.path + ("?" + parts.query if parts.query else ""), headers=headers or {})
    response = connection.getresponse()
    body = response.read()
    result = response.status, body, {key.lower(): value for key, value in response.getheaders()}
    connection.close()
    return result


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
    assert "media-src 'self' data:" in headers["content-security-policy"]
    assert '<html lang="zh-CN">' in html
    assert 'id="conversation-search"' in html and 'id="message-search"' in html
    assert 'id="back-to-conversations"' in html and 'id="load-earlier"' in html
    assert 'id="conversation-scroll"' in html and 'id="more-conversations"' in html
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


def _pagination_and_media_dataset() -> Dataset:
    base = _ts("2025-01-01 08:00:00")
    payloads = {
        "text": "普通文字",
        "image": '<msg><img md5="abc123" length="1024" width="640" height="480" /></msg>',
        "voice": '<msg><voicemsg voicelength="5" voiceformat="amr" fromusername="wxid_sender" /></msg>',
        "video": '<msg><videomsg md5="video1" playlength="12" format="mp4" /></msg>',
        "sticker": '<msg><emoji md5="emoji1" desc="猫猫 &lt;script&gt;alert(1)&lt;/script&gt;" /></msg>',
        "link": (
            "<msg><appmsg><title><![CDATA[本地标题 <script>window.__pwned=1</script>]]></title>"
            "<des>仅展示摘要</des><url>https://example.invalid/private</url></appmsg></msg>"
        ),
        "location": '<msg><location poiname="本地地点" label="测试位置" x="31.2" y="121.5" /></msg>',
        "card": '<msg><card nickname="名片测试" username="wxid_card" /></msg>',
        "call": '<msg><voip voipType="1" /></msg>',
        "file": '<msg><appmsg><title>本地文档.pdf</title><appattach fileext="pdf" totallen="2048" /></appmsg></msg>',
        "transfer": '<msg><appmsg><title>转账说明</title><des>仅作展示</des></appmsg></msg>',
        "redpacket": '<msg><appmsg><title>红包标题</title></appmsg></msg>',
        "quote": '<msg><appmsg><title>被引用的摘要</title></appmsg></msg>',
        "applet": '<msg><appmsg><title>小程序标题</title><appid>wx-local</appid></appmsg></msg>',
        "system": "<sysmsg><text>你已加入群聊</text></sysmsg>",
        "other": '<unknown payload="x"><script>window.__pwned=2</script></unknown>',
    }
    messages = []
    for index, kind in enumerate(MESSAGE_KINDS):
        messages.append(Message(
            base + index,
            "media-conversation",
            "多媒体会话",
            "friend",
            None if kind == "system" else False,
            "系统" if kind == "system" else "林夏",
            kind,
            payloads[kind],
        ))
    # The media conversation is oldest, so it is on the last conversation page.
    for index in range(104):
        messages.append(Message(
            base + 86400 * (index + 1),
            f"contact-{index:03}",
            f"联系人 {index:03}",
            "friend",
            False,
            f"联系人 {index:03}",
            "text",
            f"第 {index:03} 个会话",
        ))
    return Dataset(messages, SourceInfo("test", "inline", "分页和媒体测试"), [])

@pytest.fixture(scope="module")
def pagination_media_reader_url(tmp_path_factory: pytest.TempPathFactory):
    pytest.importorskip("datasette")
    archive_path = tmp_path_factory.mktemp("chat-reader-media") / "messages.sqlite"
    archive = write_archive(_pagination_and_media_dataset(), archive_path)
    manager = ReaderManager()
    try:
        yield manager.open_archive(archive["path"])
    finally:
        manager.close()


def test_reader_api_all_conversation_pages_and_last_page_search(pagination_media_reader_url: str):
    references = []
    names = []
    offset = 0
    pages = 0
    while True:
        status, body = _get(_api(pagination_media_reader_url, "/reader-api/conversations", limit=40, offset=offset))
        assert status == 200
        payload = json.loads(body)
        references.extend(row["conversation_ref"] for row in payload["conversations"])
        names.extend(row["conversation"] for row in payload["conversations"])
        pages += 1
        if not payload["has_more"]:
            assert payload["next_offset"] is None
            break
        offset = payload["next_offset"]
        assert pages < 10
    assert pages == 3
    assert len(references) == len(set(references)) == 105
    assert names[-1] == "多媒体会话"

    status, body = _get(_api(pagination_media_reader_url, "/reader-api/conversations", q="多媒体会话"))
    result = json.loads(body)
    assert status == 200 and result["has_more"] is False
    assert [row["conversation"] for row in result["conversations"]] == ["多媒体会话"]


def test_reader_api_non_text_presentation_and_media_limits(pagination_media_reader_url: str):
    status, body = _get(_api(
        pagination_media_reader_url,
        "/reader-api/messages",
        conversation="多媒体会话",
        kind_not="text",
        limit=50,
    ))
    assert status == 200
    messages = json.loads(body)["messages"]
    by_kind = {message["kind"]: message for message in messages}
    assert set(by_kind) == set(MESSAGE_KINDS) - {"text"}
    for kind, message in by_kind.items():
        presentation = message["presentation"]
        assert presentation["label"] == MESSAGE_KIND_LABELS[kind]
        assert isinstance(presentation["metadata"], list)
        assert isinstance(presentation["has_raw_payload"], bool)
        if kind in {"image", "voice", "video", "sticker"}:
            media = presentation["media"]
            assert media["status"] == "unavailable"
            assert media["kind"] == ("audio" if kind == "voice" else ("video" if kind == "video" else "image"))
            assert "无法预览或播放" in media["reason"]
            assert not ({"url", "src", "path"} & set(media))

    image = by_kind["image"]["presentation"]
    assert image["summary"] == "" and image["has_raw_payload"] is True
    assert {(item["key"], item["value"]) for item in image["metadata"]} >= {("md5", "abc123"), ("length", "1024")}
    voice = by_kind["voice"]["presentation"]
    assert {(item["key"], item["value"]) for item in voice["metadata"]} >= {
        ("voicelength", "5"), ("voiceformat", "amr"),
    }
    assert by_kind["sticker"]["presentation"]["summary"] == "猫猫 <script>alert(1)</script>"
    assert by_kind["system"]["presentation"]["summary"] == "你已加入群聊"
    link_metadata = by_kind["link"]["presentation"]["metadata"]
    assert {(item["key"], item["value"]) for item in link_metadata} >= {
        ("url", "https://example.invalid/private"),
    }
    assert "<msg><img" in by_kind["image"]["text"]

    status, body = _get(_api(
        pagination_media_reader_url, "/reader-api/messages", conversation="多媒体会话", kind="text",
    ))
    assert status == 200 and "presentation" not in json.loads(body)["messages"][0]

@pytest.mark.skipif(not _reader_browser_available(), reason="system Chrome / Playwright not available")
def test_reader_chrome_scrolls_all_conversations_and_renders_media_safely(pagination_media_reader_url: str):
    from playwright.sync_api import expect, sync_playwright

    console_errors = []
    page_errors = []
    requests = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.add_init_script("""
            const originalFetch = window.fetch.bind(window);
            window.fetch = async (input, init) => {
                const rawUrl = typeof input === "string" ? input : input.url;
                const url = new URL(rawUrl, window.location.origin);
                if (url.pathname === "/reader-api/conversations" && url.searchParams.get("q") === "联系人 103") {
                    await new Promise((resolve) => window.setTimeout(resolve, 900));
                }
                return originalFetch(input, init);
            };
        """)
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto(pagination_media_reader_url, wait_until="load")
        expect(page.locator(".conversation-button")).to_have_count(100)
        assert page.locator("#more-conversations").is_visible()

        page.eval_on_selector("#conversation-scroll", "element => { element.scrollTop = element.scrollHeight; }")
        expect(page.locator(".conversation-button")).to_have_count(105)
        assert "共 105 个会话" in page.locator("#conversation-status").inner_text()
        media_conversation = page.locator(".conversation-button").filter(has_text="多媒体会话")
        assert media_conversation.count() == 1
        media_conversation.click()
        page.locator('.message-bubble[data-kind="image"]').wait_for(state="visible")

        assert page.locator(".message-bubble[data-kind]").count() == 14
        assert page.locator(".system-message").count() == 1
        assert "你已加入群聊" in page.locator(".system-message").inner_text()
        image = page.locator('.message-bubble[data-kind="image"]')
        assert "当前归档未保存可验证的本地媒体文件或路径" in image.locator(".media-unavailable").inner_text()
        voice = page.locator('.message-bubble[data-kind="voice"]')
        assert "语音时长参数（源值）" in voice.locator(".message-metadata").inner_text()
        assert "5" in voice.locator(".message-metadata").inner_text()
        sticker = page.locator('.message-bubble[data-kind="sticker"]')
        assert "猫猫 <script>alert(1)</script>" in sticker.inner_text()

        link = page.locator('.message-bubble[data-kind="link"]')
        assert "https://example.invalid/private" in link.locator(".message-metadata").inner_text()
        assert link.locator("a").count() == 0
        link.locator("summary").click()
        assert "<url>https://example.invalid/private</url>" in link.locator(".message-raw-content").inner_text()
        other = page.locator('.message-bubble[data-kind="other"]')
        other.locator("summary").click()
        assert "<script>window.__pwned=2</script>" in other.locator(".message-raw-content").inner_text()
        assert page.evaluate("window.__pwned") is None
        assert page.locator("img, audio, video, iframe").count() == 0

        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        page.click("#back-to-conversations")
        assert "chat-open" not in (page.locator("body").get_attribute("class") or "")
        page.evaluate("""
            () => {
                const input = document.getElementById("conversation-search");
                const search = (value) => {
                    input.value = value;
                    input.dispatchEvent(new Event("input", { bubbles: true }));
                };
                search("联系人 103");
                window.setTimeout(() => search("联系人 102"), 300);
            }
        """)
        expect(page.locator(".conversation-button")).to_have_count(1)
        expect(page.locator(".conversation-button")).to_contain_text("联系人 102")
        assert all(urlsplit(url).hostname in {"127.0.0.1", "localhost"} for url in requests)
        browser.close()

    assert page_errors == []
    assert console_errors == []


@pytest.mark.skipif(not _reader_browser_available(), reason="system Chrome / Playwright not available")
def test_reader_chrome_hidden_mobile_pagination_and_second_page_name_deep_link(pagination_media_reader_url: str):
    from playwright.sync_api import expect, sync_playwright

    console_errors = []
    page_errors = []
    deep_link = pagination_media_reader_url + "?" + urlencode({"conversation__exact": "联系人 003"})
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)

        desktop_requests = []
        desktop = browser.new_page(viewport={"width": 1280, "height": 800})
        desktop.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        desktop.on("pageerror", lambda error: page_errors.append(str(error)))
        desktop.on("request", lambda request: desktop_requests.append(request.url) if urlsplit(request.url).path == "/reader-api/conversations" else None)
        desktop.goto(deep_link, wait_until="load")
        expect(desktop.locator("#chat-title")).to_have_text("联系人 003")
        expect(desktop.locator(".message-list .message-text")).to_have_text("第 003 个会话")
        expect(desktop.locator(".conversation-button")).to_have_count(100)
        assert desktop.evaluate("document.getElementById('conversation-scroll').clientHeight") > 0
        assert len(desktop_requests) == 1
        desktop_query = parse_qs(urlsplit(desktop.url).query)
        assert desktop_query["conversation__exact"] == ["联系人 003"]
        assert "conversation_ref__exact" not in desktop_query

        mobile_requests = []
        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        mobile.on("pageerror", lambda error: page_errors.append(str(error)))
        mobile.on("request", lambda request: mobile_requests.append(request.url) if urlsplit(request.url).path == "/reader-api/conversations" else None)
        mobile.goto(deep_link, wait_until="load")
        expect(mobile.locator("#conversation-panel")).to_be_hidden()
        expect(mobile.locator("#chat-title")).to_have_text("联系人 003")
        expect(mobile.locator(".message-list .message-text")).to_have_text("第 003 个会话")
        expect(mobile.locator(".conversation-button")).to_have_count(100)
        assert mobile.evaluate("document.getElementById('conversation-scroll').clientHeight") == 0
        mobile.wait_for_timeout(350)
        assert len(mobile_requests) == 1

        mobile.click("#back-to-conversations")
        expect(mobile.locator("#conversation-panel")).to_be_visible()
        assert mobile.evaluate("document.getElementById('conversation-scroll').clientHeight") > 0
        mobile.eval_on_selector("#conversation-scroll", "element => { element.scrollTop = element.scrollHeight; }")
        expect(mobile.locator(".conversation-button")).to_have_count(105)
        assert [parse_qs(urlsplit(url).query)["offset"][0] for url in mobile_requests] == ["0", "100"]
        target = mobile.locator(".conversation-button").filter(has_text="联系人 003")
        expect(target).to_have_attribute("aria-current", "true")
        browser.close()

    assert page_errors == []
    assert console_errors == []


def _media_dataset(root: Path) -> Dataset:
    reference = MediaRef(
        provider="wechat4",
        source_root=str(root),
        account="private-account",
        conversation_id="private-conversation",
        local_id=123456,
        local_type=3,
        shard="message__message_0.db",
        server_id=987654,
    )
    return Dataset(
        [Message(_ts("2025-01-01 10:00:00"), "wxid_friend", "测试会话", "friend", False, "测试", "image", "[图片]", reference)],
        SourceInfo("wechat4", str(root), "媒体测试"),
        [],
    )


def test_media_archive_private_index_and_http_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("datasette")
    archive_path = tmp_path / "messages.sqlite"
    archive = write_archive(_media_dataset(tmp_path / "private-root"), archive_path)
    assert archive["media"] == 1
    sidecar = Path(archive["media_index"])
    assert sidecar.is_file()
    main_bytes = archive_path.read_bytes()
    assert b"private-account" not in main_bytes and b"private-conversation" not in main_bytes
    connection = sqlite3.connect(archive_path)
    try:
        media_ref = connection.execute("SELECT media_ref FROM messages").fetchone()[0]
        assert len(media_ref) == 32 and media_ref.islower()
    finally:
        connection.close()

    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    resource_path = tmp_path / "decoded.png"
    resource_path.write_bytes(png)
    closed = []

    class FakeResolver:
        def __init__(self, _cache_dir):
            pass

        def resolve(self, ref, kind):
            assert kind == "image" and ref.local_id == 123456 and ref.shard == "message__message_0.db"
            return MediaResource(resource_path, "image/png", len(png))

        def close(self):
            closed.append(True)

    monkeypatch.setattr("weanalyse.reader.MediaResolver", FakeResolver)
    manager = ReaderManager()
    try:
        base = manager.open_archive(archive_path)
        status, body = _get(_api(base, "/reader-api/messages", kind="image"))
        assert status == 200
        message = json.loads(body)["messages"][0]
        media = message["presentation"]["media"]
        assert media["status"] == "available" and media["kind"] == "image"
        assert "source_root" not in body and "local_id" not in body and "private-account" not in body
        media_url = _api(base, "") + media["url"]

        status, _, _ = _media_request(media_url.replace("key=", "key=wrong-"))
        assert status == 403
        status, data, headers = _media_request(media_url)
        assert status == 200 and data == png and headers["content-type"] == "image/png"
        assert headers["accept-ranges"] == "bytes" and headers["cross-origin-resource-policy"] == "same-origin"
        status, data, headers = _media_request(media_url, method="HEAD")
        assert status == 200 and data == b"" and int(headers["content-length"]) == len(png)
        status, data, headers = _media_request(media_url, headers={"Range": "bytes=1-3"})
        assert status == 206 and data == png[1:4] and headers["content-range"] == f"bytes 1-3/{len(png)}"
        status, _ = _get(_api(base, "/messages/media"))
        assert status == 404
    finally:
        manager.close()
    assert closed == [True]

    rewritten = write_archive(_media_dataset(tmp_path / "private-root"), archive_path)
    assert rewritten["media_index"] != archive["media_index"]
    assert not sidecar.exists() and Path(rewritten["media_index"]).is_file()


def test_media_archive_missing_sidecar_degrades_to_summary(tmp_path: Path):
    pytest.importorskip("datasette")
    archive = write_archive(_media_dataset(tmp_path / "private-root"), tmp_path / "messages.sqlite")
    Path(archive["media_index"]).unlink()
    manager = ReaderManager()
    try:
        base = manager.open_archive(archive["path"])
        status, body = _get(_api(base, "/reader-api/messages", kind="image"))
        assert status == 200
        media = json.loads(body)["messages"][0]["presentation"]["media"]
        assert media["status"] == "unavailable" and "url" not in media
    finally:
        manager.close()


def test_v1_archive_stays_readable_without_media_columns(tmp_path: Path):
    pytest.importorskip("datasette")
    archive_path = tmp_path / "messages.sqlite"
    archive = write_archive(_media_dataset(tmp_path / "private-root"), archive_path)
    Path(archive["media_index"]).unlink()
    connection = sqlite3.connect(archive_path)
    try:
        connection.execute("ALTER TABLE messages DROP COLUMN media_ref")
        connection.execute("DELETE FROM metadata WHERE key IN ('archive_id', 'media_catalog')")
        connection.execute("PRAGMA user_version=1")
        connection.commit()
    finally:
        connection.close()
    manager = ReaderManager()
    try:
        base = manager.open_archive(archive_path)
        status, body = _get(_api(base, "/reader-api/messages", kind="image"))
        assert status == 200
        message = json.loads(body)["messages"][0]
        assert message["text"] == "[图片]" and message["media_ref"] is None
        assert message["presentation"]["media"]["status"] == "unavailable"
    finally:
        manager.close()


def test_archive_cleanup_failure_preserves_committed_pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def fail_iterdir(_self):
        raise OSError("injected cleanup failure")

    monkeypatch.setattr(Path, "iterdir", fail_iterdir)
    archive = write_archive(_media_dataset(tmp_path / "private-root"), tmp_path / "messages.sqlite")
    main = sqlite3.connect(archive["path"])
    private = sqlite3.connect(archive["media_index"])
    try:
        archive_id = main.execute("SELECT value FROM metadata WHERE key='archive_id'").fetchone()[0]
        private_id = private.execute("SELECT value FROM metadata WHERE key='archive_id'").fetchone()[0]
        assert archive_id == private_id
    finally:
        main.close()
        private.close()


def test_concurrent_archive_writes_never_delete_winning_sidecar(tmp_path: Path):
    path = tmp_path / "messages.sqlite"
    barrier = threading.Barrier(2)

    def write():
        barrier.wait(timeout=10)
        return write_archive(_media_dataset(tmp_path / "private-root"), path)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        results = [executor.submit(write) for _ in range(2)]
        archives = [future.result(timeout=30) for future in results]
    expected = {item["media_index"] for item in archives}
    connection = sqlite3.connect(path)
    try:
        catalog = connection.execute("SELECT value FROM metadata WHERE key='media_catalog'").fetchone()[0]
        archive_id = connection.execute("SELECT value FROM metadata WHERE key='archive_id'").fetchone()[0]
        media_ref = connection.execute("SELECT media_ref FROM messages").fetchone()[0]
    finally:
        connection.close()
    candidates = [candidate for candidate in expected if candidate.endswith(catalog + ".private-media.sqlite3")]
    assert len(candidates) == 1
    private_path = candidates[0]
    assert Path(private_path).is_file()
    private = sqlite3.connect(private_path)
    try:
        assert private.execute("SELECT value FROM metadata WHERE key='archive_id'").fetchone()[0] == archive_id
        assert private.execute("SELECT COUNT(*) FROM media WHERE media_ref=?", (media_ref,)).fetchone()[0] == 1
    finally:
        private.close()
    assert len(list(tmp_path.glob(".*.private-media.sqlite3"))) == 1
