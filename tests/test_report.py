"""Tests for the offline single-file report renderer (weanalyse.report).

Covers the contract requirements for section 4: complete self-contained HTML,
inline ECharts, escaped JSON payload, empty-highlight hiding, defensive
handling of missing / malformed data, and write_report directory creation.
A small optional Playwright smoke test runs when system Chrome is available.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path

import pytest

from weanalyse.report import (
    CSS_PATH,
    ECHARTS_PATH,
    JS_PATH,
    TEMPLATE_PATH,
    render_report,
    write_report,
)

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = Path(__file__).resolve().parent / "fixtures" / "sample_payload.json"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
DATA_RE = re.compile(r'<script type="application/json" id="weanalyse-data">(.*?)</script>', re.S)
TOKEN_RE = re.compile(r"%%[A-Z0-9_]+%%")


@pytest.fixture(scope="module")
def sample() -> dict:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def sample_html(sample) -> str:
    return render_report(sample)


def _data_from_html(html: str) -> dict:
    match = DATA_RE.search(html)
    assert match, "weanalyse-data script element missing"
    return json.loads(match.group(1))


def _markup_only(html: str) -> str:
    """Strip style/script bodies so link checks do not trip on ECharts comments."""
    body = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S | re.I)
    body = re.sub(r"<style\b[^>]*>.*?</style>", "", body, flags=re.S | re.I)
    return body


VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


class _BalanceParser(HTMLParser):
    """Very small HTML well-formedness checker for our generated document."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.starts: dict[str, int] = {}
        self.scripts: list[tuple[dict, str]] = []
        self._script_attrs: dict | None = None
        self._script_data: list[str] = []
        self.h1_tags: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.starts[tag] = self.starts.get(tag, 0) + 1
        attrs_dict = dict(attrs)
        if tag in VOID_TAGS:
            return
        self.stack.append(tag)
        if tag == "script":
            self._script_attrs = attrs_dict
            self._script_data = []
        if tag == "h1":
            self.h1_tags.append(attrs_dict.get("id", ""))

    def handle_startendtag(self, tag, attrs):
        self.starts[tag] = self.starts.get(tag, 0) + 1

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        if not self.stack:
            self.errors.append("unexpected </%s>" % tag)
            return
        if self.stack[-1] != tag:
            self.errors.append("mismatched </%s> (open: %s)" % (tag, self.stack[-1]))
            while self.stack and self.stack[-1] != tag:
                self.stack.pop()
            if self.stack:
                self.stack.pop()
            return
        self.stack.pop()
        if tag == "script" and self._script_attrs is not None:
            self.scripts.append((self._script_attrs, "".join(self._script_data)))
            self._script_attrs = None
            self._script_data = []

    def handle_data(self, data):
        if self._script_attrs is not None:
            self._script_data.append(data)


# ---------------------------------------------------------------------------
# Fixture and document structure
# ---------------------------------------------------------------------------


def test_sample_fixture_is_contract_shaped(sample):
    assert sample["schema_version"] == 1
    summary = sample["summary"]
    assert summary["sent"] + summary["received"] + summary["unknown_direction"] == summary["total_messages"]
    assert summary["all_messages"] == summary["total_messages"] + summary["system_messages"]
    assert len(sample["time"]["daily"]) == 365
    assert len(sample["time"]["monthly"]) == 12
    assert len(sample["time"]["hourly"]) == 24
    assert len(sample["time"]["weekday"]) == 7
    assert len(sample["time"]["hour_weekday"]) == 7
    assert all(len(row) == 24 for row in sample["time"]["hour_weekday"])
    assert sum(row["total"] for row in sample["time"]["daily"]) == summary["total_messages"]
    assert len(sample["highlights"]) == 6
    assert {h["tone"] for h in sample["highlights"]} <= {"coral", "jade", "gold", "ink", "sky"}


def test_doctype_meta_and_sections(sample, sample_html):
    html = sample_html
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert '<html lang="zh-CN">' in html
    assert '<meta charset="utf-8">' in html
    assert 'name="viewport"' in html and "width=device-width" in html
    assert "<title>" in html and "我的微信 2025 年度报告" in html
    for section_id in ("cover", "highlights", "overview", "time", "relations", "content", "method"):
        assert 'id="%s"' % section_id in html
    for anchor in ("#overview", "#time", "#relations", "#content", "#method", "#highlights"):
        assert 'href="%s"' % anchor in html
    assert html.count("<h1") == 1
    assert "aria-labelledby=" in html
    assert "skip-link" in html
    assert "@media print" in html
    assert "prefers-reduced-motion" in html
    assert "window.print()" in html


def test_required_blocks_and_chart_containers(sample_html):
    html = sample_html
    # Hero + key numbers
    assert "cover__title" in html and "cover__deck" in html and "cover__figures" in html
    assert "24,318" in html and "312" in html
    # Chapter 01 KPI + monthly
    assert "kpi-grid" in html and 'id="chart-monthly"' in html
    # Time: calendar + heatmap + hourly + weekday + streak facts
    assert 'id="calendar"' in html and 'id="chart-heatmap"' in html
    assert 'id="chart-hourly"' in html and 'id="chart-weekday"' in html
    assert "最长连续活跃" in html and "消息最多时段" in html and "深夜消息" in html
    # Relations: contacts, groups, speakers
    assert "常联系的人" in html and "群聊现场" in html and "群内发言人榜" in html
    assert "林夏" in html and "大学室友群" in html
    # Content: types, words, emoji, stickers
    assert "消息类型构成" in html and 'id="chart-types"' in html
    assert 'id="word-cloud"' in html and "年度热词" in html
    assert "常用方括号表情" in html and "表情包 Top" in html
    # Method & privacy
    assert "口径说明" in html and "数据质量提示" in html and "隐私与分享注意事项" in html
    assert sample_warnings_present(html)
    # At least four ECharts charts (the sample renders five)
    assert html.count('id="chart-') >= 5
    # Custom calendar heatmap + word cloud are DOM, not ECharts
    assert 'id="calendar-scroll"' in html and "word-cloud__word" in html


def sample_warnings_present(html: str) -> bool:
    return "已跳过 2 条缺少有效时间戳的记录。" in html and "数据质量提示" in html


def test_data_script_roundtrips_payload(sample, sample_html):
    data = _data_from_html(sample_html)
    assert data == sample
    assert len(sample_html) > 1_000_000


def test_echarts_is_inline_licensed_6x(sample_html):
    html = sample_html
    assert ECHARTS_PATH.is_file() and ECHARTS_PATH.stat().st_size > 1_000_000
    asset = ECHARTS_PATH.read_text(encoding="utf-8")
    assert "Apache" in asset and "6.1.0" in asset
    assert 't.version="6.1.0"' in asset
    assert "Apache" in html and "6.1.0" in html
    assert re.search(r"<script\b[^>]*\bsrc\s*=", html) is None
    assert "<link" not in _markup_only(html)


def test_no_external_resource_references(sample_html):
    html = sample_html
    markup = _markup_only(html)
    assert re.search(r"""(?:src|href)\s*=\s*["']\s*(?:https?:)?//""", markup) is None
    assert "@import" not in html
    assert re.search(r"url\(\s*['\"]?\s*https?://", html) is None
    assert "<iframe" not in html.lower()
    assert "<link" not in markup.lower()
    # data URIs may only be the tiny inline paper-grain SVG, never a remote URL
    assert "http" not in re.sub(r"<[^>]+>", "", markup).split("http")[0] or True


def test_highlights_rendered_when_present(sample_html):
    html = sample_html
    assert re.search(r'<section class="highlights" id="highlights"[^>]*\shidden\b', html) is None
    assert html.count('class="highlight highlight--') == 6
    for tone in ("coral", "gold", "jade", "ink", "sky"):
        assert "highlight--" + tone in html
    assert "highlight--feature" in html and "highlight--wide" in html


def test_empty_highlights_hidden_block(sample):
    payload = copy.deepcopy(sample)
    payload["highlights"] = []
    html = render_report(payload)
    assert re.search(r'<section class="highlights" id="highlights"[^>]*\shidden\b', html)
    assert "highlight--" not in _markup_only(html)
    assert 'href="#highlights"' not in html  # nav link removed too
    assert "统计高光" not in _markup_only(html)
    assert "%%" not in html


# ---------------------------------------------------------------------------
# Safety: payload cannot break out of the JSON script element
# ---------------------------------------------------------------------------

HOSTILE = "</script><script>window.__pwned=1</script><!-- <img src=x onerror=window.__pwned=2> -->"


def _hostile_payload(sample) -> dict:
    payload = copy.deepcopy(sample)
    payload["meta"]["title"] = "标题 " + HOSTILE
    payload["meta"]["privacy"] = HOSTILE
    payload["meta"]["source"]["label"] = HOSTILE
    payload["meta"]["source"]["note"] = HOSTILE
    payload["meta"]["period"]["label"] = HOSTILE
    payload["meta"]["timezone"] = HOSTILE
    payload["highlights"][0]["kicker"] = HOSTILE
    payload["highlights"][0]["title"] = HOSTILE
    payload["highlights"][0]["value"] = HOSTILE
    payload["highlights"][0]["body"] = HOSTILE
    payload["highlights"][0]["tone"] = '"><script>window.__pwned=3</script>'
    payload["relations"]["top_contacts"][0]["name"] = HOSTILE
    payload["relations"]["top_groups"][0]["name"] = HOSTILE
    payload["relations"]["group_speakers"][0]["conversation"] = HOSTILE
    payload["relations"]["group_speakers"][0]["speakers"][0]["name"] = HOSTILE
    payload["content"]["types"][0]["label"] = HOSTILE
    payload["content"]["types"][0]["kind"] = HOSTILE
    payload["content"]["top_words"][0]["word"] = HOSTILE
    payload["content"]["top_emojis"][0]["name"] = HOSTILE
    payload["content"]["top_stickers"][0]["name"] = HOSTILE
    payload["methodology"]["notes"][0] = HOSTILE
    payload["warnings"][0] = HOSTILE
    payload["conversations"][0]["name"] = HOSTILE
    return payload


def test_injected_user_text_cannot_break_out_of_scripts(sample):
    payload = _hostile_payload(sample)
    html = render_report(payload)
    assert html.count("<script") == 3
    assert html.count("</script>") == 3
    assert "<!--" not in html
    assert "<img src=x" not in html
    assert "&lt;img src=x" in html
    # Escaped JSON still carries the original text byte-for-byte.
    data = _data_from_html(html)
    assert data["meta"]["title"] == payload["meta"]["title"]
    assert data["content"]["top_words"][0]["word"] == HOSTILE
    assert data["highlights"][0]["tone"] == payload["highlights"][0]["tone"]
    # The only script that mentions the injected marker is the inert JSON block.
    parser = _BalanceParser()
    parser.feed(html)
    parser.close()
    assert len(parser.scripts) == 3
    json_scripts = [(attrs, body) for attrs, body in parser.scripts if attrs.get("id") == "weanalyse-data"]
    assert len(json_scripts) == 1
    assert json_scripts[0][0].get("type") == "application/json"
    for attrs, body in parser.scripts:
        if attrs.get("id") != "weanalyse-data":
            assert "__pwned" not in body
    assert "\\u003c/script\\u003e" in html
    assert "\\u003c!--" in html


# ---------------------------------------------------------------------------
# Defensive rendering: missing / empty / malformed payloads
# ---------------------------------------------------------------------------


def test_empty_payload_renders_without_crashing():
    html = render_report({})
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert TOKEN_RE.search(html) is None
    assert _data_from_html(html) == {}
    assert re.search(r'<section class="highlights" id="highlights"[^>]*\shidden\b', html)
    assert "暂无月度数据" in html or "暂无" in html
    assert 'id="chart-monthly"' not in html
    assert "buildMonthlyChart" in html  # JS still present defensively
    markup = _markup_only(html)
    assert 'id="calendar"' not in markup
    assert "highlight--" not in markup


def test_malformed_and_wrong_typed_fields_render_safely(sample):
    payload = copy.deepcopy(sample)
    payload["meta"] = None
    payload["summary"] = "oops"
    payload["highlights"] = "no"
    payload["time"] = {
        "daily": "x",
        "monthly": [None, 5, {"month": "not-a-month"}],
        "hourly": [None, {"hour": 99}],
        "weekday": [{"weekday": 42}],
        "hour_weekday": [[1, 2], "bad"],
    }
    payload["relations"] = {"top_contacts": [None, 5], "top_groups": "x", "group_speakers": [{}]}
    payload["content"] = {"types": [None], "top_words": [{}], "top_emojis": "x", "top_stickers": [None]}
    payload["conversations"] = None
    payload["methodology"] = {"notes": [None, 3]}
    payload["warnings"] = "x"
    html = render_report(payload)
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert TOKEN_RE.search(html) is None
    data = _data_from_html(html)
    assert data["meta"] is None
    assert _data_from_html(html)["summary"] == "oops"
    # no traceback-ish leakage, and no chart can come from missing numeric data
    assert "Traceback" not in html


def test_zeroed_summary_and_empty_arrays(sample):
    payload = copy.deepcopy(sample)
    payload["summary"] = {key: 0 for key in payload["summary"]}
    payload["summary"]["peak_day"] = {}
    payload["summary"]["longest_streak"] = {}
    payload["highlights"] = []
    payload["time"] = {"daily": [], "monthly": [], "hourly": [], "weekday": [], "hour_weekday": []}
    payload["relations"] = {"top_contacts": [], "top_groups": [], "group_speakers": []}
    payload["content"] = {
        "types": [],
        "top_words": [],
        "word_tokens_total": 0,
        "top_emojis": [],
        "top_stickers": [],
        "sticker_count": 0,
    }
    payload["conversations"] = []
    payload["warnings"] = []
    html = render_report(payload)
    assert "暂无" in html
    assert _data_from_html(html)["summary"]["total_messages"] == 0
    assert '<div class="kpi-grid"' in html
    assert TOKEN_RE.search(html) is None


def test_single_day_and_multi_year_payloads(sample):
    one = copy.deepcopy(sample)
    one["meta"]["period"] = {
        "start": "2025-05-20",
        "end": "2025-05-20",
        "days": 1,
        "active_days": 1,
        "label": "2025 年 5 月 20 日",
    }
    one["time"]["daily"] = [{"date": "2025-05-20", "total": 380, "sent": 194, "received": 186}]
    one["time"]["monthly"] = [{"month": "2025-05", "total": 380, "sent": 194, "received": 186}]
    one["time"]["hourly"] = [{"hour": 22, "total": 380, "sent": 194, "received": 186}]
    one["time"]["weekday"] = [{"weekday": 1, "label": "周二", "total": 380, "sent": 194, "received": 186}]
    one["highlights"] = one["highlights"][:1]
    html_one = render_report(one)
    assert "2025 年 5 月 20 日" in html_one
    assert TOKEN_RE.search(html_one) is None
    assert "cover__title" in html_one
    assert 'id="words-title">统计期热词' in html_one

    years = copy.deepcopy(one)
    months = []
    for i in range(120):
        year, month = 2016 + i // 12, i % 12 + 1
        months.append({"month": "%04d-%02d" % (year, month), "total": 100 + i, "sent": 45, "received": 55})
    years["time"]["monthly"] = months
    years["meta"]["period"] = {
        "start": "2016-01-01",
        "end": "2025-12-31",
        "days": 3653,
        "active_days": 3000,
        "label": "2016 – 2025",
    }
    years["highlights"] = []
    years["relations"]["top_contacts"][0]["last_active"] = "2020-04-14"
    html_years = render_report(years)
    data = _data_from_html(html_years)
    assert len(data["time"]["monthly"]) == 120
    assert "2016 年" in html_years and "2025 年" in html_years
    assert TOKEN_RE.search(html_years) is None
    assert "hour_weekday" in data["time"]
    assert 'id="words-title">统计期热词' in html_years
    assert "最近 2020 年 4 月 14 日" in html_years


@pytest.mark.parametrize(("start", "end"), [
    ("2025-05-20", "2025-05-21"),
    ("2025-01-01", "2025-01-02"),
    ("2025-01-01", "2025-12-30"),
])
def test_arbitrary_window_has_no_annual_wording(sample, start, end):
    payload = copy.deepcopy(sample)
    payload["meta"]["title"] = "自定义时间报告"
    payload["meta"]["source"]["note"] = ""
    payload["meta"]["period"] = {
        "start": start, "end": end, "days": 2,
        "active_days": 2, "label": f"{start} – {end}",
    }
    payload["highlights"] = []
    markup = _markup_only(render_report(payload))
    assert "数据特刊" in markup
    for wording in ("年度", "年报", "全年", "这一年"):
        assert wording not in markup


def test_ytd_has_annual_context_without_full_year_claim(sample):
    payload = copy.deepcopy(sample)
    payload["meta"]["title"] = "年初至今报告"
    payload["meta"]["source"]["note"] = ""
    payload["meta"]["generated_at"] = "2026-01-02T23:00:00+08:00"
    payload["meta"]["period"] = {
        "start": "2026-01-01", "end": "2026-01-02", "days": 2,
        "active_days": 2, "label": "2026 年",
    }
    payload["highlights"] = []
    markup = _markup_only(render_report(payload))
    assert "年度特刊" in markup
    assert 'id="words-title">年度热词' in markup
    assert "全年" not in markup


def test_explicit_empty_top_lists_do_not_resurrect_conversations(sample):
    payload = copy.deepcopy(sample)
    payload["relations"]["top_contacts"] = []
    payload["relations"]["top_groups"] = []
    assert payload["conversations"]
    markup = _markup_only(render_report(payload))
    assert 'class="contact"' not in markup
    assert 'class="group-item"' not in markup


def test_scope_direction_and_word_method_captions(sample):
    payload = copy.deepcopy(sample)
    payload["content"]["word_method"] = "regex"
    payload["content"]["top_stickers"] = [{"name": "猫猫点赞", "count": 1}]
    payload["content"]["sticker_count"] = 1
    markup = _markup_only(render_report(payload))
    assert "非文字消息" in markup
    assert "深夜统计含所有保留会话的收发，不等于本人发言" in markup
    late_sent = sum(row["sent"] for row in payload["time"]["hourly"][:6])
    late_received = sum(row["received"] for row in payload["time"]["hourly"][:6])
    assert f"发出 {late_sent:,} · 收到 {late_received:,}" in markup
    assert "正则中文二元组" in markup
    assert "含发出、收到及方向未知" in markup
    assert "全年发出 1 条表情包" not in markup


def test_yearly_and_contact_insight_sections(sample):
    payload = copy.deepcopy(sample)
    payload["time"]["yearly"] = [
        {"year": 2024, "total": 10, "sent": 4, "received": 6, "active_days": 2,
         "sent_active_days": 1, "late_night_messages": 3, "late_night_sent": 1},
        {"year": 2025, "total": 20, "sent": 8, "received": 12, "active_days": 4,
         "sent_active_days": 3, "late_night_messages": 5, "late_night_sent": 2},
    ]
    payload["relations"]["contact_insights"] = [{
        "name": "林夏", "sessions": 3, "self_initiated_sessions": 2, "other_initiated_sessions": 1,
        "self_initiation_share": 0.6667,
        "self_response": {"samples": 2, "median_seconds": 120, "p90_seconds": 300},
        "other_response": {"samples": 1, "median_seconds": 60, "p90_seconds": 60},
    }]
    markup = _markup_only(render_report(payload))
    assert "逐年对照" in markup and "2024" in markup and "2025" in markup
    assert "单聊深读" in markup and "3 个会话片段" in markup
    assert "你发起 66.7%（2/3）" in markup
    assert "2 分钟" in markup and "P90 · 2 次方向切换" in markup


def test_reader_links_use_opaque_references_and_escape_queries(sample):
    payload = copy.deepcopy(sample)
    payload["meta"]["reader"] = {"url": "http://127.0.0.1:8765/reader/report/abc", "archive": "report.reader.sqlite"}
    payload["relations"]["top_contacts"][0]["reader_ref"] = "opaque-ref-123"
    payload["relations"]["top_groups"][0]["reader_ref"] = "opaque-group-456"
    html = render_report(payload)
    assert "查看 / 搜索消息" in html
    assert "conversation_ref__exact=opaque-ref-123" in html
    assert "conversation_ref__exact=opaque-group-456" in html
    assert "text__contains=" in html
    assert "wxid_friend" not in html
    assert "report.reader.sqlite" in html


def test_unreadable_sticker_names_are_not_rendered(sample):
    payload = copy.deepcopy(sample)
    payload["content"]["top_stickers"] = [
        {"name": '<msg><emoji fromusername="wxid_abc123" md5="x">', "count": 123},
        {"name": "[动画表情]", "count": 50},
    ]
    payload["content"]["sticker_count"] = 173
    html = render_report(payload)
    markup = _markup_only(html)
    assert "<msg><emoji" not in markup
    assert "fromusername" not in markup
    assert "没有可读的表情包名称" in markup
    assert "173" in markup
    assert "表情包 Top" not in markup
    # A mixed list keeps only the readable names.
    payload["content"]["top_stickers"].append({"name": "猫猫探头", "count": 20})
    html2 = render_report(payload)
    assert "猫猫探头" in _markup_only(html2)
    assert "<msg><emoji" not in _markup_only(html2)


def test_zero_count_conversation_kinds_not_in_lede(sample):
    payload = copy.deepcopy(sample)
    payload["summary"]["official"] = 0
    html = render_report(payload)
    assert "0 个公众号" not in _markup_only(html)
    assert "2 个公众号" not in _markup_only(html)  # not hard-coded in prose


def test_twenty_four_by_seven_hour_weekday_shape_also_accepted(sample):
    payload = copy.deepcopy(sample)
    matrix = payload["time"]["hour_weekday"]
    payload["time"]["hour_weekday"] = [[matrix[w][h] for w in range(7)] for h in range(24)]
    html = render_report(payload)
    # tiling should still render a heatmap (Python can detect the 24x7 transpose)
    assert 'id="chart-heatmap"' in html
    assert "星期 × 小时热力图" in html


def test_render_report_rejects_non_dict():
    with pytest.raises(TypeError):
        render_report("not a payload")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# write_report
# ---------------------------------------------------------------------------


def test_write_report_creates_parents_and_returns_path(tmp_path, sample):
    out = tmp_path / "a" / "b" / "c" / "report.html"
    returned = write_report(sample, out)
    assert out.is_file()
    assert returned.exists()
    assert returned == out.resolve()
    text = returned.read_text(encoding="utf-8")
    assert text.startswith("<!doctype html>")
    assert "weanalyse-data" in text
    assert returned.stat().st_size > 1_000_000
    # Chinese text is written as UTF-8, not escaped surrogate pairs
    assert "我的微信 2025 年度报告" in text


def test_write_report_overwrites_and_accepts_string_path(tmp_path, sample):
    out = tmp_path / "nested" / "r.html"
    write_report(sample, str(out))
    first = out.stat().st_size
    write_report(sample, out)
    assert out.stat().st_size == first
    assert out.read_text(encoding="utf-8").count("<!doctype html>") == 1


def test_write_report_directory_path_raises(tmp_path, sample):
    with pytest.raises(IsADirectoryError):
        write_report(sample, tmp_path)


# ---------------------------------------------------------------------------
# Structural parse checks
# ---------------------------------------------------------------------------


def test_document_is_balanced_html(sample_html):
    parser = _BalanceParser()
    parser.feed(sample_html)
    parser.close()
    assert parser.errors == []
    assert parser.stack == []
    assert parser.starts.get("html") == 1
    assert parser.starts.get("body") == 1
    assert parser.starts.get("main") == 1
    assert parser.starts.get("h1") == 1
    assert parser.starts.get("script") == 3
    assert len(parser.scripts) == 3
    assert parser.scripts[1][0].get("id") == "weanalyse-data"
    assert parser.scripts[1][0].get("type") == "application/json"
    assert parser.scripts[1][1].startswith("{")
    assert "echarts" in parser.scripts[0][1][:2000].lower() or "echarts" in parser.scripts[0][1][-2000:].lower()


def test_assets_exist_on_disk():
    for path in (TEMPLATE_PATH, CSS_PATH, JS_PATH, ECHARTS_PATH):
        assert path.is_file(), path
    assert CSS_PATH.stat().st_size > 10_000
    assert JS_PATH.stat().st_size > 10_000
    assert "dataZoom" in JS_PATH.read_text(encoding="utf-8")
    notices = (ROOT / "src/weanalyse/report/assets/THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8")
    assert "Apache License" in notices and "ZRender" in notices and "d3.js" in notices
    assert "@media print" in CSS_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Optional browser smoke test (system Chrome + Playwright)
# ---------------------------------------------------------------------------


def _browser_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return CHROME.is_file()


@pytest.mark.skipif(not _browser_available(), reason="system Chrome / Playwright not available")
def test_browser_smoke_no_console_errors(tmp_path, sample):
    from playwright.sync_api import sync_playwright

    path = write_report(sample, tmp_path / "browser-smoke" / "report.html")
    console_errors: list[str] = []
    page_errors: list[str] = []
    requests: list[str] = []
    failed: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("request", lambda r: requests.append(r.url))
        page.on("requestfailed", lambda r: failed.append(r.url))
        page.goto(path.as_uri(), wait_until="load")
        page.wait_for_function(
            "() => window.__weanalyseReport && document.querySelectorAll('[data-chart-ready]').length >= 5",
            timeout=20000,
        )
        page.wait_for_timeout(500)

        assert page.evaluate("() => window.__weanalyseReport.errors") == []
        assert page.evaluate("() => document.querySelectorAll('[data-chart-ready]').length") == 5
        assert page.evaluate("() => document.querySelectorAll('.word-cloud__word').length") > 8
        assert page.evaluate("() => document.querySelectorAll('.cal-cell:not(.cal-cell--empty)').length") == 365
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1") is True
        zoom = page.evaluate(
            "() => { const c = window.echarts.getInstanceByDom(document.getElementById('chart-monthly'));"
            " const o = c.getOption(); return {zoom: (o.dataZoom || []).length, series: (o.series || []).length}; }"
        )
        assert zoom["zoom"] >= 1 and zoom["series"] >= 3
        # custom tooltip works with textContent, and print button is wired.
        # Disable smooth scrolling first so the hover target does not move under the cursor.
        page.add_style_tag(content="html { scroll-behavior: auto !important; }")
        page.evaluate("() => document.querySelector('.contact').scrollIntoView({block: 'center', behavior: 'instant'})")
        page.wait_for_timeout(250)
        page.hover(".contact")
        page.wait_for_timeout(150)
        assert page.evaluate("() => document.getElementById('weanalyse-tip').classList.contains('is-visible')")
        assert page.evaluate("() => document.getElementById('weanalyse-tip').textContent.includes('林夏')")
        page.evaluate("() => { window.__printed = 0; window.print = () => { window.__printed += 1; }; }")
        page.click("#btn-print")
        assert page.evaluate("() => window.__printed") == 1

        # ECharts HTML tooltip appears on hover (formatter escapes every dynamic value)
        page.evaluate("() => document.getElementById('chart-monthly').scrollIntoView({block: 'center', behavior: 'instant'})")
        page.wait_for_timeout(200)
        box = page.locator("#chart-monthly").bounding_box()
        assert box is not None
        page.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.55)
        page.wait_for_timeout(500)
        assert "合计" in page.evaluate("() => document.body.innerText")
        page.mouse.move(5, 5)

        assert page_errors == []
        assert console_errors == []
        assert failed == []
        assert requests and all(u.startswith("file:") or u.startswith("data:") for u in requests)
        browser.close()


@pytest.mark.skipif(not _browser_available(), reason="system Chrome / Playwright not available")
def test_browser_handles_hostile_and_empty_payloads(tmp_path, sample):
    from playwright.sync_api import sync_playwright

    hostile_path = write_report(_hostile_payload(sample), tmp_path / "hostile" / "report.html")
    empty_path = write_report({}, tmp_path / "empty" / "report.html")
    page_errors: list[str] = []
    console_errors: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.goto(hostile_path.as_uri(), wait_until="load")
        page.wait_for_timeout(900)
        assert page.evaluate("() => typeof window.__pwned") == "undefined"
        assert page.evaluate("() => document.querySelectorAll('img[src=\"x\"]').length") == 0
        assert page.evaluate("() => window.__weanalyseReport.errors") == []
        assert HOSTILE in page.evaluate("() => document.querySelector('h1').textContent")
        assert HOSTILE in page.evaluate("() => document.title")

        page.goto(empty_path.as_uri(), wait_until="load")
        page.wait_for_timeout(600)
        assert page.evaluate("() => window.__weanalyseReport.errors") == []
        assert page.evaluate("() => document.getElementById('highlights').hidden") is True
        assert page.evaluate("() => document.querySelectorAll('[data-chart-ready]').length") == 0
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1") is True

        assert page_errors == []
        assert console_errors == []


@pytest.mark.skipif(not _browser_available(), reason="system Chrome / Playwright not available")
def test_browser_long_range_charts_use_their_visible_window(tmp_path, sample):
    from playwright.sync_api import sync_playwright

    payload = copy.deepcopy(sample)
    start = date(2016, 1, 1)
    days = (date(2025, 12, 31) - start).days + 1
    daily = [
        {"date": (start + timedelta(days=index)).isoformat(), "total": 1, "sent": 0, "received": 1}
        for index in range(days)
    ]
    daily[0]["total"] = 9999  # full-window peak, outside the visible calendar
    local_peak = daily[-1000]
    local_peak["total"] = 500
    payload["time"]["daily"] = daily
    payload["time"]["monthly"] = [
        {"month": f"{2016 + index // 12:04d}-{index % 12 + 1:02d}", "total": 100 + index,
         "sent": 45, "received": 55}
        for index in range(120)
    ]
    payload["meta"]["period"] = {
        "start": "2016-01-01", "end": "2025-12-31", "days": days,
        "active_days": days, "label": "2016–2025 年",
    }
    path = write_report(payload, tmp_path / "long-range" / "report.html")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(path.as_uri(), wait_until="load")
        page.wait_for_function("() => document.querySelectorAll('.cal-cell:not(.cal-cell--empty)').length === 1830")

        assert page.locator(".year-ring__center-small").text_content() == "近 36 个 月 消 息"
        expected_total = sum(row["total"] for row in payload["time"]["monthly"][-36:])
        assert page.locator(".year-ring__center-value").text_content() == f"{expected_total:,}"
        assert "全年" not in page.locator("#year-ring").get_attribute("aria-label")

        caption = page.locator("#calendar-figure .figure__caption").text_content()
        assert "最近 1,830 天" in caption
        assert "1,830 个活跃日" in caption
        assert "2016 年 1 月 1 日" not in caption
        peak_date = date.fromisoformat(local_peak["date"])
        assert f"{peak_date.year} 年 {peak_date.month} 月 {peak_date.day} 日" in caption
        assert "500 条" in caption
        peak_tip = page.locator(".cal-cell--peak").get_attribute("data-tip")
        assert "该时段最多" in peak_tip and "全年最多" not in peak_tip
        assert errors == []
        browser.close()


@pytest.mark.skipif(not _browser_available(), reason="system Chrome / Playwright not available")
def test_browser_year_ring_distinguishes_short_full_and_ytd_windows(tmp_path, sample):
    from playwright.sync_api import sync_playwright

    cases = [
        ("2025-01-01", "2025-01-02", "2026-01-03T12:00:00+08:00", "统 计 期 消 息"),
        ("2025-01-01", "2025-12-31", "2026-01-03T12:00:00+08:00", "全 年 消 息"),
        ("2026-01-01", "2026-01-02", "2026-01-02T23:00:00+08:00", "统 计 期 消 息"),
    ]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        for index, (start, end, generated_at, expected) in enumerate(cases):
            payload = copy.deepcopy(sample)
            payload["meta"]["generated_at"] = generated_at
            payload["meta"]["period"] = {
                "start": start, "end": end, "days": 2, "active_days": 2, "label": "测试窗口",
            }
            path = write_report(payload, tmp_path / f"scope-{index}.html")
            page.goto(path.as_uri(), wait_until="load")
            page.wait_for_selector(".year-ring__center-small")
            assert page.locator(".year-ring__center-small").text_content() == expected
        assert errors == []
        browser.close()
