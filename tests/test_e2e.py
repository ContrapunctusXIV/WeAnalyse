"""Independent end-to-end QA smoke tests for WeAnalyse 2.0 (docs/qa-report.md).

These tests are black-box: they invoke the CLI as a real subprocess in a clean
temporary working directory and inspect the produced HTML payload. They do not
rely on the other test modules or on their helpers.

Coverage:
* clean-directory `weanalyse demo --seed 2025` (26,180 messages / 7 highlights),
  payload invariants (total = sent + received + unknown, all = total + system,
  daily / monthly / hourly / weekday / hour_weekday sums and orientation);
* the four file-based sources (legacy-ios, wda-json, wechatmsg-csv, WIF):
  `inspect --json` isolation, inclusive `--from/--to` endpoints,
  `--anonymize`, `--save-json`, `export` -> `report` round-trip;
* CLI robustness: Chinese errors, exit codes, doctor, corrupt zip, empty dir;
* optional Playwright file:// smoke of the actual demo report (skipped when
  Playwright / system Chrome is unavailable);
* optional wechat4 smoke against the local WeChat 4.x database (skipped when
  `wechatauto` or the local data directory is unavailable; no test requires
  D:\\WeChatData to pass).
"""

from __future__ import annotations

import copy
import csv
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Asia/Shanghai")
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
WECHAT4_PATH = Path(os.environ.get("WEANALYSE_WECHAT4_PATH", r"D:\WeChatData\xwechat_files"))


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _run(*args: object, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    """Run `python -m weanalyse ...` as a real subprocess (UTF-8 decoded)."""
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    src = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = src + (os.pathsep + existing if existing else "")
    env.setdefault("PYTHONUTF8", "1")
    return subprocess.run(
        [sys.executable, "-m", "weanalyse", *[str(a) for a in args]],
        cwd=str(cwd or REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _ts(local: str) -> int:
    """Epoch seconds for an Asia/Shanghai wall-clock time."""
    return int(datetime.strptime(local, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp())


def _payload_from_html(html: str) -> dict:
    match = re.search(r'<script type="application/json" id="weanalyse-data">(.*?)</script>', html, re.S)
    assert match, "report payload script not found"
    return json.loads(match.group(1))


def _payload_of(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _assert_anonymized_time_equal(actual: dict, expected: dict) -> None:
    """Only the peak conversation label may change; every numeric time metric stays exact."""
    actual_time = copy.deepcopy(actual["time"])
    expected_time = copy.deepcopy(expected["time"])
    actual_peak = actual_time["conversation_sessions"]["most_active"]
    expected_peak = expected_time["conversation_sessions"]["most_active"]
    assert actual_peak["conversation"] != expected_peak["conversation"]
    actual_peak.pop("conversation")
    expected_peak.pop("conversation")
    assert actual_time == expected_time


def _browser_available() -> bool:
    if not CHROME.is_file():
        return False
    try:
        import playwright.sync_api  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _wechat4_ready() -> bool:
    if not WECHAT4_PATH.exists():
        return False
    try:
        import wechatauto  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


# ---------------------------------------------------------------------------
# fixture builders: deliberately tiny, synthetic, boundary-heavy
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def demo_run(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """Run `weanalyse demo --seed 2025` once in a clean temporary directory."""
    root = tmp_path_factory.mktemp("qa-e2e-demo")
    report = root / "demo.html"
    cp = _run("demo", "--out", root / "demo-data", "--report", report, "--seed", "2025", cwd=root)
    return {"root": root, "cp": cp, "report": report, "out": root / "demo-data"}


@pytest.fixture()
def wda_dir(tmp_path: Path) -> Path:
    """Two WDA conversations touching the 2025-01-01 / 2025-01-03 endpoints."""
    root = tmp_path / "wda"
    root.mkdir()
    friend = {
        "schemaVersion": 1,
        "conversation": {"username": "wxid_qa_friend", "displayName": "测试好友甲", "isGroup": False},
        "messages": [
            {"createTime": _ts("2024-12-31 23:59:59"), "isSent": True, "renderType": "text", "content": "跨年前一刻"},
            {"createTime": _ts("2025-01-01 00:00:00"), "isSent": True, "renderType": "text", "content": "元旦零点"},
            {"createTime": _ts("2025-01-01 12:00:00"), "isSent": False, "senderDisplayName": "测试好友甲",
             "renderType": "text", "content": "元旦中午"},
            {"createTime": _ts("2025-01-02 09:00:00"), "isSent": False, "senderDisplayName": "测试好友甲",
             "renderType": "text", "content": "中间"},
            {"createTime": _ts("2025-01-02 09:01:00"), "isSent": True, "renderType": "system",
             "content": "你撤回了一条消息"},
            {"createTime": _ts("2025-01-03 23:59:59"), "isSent": False, "senderDisplayName": "测试好友甲",
             "renderType": "text", "content": "末尾最后一秒"},
            {"createTime": _ts("2025-01-04 00:00:00"), "isSent": True, "renderType": "text", "content": "结束之后"},
        ],
    }
    group = {
        "schemaVersion": 1,
        "conversation": {"username": "9001@chatroom", "displayName": "测试群乙", "isGroup": True},
        "messages": [
            {"createTime": _ts("2025-01-01 00:00:00"), "isSent": False, "senderDisplayName": "群友丙",
             "renderType": "sticker", "content": "[捂脸]"},
            {"createTime": _ts("2025-01-02 10:00:00"), "isSent": False, "senderDisplayName": "群友丙",
             "renderType": "text", "content": "群里好"},
            {"createTime": _ts("2025-01-03 10:00:00"), "isSent": True, "renderType": "text", "content": "群主宣布"},
            {"createTime": _ts("2025-01-03 23:59:59"), "isSent": False, "senderDisplayName": "群友丙",
             "renderType": "text", "content": "群末尾"},
            {"createTime": _ts("2025-01-04 00:00:00"), "isSent": False, "senderDisplayName": "群友丙",
             "renderType": "text", "content": "界外群消息"},
        ],
    }
    (root / "friend.json").write_text(json.dumps(friend, ensure_ascii=False), encoding="utf-8")
    (root / "group.json").write_text(json.dumps(group, ensure_ascii=False), encoding="utf-8")
    return root


@pytest.fixture()
def csv_dir(tmp_path: Path) -> Path:
    """One old-column WeChatMsg CSV with boundary dates + a system message."""
    root = tmp_path / "csv"
    root.mkdir()
    header = ["localId", "TalkerId", "Type", "SubType", "IsSender", "CreateTime", "Status",
              "StrContent", "StrTime", "Remark", "NickName", "Sender"]
    rows = [
        ["1", "wxid_qa_csv", "1", "", "1", str(_ts("2025-01-01 00:00:00")), "2",
         "CSV零点", "2025-01-01 00:00:00", "测试好友丁", "丁丁", "我"],
        ["2", "wxid_qa_csv", "1", "", "0", str(_ts("2025-01-01 23:59:59")), "2",
         "CSV午夜", "2025-01-01 23:59:59", "测试好友丁", "丁丁", "测试好友丁"],
        ["3", "wxid_qa_csv", "1", "", "1", str(_ts("2025-01-03 23:59:59")), "2",
         "CSV末尾", "2025-01-03 23:59:59", "测试好友丁", "丁丁", "我"],
        ["4", "wxid_qa_csv", "1", "", "0", str(_ts("2025-01-04 00:00:00")), "2",
         "CSV界外", "2025-01-04 00:00:00", "测试好友丁", "丁丁", "测试好友丁"],
        ["5", "wxid_qa_csv", "3", "", "0", str(_ts("2025-01-02 12:00:00")), "2",
         "[图片]", "2025-01-02 12:00:00", "测试好友丁", "丁丁", "测试好友丁"],
        ["6", "wxid_qa_csv", "10000", "", "0", str(_ts("2025-01-02 12:01:00")), "2",
         "你撤回了一条消息", "2025-01-02 12:01:00", "测试好友丁", "丁丁", "系统"],
    ]
    with (root / "测试好友丁.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return root


LEGACY_DIR = REPO_ROOT / "examples" / "demo-ios"


# ---------------------------------------------------------------------------
# demo: clean-directory acceptance + payload invariants
# ---------------------------------------------------------------------------


def test_demo_clean_directory_seed_2025(demo_run: dict) -> None:
    cp = demo_run["cp"]
    assert cp.returncode == 0, cp.stderr[-1000:]
    assert demo_run["report"].is_file()
    assert sorted(p.name for p in demo_run["out"].iterdir()) == ["MM.sqlite", "WCDB_Contact.sqlite"]

    html = demo_run["report"].read_text(encoding="utf-8")
    payload = _payload_from_html(html)
    summary = payload["summary"]
    assert summary["total_messages"] == 26000
    assert summary["system_messages"] == 180
    assert summary["all_messages"] == 26180
    assert payload["meta"]["source"]["format"] == "legacy-ios"
    assert payload["meta"]["period"]["start"] == "2025-01-01"
    assert payload["meta"]["period"]["end"] == "2025-12-31"
    assert len(payload["highlights"]) == 7
    assert [h["id"] for h in payload["highlights"]] == [
        "peak-day", "golden-hour", "top-contact", "longest-chat-streak",
        "longest-streak", "top-word", "top-emoji",
    ]
    assert summary["conversations"] == 28 == summary["friends"] + summary["groups"] + summary["official"]
    assert 1_000_000 < len(html.encode("utf-8"))
    # "http" appears in the ECharts license text and SVG namespaces; what matters
    # is that no external resource is *loaded*.
    assert not re.search(r'(?:src|href)\s*=\s*["\']https?://', html, re.IGNORECASE)


def test_demo_payload_invariants(demo_run: dict) -> None:
    payload = _payload_from_html(demo_run["report"].read_text(encoding="utf-8"))
    s = payload["summary"]
    assert s["total_messages"] == s["sent"] + s["received"] + s["unknown_direction"]
    assert s["all_messages"] == s["total_messages"] + s["system_messages"]
    time = payload["time"]
    for bucket in ("daily", "monthly", "hourly", "weekday"):
        assert sum(row["total"] for row in time[bucket]) == s["total_messages"], bucket
    assert len(time["daily"]) == s["days"]
    assert s["active_days"] == sum(1 for row in time["daily"] if row["total"] > 0)

    hw = time["hour_weekday"]
    assert len(hw) == 7 and all(len(row) == 24 for row in hw)
    assert [sum(row) for row in hw] == [row["total"] for row in time["weekday"]]
    assert [sum(hw[w][h] for w in range(7)) for h in range(24)] == [row["total"] for row in time["hourly"]]

    contacts = payload["relations"]["top_contacts"]
    assert contacts and all(
        contacts[i]["messages"] >= contacts[i + 1]["messages"] for i in range(len(contacts) - 1)
    )
    assert all(row["share"] <= 1 for row in contacts)
    assert sum(c["messages"] for c in payload["conversations"]) == s["total_messages"]
    assert len(payload["conversations"]) == s["conversations"]
    assert sum(t["count"] for t in payload["content"]["types"]) == s["total_messages"]
    assert len(payload["methodology"]["notes"]) == 12
    assert sum(row["total"] for row in time["yearly"]) == s["total_messages"]
    assert sum(row["late_night_messages"] for row in time["yearly"]) == s["late_night_messages"]


def test_demo_anonymize_keeps_numbers_but_hides_names(demo_run: dict, tmp_path: Path) -> None:
    report = tmp_path / "demo-anon.html"
    saved = tmp_path / "demo-anon.json"
    cp = _run("report", demo_run["out"], "--anonymize", "--out", report,
              "--save-json", saved, "--quiet", timeout=180)
    assert cp.returncode == 0, cp.stderr[-1000:]
    anon = _payload_of(saved)
    base = _payload_from_html(demo_run["report"].read_text(encoding="utf-8"))
    assert anon["meta"]["anonymized"] is True
    # Anonymisation may change text-derived metrics (name replacement changes
    # text length/token counts) but every structural count must stay identical.
    text_derived = {"avg_text_length", "total_text_chars"}
    for key, value in base["summary"].items():
        if key not in text_derived:
            assert anon["summary"][key] == value, key
    _assert_anonymized_time_equal(anon, base)
    original_names = [c["name"] for c in base["relations"]["top_contacts"]]
    blob = json.dumps(anon, ensure_ascii=False)
    assert not [name for name in original_names if name and name in blob]
    assert _payload_from_html(report.read_text(encoding="utf-8")) == anon


# ---------------------------------------------------------------------------
# file sources: isolation, inclusive filters, anonymize, save-json, round-trip
# ---------------------------------------------------------------------------


def test_wda_json_inspect_range_anonymize_save_json(wda_dir: Path, tmp_path: Path) -> None:
    cp = _run("inspect", wda_dir, "--json")
    assert cp.returncode == 0, cp.stderr[-1000:]
    full = json.loads(cp.stdout)
    assert full["format"] == "wda-json"
    assert full["messages"] == 12
    assert full["conversations"] == 2
    assert (full["start"], full["end"]) == ("2024-12-31", "2025-01-04")

    cp = _run("inspect", wda_dir, "--json", "--from", "2025-01-01", "--to", "2025-01-03")
    assert cp.returncode == 0, cp.stderr[-1000:]
    ranged = json.loads(cp.stdout)
    assert ranged["messages"] == 9
    assert (ranged["start"], ranged["end"]) == ("2025-01-01", "2025-01-03")

    out = tmp_path / "wda.html"
    saved = tmp_path / "wda.json"
    cp = _run("report", wda_dir, "--from", "2025-01-01", "--to", "2025-01-03",
              "--out", out, "--save-json", saved, "--quiet")
    assert cp.returncode == 0, cp.stderr[-1000:]
    assert cp.stdout.strip() == ""
    payload = _payload_of(saved)
    s = payload["summary"]
    # 8 non-system (4 friend + 4 group) + 1 system = 9; sent 2, received 6.
    assert (s["total_messages"], s["sent"], s["received"], s["unknown_direction"],
            s["system_messages"], s["all_messages"], s["conversations"]) == (8, 2, 6, 0, 1, 9, 2)
    assert payload["meta"]["period"]["start"] == "2025-01-01"
    assert payload["meta"]["period"]["end"] == "2025-01-03"
    assert payload["meta"]["period"]["days"] == 3
    assert _payload_from_html(out.read_text(encoding="utf-8")) == payload

    # inclusive endpoints also visible via a one-day-shifted window (drops 01-01 only)
    cp = _run("inspect", wda_dir, "--json", "--from", "2025-01-02", "--to", "2025-01-03")
    shifted = json.loads(cp.stdout)
    assert shifted["messages"] == 6  # 5 in-range non-system + 1 system; 01-01 dropped

    anon_out = tmp_path / "wda-anon.html"
    anon_json = tmp_path / "wda-anon.json"
    cp = _run("report", wda_dir, "--from", "2025-01-01", "--to", "2025-01-03", "--anonymize",
              "--out", anon_out, "--save-json", anon_json, "--quiet")
    assert cp.returncode == 0, cp.stderr[-1000:]
    anon = _payload_of(anon_json)
    assert anon["meta"]["anonymized"] is True
    assert anon["summary"] == payload["summary"]
    _assert_anonymized_time_equal(anon, payload)
    assert [c["name"] for c in anon["relations"]["top_contacts"]] == ["好友 01"]
    assert [g["name"] for g in anon["relations"]["top_groups"]] == ["群聊 01"]
    blob = json.dumps(anon, ensure_ascii=False)
    html = anon_out.read_text(encoding="utf-8")
    for original in ("测试好友甲", "测试群乙", "群友丙"):
        assert original not in blob and original not in html


def test_wechatmsg_csv_inspect_range_and_wif_roundtrip(csv_dir: Path, tmp_path: Path) -> None:
    cp = _run("inspect", csv_dir, "--json")
    assert cp.returncode == 0, cp.stderr[-1000:]
    full = json.loads(cp.stdout)
    assert full["format"] == "wechatmsg-csv"
    assert full["messages"] == 6

    cp = _run("inspect", csv_dir, "--json", "--from", "2025-01-01", "--to", "2025-01-03")
    ranged = json.loads(cp.stdout)
    assert ranged["messages"] == 5
    assert (ranged["start"], ranged["end"]) == ("2025-01-01", "2025-01-03")

    out = tmp_path / "csv.html"
    saved = tmp_path / "csv.json"
    cp = _run("report", csv_dir, "--from", "2025-01-01", "--to", "2025-01-03",
              "--out", out, "--save-json", saved, "--quiet")
    assert cp.returncode == 0, cp.stderr[-1000:]
    payload = _payload_of(saved)
    s = payload["summary"]
    assert (s["total_messages"], s["sent"], s["received"], s["system_messages"]) == (4, 2, 2, 1)
    assert payload["meta"]["source"]["format"] == "wechatmsg-csv"
    # image + 3 text + 1 system message
    kinds = {t["kind"]: t["count"] for t in payload["content"]["types"]}
    assert kinds.get("text") == 3 and kinds.get("image") == 1

    wif = tmp_path / "wif-csv"
    cp = _run("export", csv_dir, "--from", "2025-01-01", "--to", "2025-01-03", "--out", wif)
    assert cp.returncode == 0, cp.stderr[-1000:]
    assert sorted(p.name for p in wif.iterdir()) == ["conversations.csv", "manifest.json", "messages.csv"]
    manifest = json.loads((wif / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "weanalyse-interchange" and manifest["count"] == 5
    cp = _run("inspect", wif, "--json")
    assert cp.returncode == 0 and json.loads(cp.stdout)["format"] == "weanalyse"
    cp = _run("report", wif, "--out", tmp_path / "wif-csv.html", "--save-json", tmp_path / "wif-csv.json", "--quiet")
    assert cp.returncode == 0, cp.stderr[-1000:]
    wif_payload = _payload_of(tmp_path / "wif-csv.json")
    assert wif_payload["summary"] == payload["summary"]
    assert wif_payload["time"] == payload["time"]
    assert wif_payload["meta"]["source"]["format"] == "weanalyse"


def test_legacy_ios_range_and_wif_roundtrip(tmp_path: Path) -> None:
    assert LEGACY_DIR.is_dir(), "examples/demo-ios fixture is missing"
    cp = _run("inspect", LEGACY_DIR, "--json")
    assert cp.returncode == 0, cp.stderr[-1000:]
    full = json.loads(cp.stdout)
    assert full["format"] == "legacy-ios" and full["messages"] == 26180 and full["conversations"] == 28

    cp = _run("inspect", LEGACY_DIR, "--json", "--from", "2025-03-01", "--to", "2025-03-07")
    ranged = json.loads(cp.stdout)
    assert ranged["messages"] == 415
    assert (ranged["start"], ranged["end"]) == ("2025-03-01", "2025-03-07")

    out = tmp_path / "legacy.html"
    saved = tmp_path / "legacy.json"
    cp = _run("report", LEGACY_DIR, "--from", "2025-03-01", "--to", "2025-03-07",
              "--out", out, "--save-json", saved, "--quiet")
    assert cp.returncode == 0, cp.stderr[-1000:]
    payload = _payload_of(saved)
    s = payload["summary"]
    assert (s["total_messages"], s["sent"], s["received"], s["system_messages"]) == (408, 157, 251, 7)
    assert payload["meta"]["period"]["days"] == 7

    wif = tmp_path / "wif-legacy"
    cp = _run("export", LEGACY_DIR, "--from", "2025-03-01", "--to", "2025-03-07", "--out", wif)
    assert cp.returncode == 0, cp.stderr[-1000:]
    cp = _run("report", wif, "--out", tmp_path / "wif-legacy.html",
              "--save-json", tmp_path / "wif-legacy.json", "--quiet")
    assert cp.returncode == 0, cp.stderr[-1000:]
    wif_payload = _payload_of(tmp_path / "wif-legacy.json")
    assert wif_payload["summary"] == payload["summary"]
    assert wif_payload["time"] == payload["time"]
    assert [c["name"] for c in wif_payload["relations"]["top_contacts"]] == [
        c["name"] for c in payload["relations"]["top_contacts"]
    ]


# ---------------------------------------------------------------------------
# CLI robustness (Chinese errors / exit codes)
# ---------------------------------------------------------------------------


def test_cli_error_paths_are_chinese_without_tracebacks(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    bad_zip = tmp_path / "bad.zip"
    bad_zip.write_bytes(b"PK\x03\x04 this is not a real zip")
    cases = [
        (["report", tmp_path / "does-not-exist"], 1),
        (["inspect", empty], 1),
        (["inspect", bad_zip], 1),
        (["report", LEGACY_DIR, "--from", "2025-13-40", "--out", tmp_path / "x.html"], 1),
        (["report", LEGACY_DIR, "--from", "2025-06-01", "--to", "2025-01-01",
          "--out", tmp_path / "x.html"], 1),
        (["report", LEGACY_DIR, "--from", "2030-01-01", "--to", "2030-01-02",
          "--out", tmp_path / "x.html"], 1),
        (["report", LEGACY_DIR, "--format", "nonsense"], 2),
        (["export", LEGACY_DIR], 2),
    ]
    for args, expected in cases:
        cp = _run(*args, timeout=120)
        combined = cp.stdout + cp.stderr
        assert cp.returncode == expected, (args, cp.returncode, combined[:400])
        assert "Traceback" not in combined, args
        assert "错误" in combined and any("\u4e00" <= ch <= "\u9fff" for ch in combined), args

    cp = _run("doctor")
    assert cp.returncode == 0
    assert "通过" in cp.stdout
    cp = _run("--version")
    assert cp.returncode == 0 and "2.1.0" in cp.stdout


# ---------------------------------------------------------------------------
# optional: browser smoke of the real demo report (Playwright + system Chrome)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _browser_available(), reason="Playwright / system Chrome not available")
def test_demo_report_offline_browser_smoke(demo_run: dict) -> None:
    from playwright.sync_api import sync_playwright

    report = demo_run["report"]
    assert report.is_file(), "demo report missing (demo command must run first)"
    url = report.resolve().as_uri()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROME), headless=True)
        for width, height in ((1440, 900), (390, 844)):
            console_errors: list[str] = []
            page_errors: list[str] = []
            requests: list[str] = []
            ctx = browser.new_context(viewport={"width": width, "height": height})
            page = ctx.new_page()
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("request", lambda r: requests.append(r.url))
            page.goto(url, wait_until="load")
            page.wait_for_function(
                "() => window.__weanalyseReport && document.querySelectorAll('[data-chart-ready]').length >= 5",
                timeout=25000,
            )
            page.wait_for_timeout(500)
            metrics = page.evaluate(
                """() => ({
                    charts: document.querySelectorAll('[data-chart-ready]').length,
                    reportErrors: (window.__weanalyseReport || {errors: []}).errors,
                    scrollWidth: document.documentElement.scrollWidth,
                    clientWidth: document.documentElement.clientWidth,
                    highlights: document.querySelectorAll('.highlight').length,
                })"""
            )
            assert metrics["charts"] >= 5, metrics
            assert metrics["reportErrors"] == []
            assert metrics["highlights"] == 7
            assert metrics["scrollWidth"] <= metrics["clientWidth"] + 1, (width, metrics)
            assert console_errors == [], (width, console_errors[:3])
            assert page_errors == [], (width, page_errors[:3])
            assert [u for u in requests if not u.startswith(("file:", "data:", "about:"))] == []
            ctx.close()
        browser.close()


# ---------------------------------------------------------------------------
# optional: real local WeChat 4.x window (skipped without data / dependency)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _wechat4_ready(), reason="wechatauto or local WeChat 4.x data not available")
def test_wechat4_local_window_smoke() -> None:
    """A narrow real window: verifies wechat4 detection and reading end-to-end."""
    cp = _run("inspect", WECHAT4_PATH, "--json", "--from", "2026-12-01", "--to", "2026-12-07", timeout=180)
    assert cp.returncode == 0, cp.stderr[-1000:]
    result = json.loads(cp.stdout)
    assert result["format"] == "wechat4"
    assert result["messages"] > 0
    assert result["start"] >= "2026-12-01" and result["end"] <= "2026-12-07"
    assert "2026-12-01" <= result["start"] <= result["end"] <= "2026-12-07"
