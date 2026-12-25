"""Optional real-Chrome acceptance test for the local workbench UI."""
from __future__ import annotations

import json
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from weanalyse.webapp import ImportWorkspace, create_server

CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
TZ = ZoneInfo("Asia/Shanghai")


def _browser_available() -> bool:
    if not CHROME.is_file():
        return False
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


def _ts(value: str) -> int:
    return int(datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp())


def _write_source(root: Path) -> Path:
    root.mkdir()
    friend = {
        "schemaVersion": 1,
        "conversation": {"username": "wxid_friend", "displayName": "林夏", "isGroup": False},
        "messages": [
            {"createTime": _ts("2025-01-01 10:00:00"), "isSent": False, "renderType": "text", "content": "周末去散步吗"},
            {"createTime": _ts("2025-01-02 11:00:00"), "isSent": True, "renderType": "image", "content": "[图片]"},
            {"createTime": _ts("2025-01-03 12:00:00"), "isSent": False, "renderType": "text", "content": "好呀"},
        ],
    }
    marketing = {
        "schemaVersion": 1,
        "conversation": {"username": "deals@chatroom", "displayName": "品牌优惠券福利群", "isGroup": True},
        "messages": [
            {"createTime": _ts("2025-01-01 09:00:00"), "isSent": False, "senderDisplayName": "优惠助手", "renderType": "link", "content": "限时秒杀 https://example.test/a"},
            {"createTime": _ts("2025-01-02 09:00:00"), "isSent": False, "senderDisplayName": "优惠助手", "renderType": "applet", "content": "领取优惠券"},
            {"createTime": _ts("2025-01-03 09:00:00"), "isSent": False, "senderDisplayName": "优惠助手", "renderType": "link", "content": "今日折扣 https://example.test/b"},
        ],
    }
    (root / "friend.json").write_text(json.dumps(friend, ensure_ascii=False), encoding="utf-8")
    (root / "marketing.json").write_text(json.dumps(marketing, ensure_ascii=False), encoding="utf-8")
    return root


@pytest.mark.skipif(not _browser_available(), reason="system Chrome / Playwright not available")
def test_complete_filter_and_report_flow_in_chrome(tmp_path: Path):
    from playwright.sync_api import sync_playwright

    source = _write_source(tmp_path / "source")
    archive = tmp_path / "chat-export.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in source.iterdir():
            bundle.write(path, arcname=path.name)
    output = tmp_path / "filtered-report.html"
    server = create_server(port=0, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_requests: list[str] = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.on("requestfailed", lambda request: failed_requests.append(request.url))
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="load")
            assert "筛选聊天记录" in page.locator("h1").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=tmp_path / "01-import.png", full_page=True)

            page.set_input_files("#source-file", str(archive))
            assert page.locator("#dropzone-title").inner_text() == archive.name
            page.click("#scan-button")
            page.locator("#step-2").wait_for(state="visible", timeout=30000)
            assert page.locator("#stat-messages").inner_text() == "6"
            assert page.locator("#stat-marketing").inner_text() == "1"
            assert page.locator(".conversation-row").count() == 2
            page.screenshot(path=tmp_path / "02-filter.png", full_page=True)

            page.click("#exclude-marketing")
            assert "1 / 2" in page.locator("#selection-counter").inner_text()
            assert page.locator(".conversation-row.is-excluded").count() == 1
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=tmp_path / "03-filter-mobile.png", full_page=True)
            page.set_viewport_size({"width": 1440, "height": 1000})

            page.click("#to-report-button")
            page.locator("#step-3").wait_for(state="visible", timeout=30000)
            assert page.locator("#preview-messages").inner_text() == "3"
            assert page.locator("#preview-conversations").inner_text() == "1"
            page.fill("#report-name", "浏览器验收 · 筛选报告")
            page.fill("#output-path", str(output))
            for section in ("time", "relations", "content"):
                page.click(f'input[name="section"][value="{section}"] + .chapter-card')
            page.screenshot(path=tmp_path / "04-report-options.png", full_page=True)
            page.click("#generate-button")
            page.locator("#report-result").wait_for(state="visible", timeout=120000)
            assert output.is_file()

            with page.expect_popup() as popup_info:
                page.click("#open-report")
            report = popup_info.value
            report.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
            report.on("pageerror", lambda error: page_errors.append(str(error)))
            report.wait_for_load_state("load")
            report.wait_for_function("() => window.__weanalyseReport !== undefined", timeout=30000)
            assert report.evaluate("window.__weanalyseReport.errors") == []
            assert report.locator("#overview").count() == 1
            assert report.locator("#method").count() == 1
            assert report.locator("#time").count() == 0
            assert report.locator("#relations").count() == 0
            assert report.locator("#content").count() == 0
            assert "浏览器验收" in report.locator("h1").inner_text()
            report.wait_for_timeout(900)
            report.screenshot(path=tmp_path / "05-generated-report.png", full_page=False)
            browser.close()

        assert page_errors == []
        assert console_errors == []
        assert failed_requests == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(not _browser_available(), reason="system Chrome / Playwright not available")
def test_restored_workspace_can_confirm_preview_in_chrome(tmp_path: Path):
    from playwright.sync_api import sync_playwright

    source = _write_source(tmp_path / "saved-source")
    cache = tmp_path / "saved-workspace"
    saved = ImportWorkspace(state_dir=cache)
    imported = saved.inspect(source)
    saved.save_ui_state(imported["session_id"], {"selection": {"exclude_conversation_ids": ["deals@chatroom"]}})
    saved.close()

    server = create_server(port=0, quiet=True, state_dir=cache)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    errors = []

    def delayed(route):
        time.sleep(0.8)
        route.continue_()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/api/workspace", delayed)
            page.route("**/api/preview", delayed)
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")

            page.locator("#scan-progress").wait_for(state="visible")
            assert "正在恢复本机工作区" in page.locator("#scan-progress-title").inner_text()
            page.locator("#step-2").wait_for(state="visible", timeout=15000)
            assert page.locator("#stat-messages").inner_text() == "6"
            assert page.locator("#scan-progress").is_hidden()
            third_step = page.locator('.steps [data-go-step="3"]')
            assert third_step.is_enabled()
            assert page.locator("#preview-messages").inner_text() == "—"

            third_step.click()
            page.locator("#filter-progress").wait_for(state="visible")
            assert "无需重新扫描" in page.locator("#filter-progress-detail").inner_text()
            assert page.locator("#to-report-button").is_disabled()
            page.locator("#step-3").wait_for(state="visible", timeout=15000)
            assert page.locator("#preview-messages").inner_text() == "3"
            assert page.locator("#preview-conversations").inner_text() == "1"
            assert page.locator("#filter-progress").is_hidden()
            assert page.locator("#generate-button").is_enabled()
            assert errors == []
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
