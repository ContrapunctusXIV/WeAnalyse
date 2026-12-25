"""Real-Chrome tests for reader media lazy loading, using only mocked API media."""
from __future__ import annotations

import base64
import io
import json
import re
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
WEB_ROOT = Path(__file__).resolve().parents[1] / "src" / "weanalyse" / "web"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
MEDIA_LABELS = {"image": "图片", "sticker": "表情", "voice": "语音", "video": "视频"}
MEDIA_KINDS = {"image": "image", "sticker": "image", "voice": "audio", "video": "video"}


def _browser_available() -> bool:
    if not CHROME.is_file():
        return False
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


pytestmark = pytest.mark.skipif(not _browser_available(), reason="system Chrome / Playwright not available")


def _wav_bytes() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b"\0\0" * 800)
    return output.getvalue()


WAV = _wav_bytes()


def _text_message(message_id: int, text: str, conversation_ref: str = "first") -> dict:
    return {
        "id": message_id,
        "timestamp": 1735689600 + message_id,
        "local_time": f"2025-01-01T08:{message_id % 60:02d}:00",
        "conversation_ref": conversation_ref,
        "conversation": "第二个会话" if conversation_ref == "second" else "媒体会话",
        "conversation_kind": "friend",
        "direction": "received",
        "sender": "林夏",
        "kind": "text",
        "text": text,
    }


def _media_message(message_id: int, kind: str, summary: str) -> dict:
    message = _text_message(message_id, f"<{kind}>原始元数据")
    message.update({
        "kind": kind,
        "presentation": {
            "label": MEDIA_LABELS[kind],
            "summary": summary,
            "metadata": [{"key": "source", "label": "来源标记", "value": f"{kind}-metadata"}],
            "has_raw_payload": False,
            "media": {
                "status": "unavailable",
                "kind": MEDIA_KINDS[kind],
                "reason": "测试原始媒体不可用",
            },
        },
    })
    return message


def _messages() -> list[dict]:
    messages = [
        _text_message(index, f"顶部占位 {index} " + "仅用于撑开滚动区域。" * 30)
        for index in range(1, 11)
    ]
    messages.extend([
        _media_message(20, "image", "懒加载图片摘要"),
        _media_message(21, "sticker", "懒加载表情摘要"),
        _media_message(22, "voice", "懒加载语音摘要"),
        _media_message(23, "video", "懒加载视频摘要"),
        _media_message(24, "image", "失败图片摘要"),
        _media_message(25, "voice", "失败语音摘要"),
        _media_message(26, "video", "失败视频摘要"),
        _media_message(27, "image", "跨源图片摘要"),
        _media_message(28, "image", "错误路径图片摘要"),
        _media_message(29, "sticker", "不可用表情摘要"),
    ])
    return messages


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class _ReaderHandler(BaseHTTPRequestHandler):
    def _respond(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; media-src 'self' data:; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler API
        parsed = urlsplit(self.path)
        if parsed.path in {"/", "/reader"}:
            self._respond((WEB_ROOT / "reader.html").read_bytes(), "text/html; charset=utf-8")
            return
        if parsed.path in {"/reader-static/reader.js", "/reader-static/reader.css"}:
            name = parsed.path.rsplit("/", 1)[-1]
            content_type = "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
            self._respond((WEB_ROOT / name).read_bytes(), content_type)
            return
        if parsed.path == "/reader-api/conversations":
            conversations = [
                {
                    "conversation_ref": ref,
                    "conversation": "第二个会话" if ref == "second" else "媒体会话",
                    "conversation_kind": "friend",
                    "message_count": 1,
                    "latest_local_time": "2025-01-01T09:00:00",
                }
                for ref in ("first", "second")
            ]
            self._respond(_json_bytes({
                "conversations": conversations, "has_more": False, "next_offset": None,
            }), "application/json; charset=utf-8")
            return
        if parsed.path == "/reader-api/messages":
            query = parse_qs(parsed.query)
            conversation_ref = query.get("conversation_ref", ["first"])[0]
            if conversation_ref == "second":
                messages = [_text_message(90, "第二个会话仅文字", "second")]
            elif query.get("q", [""])[0] == "only-text":
                messages = [_text_message(91, "仅文字搜索结果")]
            else:
                messages = _messages()
            self._respond(_json_bytes({
                "messages": messages,
                "direction": "ASC",
                "sort": "id",
                "has_more": False,
                "next_before_id": None,
            }), "application/json; charset=utf-8")
            return
        self._respond(b"not found", "text/plain; charset=utf-8", 404)

    def log_message(self, _format: str, *args: object) -> None:
        pass


@pytest.fixture
def reader_origin():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ReaderHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _available(kind: str, ref: str, mime: str, url: str | None = None) -> dict:
    return {
        "status": "available",
        "kind": MEDIA_KINDS[kind],
        "url": url or f"/reader-api/media/{ref}?key=test-token",
        "mime": mime,
    }


def _rewrite_messages(route, specs: dict[int, dict]) -> None:
    response = route.fetch()
    payload = json.loads(response.body())
    for message in payload["messages"]:
        if message["id"] in specs:
            message["presentation"]["media"] = specs[message["id"]]
    headers = dict(response.headers)
    headers.pop("content-length", None)
    headers["content-type"] = "application/json; charset=utf-8"
    route.fulfill(response=response, body=_json_bytes(payload), headers=headers)


def _bubble(page, summary: str):
    return page.locator(".message-bubble").filter(has_text=summary)


def _wait_for_media_request(page, requests: list[str], ref: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if any(f"/reader-api/media/{ref}?" in url for url in requests):
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"media request was not observed: {ref}; requests={requests!r}")


def test_media_waits_for_messages_viewport_and_supports_mobile(reader_origin: str):
    from playwright.sync_api import expect, sync_playwright

    refs = {20: "a" * 32, 21: "b" * 32, 22: "c" * 32, 23: "d" * 32}
    specs = {
        20: _available("image", refs[20], "image/png"),
        21: _available("sticker", refs[21], "image/png"),
        22: _available("voice", refs[22], "audio/wav"),
        23: _available("video", refs[23], "video/mp4"),
    }
    media_requests: list[str] = []
    page_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 640})
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("request", lambda request: media_requests.append(request.url) if "/reader-api/media/" in request.url else None)
        page.route("**/reader-api/messages?*", lambda route: _rewrite_messages(route, specs))

        def serve_media(route) -> None:
            ref = urlsplit(route.request.url).path.rsplit("/", 1)[-1]
            bodies = {refs[20]: ("image/png", PNG), refs[21]: ("image/png", PNG), refs[22]: ("audio/wav", WAV)}
            mime, body = bodies.get(ref, ("video/mp4", b"\x00\x00\x00\x18ftypmp42mock-video-bytes"))
            route.fulfill(status=200, content_type=mime, body=body)

        page.route("**/reader-api/media/*", serve_media)
        page.goto(reader_origin + "/?_sort=id", wait_until="load")
        expect(page.locator(".media-preview")).to_have_count(4)
        expect(page.locator("#messages-scroll")).to_have_js_property("scrollTop", 0)
        assert page.locator(".media-preview .lazy-media").evaluate_all(
            "elements => elements.every(element => !element.hasAttribute('src'))"
        )
        assert page.locator(".media-preview").first.evaluate(
            "element => element.getBoundingClientRect().top >= document.getElementById('messages-scroll').getBoundingClientRect().bottom"
        )
        page.wait_for_timeout(300)
        assert media_requests == []

        summaries = {20: "懒加载图片摘要", 21: "懒加载表情摘要", 22: "懒加载语音摘要", 23: "懒加载视频摘要"}
        for message_id, summary in summaries.items():
            preview = _bubble(page, summary).locator(".media-preview")
            preview.scroll_into_view_if_needed()
            expect(preview.locator(".lazy-media")).to_have_attribute(
                "src", re.compile(rf"^/reader-api/media/{refs[message_id]}\?key=test-token$"),
            )

        for message_id in (20, 21):
            preview = _bubble(page, summaries[message_id]).locator(".media-preview")
            expect(preview).to_have_attribute("data-media-state", "loaded")
            image = preview.locator("img")
            expect(image).to_have_attribute("loading", "lazy")
            expect(image).to_have_attribute("decoding", "async")
            assert image.evaluate("element => element.naturalWidth") == 1
            _wait_for_media_request(page, media_requests, refs[message_id])

        audio = _bubble(page, summaries[22]).locator("audio")
        expect(audio).to_have_attribute("controls", "")
        expect(audio).to_have_attribute("preload", "none")
        assert audio.get_attribute("autoplay") is None
        audio.evaluate("element => element.load()")
        _wait_for_media_request(page, media_requests, refs[22])
        video = _bubble(page, summaries[23]).locator("video")
        expect(video).to_have_attribute("controls", "")
        expect(video).to_have_attribute("preload", "none")
        assert video.get_attribute("autoplay") is None
        assert video.evaluate("element => element.playsInline && element.paused")
        assert page.locator(".lazy-media").evaluate_all(
            "elements => elements.every(element => { const url = new URL(element.src); "
            "return url.origin === location.origin && url.pathname.startsWith('/reader-api/media/'); })"
        )

        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert page.locator(".media-preview").evaluate_all(
            "elements => elements.every(element => element.getBoundingClientRect().width <= window.innerWidth)"
        )
        expect(page.locator("#conversation-panel")).to_be_hidden()
        page.fill("#message-search", "only-text")
        page.click(".search-button")
        expect(page.locator(".message-text").filter(has_text="仅文字搜索结果")).to_be_visible()
        expect(page.locator(".media-preview, .lazy-media")).to_have_count(0)
        browser.close()

    assert page_errors == []


def test_media_failures_preserve_summary_and_reject_unsafe_urls(reader_origin: str):
    from playwright.sync_api import expect, sync_playwright

    refs = {24: "e" * 32, 25: "f" * 32, 26: "0" * 32}
    specs = {
        24: _available("image", refs[24], "image/png"),
        25: _available("voice", refs[25], "audio/wav"),
        26: _available("video", refs[26], "video/mp4"),
        27: _available("image", "1" * 32, "image/png", f"https://example.invalid/reader-api/media/{'1' * 32}?key=x"),
        28: _available("image", "2" * 32, "image/png", f"/reader-api/not-media/{'2' * 32}?key=x"),
    }
    media_requests: list[str] = []
    pending_routes = {}
    page_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 640})
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("request", lambda request: media_requests.append(request.url) if "/reader-api/media/" in request.url else None)
        page.route("**/reader-api/messages?*", lambda route: _rewrite_messages(route, specs))
        # Hold each request until its src is observed. Aborting inside the route
        # handler races the assertion because failMedia deliberately removes it.
        page.route("**/reader-api/media/*", lambda route: pending_routes.__setitem__(
            urlsplit(route.request.url).path.rsplit("/", 1)[-1], route,
        ))
        page.goto(reader_origin + "/?_sort=id", wait_until="load")
        expect(page.locator(".media-preview")).to_have_count(3)
        page.wait_for_timeout(250)
        assert media_requests == []

        summaries = {24: "失败图片摘要", 25: "失败语音摘要", 26: "失败视频摘要"}
        for message_id, summary in summaries.items():
            bubble = _bubble(page, summary)
            preview = bubble.locator(".media-preview")
            preview.scroll_into_view_if_needed()
            media = preview.locator(".lazy-media")
            expect(media).to_have_attribute("src", re.compile(rf"^/reader-api/media/{refs[message_id]}"))
            if message_id != 24:
                media.evaluate("element => element.load()")
            _wait_for_media_request(page, media_requests, refs[message_id])
            pending_routes[refs[message_id]].abort("failed")
            expect(bubble.locator(".media-unavailable")).to_contain_text("媒体加载失败")
            expect(bubble.locator(".media-preview, img, audio, video")).to_have_count(0)
            expect(bubble.locator(".message-summary")).to_have_text(summary)
            expect(bubble.locator(".message-metadata")).to_contain_text("-metadata")

        for summary in ("跨源图片摘要", "错误路径图片摘要"):
            bubble = _bubble(page, summary)
            expect(bubble.locator(".media-unavailable")).to_contain_text("媒体地址或类型无效")
            expect(bubble.locator(".media-preview, img")).to_have_count(0)
            expect(bubble.locator(".message-summary")).to_have_text(summary)
        unavailable = _bubble(page, "不可用表情摘要")
        expect(unavailable.locator(".media-unavailable")).to_have_text("测试原始媒体不可用")
        assert all(urlsplit(url).hostname == "127.0.0.1" for url in media_requests)
        browser.close()

    assert page_errors == []


def test_switching_conversation_cleans_pending_media(reader_origin: str):
    from playwright.sync_api import Error, expect, sync_playwright

    ref = "3" * 32
    specs = {20: _available("image", ref, "image/png")}
    pending_routes = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 640})
        page.route("**/reader-api/messages?*", lambda route: _rewrite_messages(route, specs))
        page.route("**/reader-api/media/*", lambda route: pending_routes.append(route))
        page.goto(reader_origin + "/?_sort=id", wait_until="load")
        preview = _bubble(page, "懒加载图片摘要").locator(".media-preview")
        preview.scroll_into_view_if_needed()
        expect(preview.locator("img")).to_have_attribute("src", re.compile(rf"^/reader-api/media/{ref}"))
        deadline = time.monotonic() + 5
        while not pending_routes and time.monotonic() < deadline:
            page.wait_for_timeout(50)
        assert len(pending_routes) == 1

        page.locator(".conversation-button").filter(has_text="第二个会话").click()
        expect(page.locator("#chat-title")).to_have_text("第二个会话")
        expect(page.locator(".message-text").filter(has_text="第二个会话仅文字")).to_be_visible()
        expect(page.locator(".media-preview, .lazy-media, .media-unavailable")).to_have_count(0)
        try:
            pending_routes[0].fulfill(status=200, content_type="image/png", body=PNG)
        except Error:
            # Chromium may cancel the intercepted request as soon as src is removed.
            pass
        page.wait_for_timeout(200)
        expect(page.locator(".media-preview, .lazy-media, .media-unavailable")).to_have_count(0)
        expect(page.locator(".message-text").filter(has_text="第二个会话仅文字")).to_be_visible()
        browser.close()
