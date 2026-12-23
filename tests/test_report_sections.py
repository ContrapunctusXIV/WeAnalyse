"""Tests for selective logical-section rendering in offline reports."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from weanalyse.report import (
    REPORT_SECTION_LABELS,
    REPORT_SECTIONS,
    render_report,
    write_report,
)

SAMPLE_PATH = Path(__file__).resolve().parent / "fixtures" / "sample_payload.json"


@pytest.fixture(scope="module")
def sample() -> dict:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def default_html(sample: dict) -> str:
    return render_report(sample)


def _markup_only(document: str) -> str:
    body = re.sub(r"<script\b[^>]*>.*?</script>", "", document, flags=re.S | re.I)
    return re.sub(r"<style\b[^>]*>.*?</style>", "", body, flags=re.S | re.I)


def _section_ids(document: str) -> list[str]:
    return re.findall(r'<section\b[^>]*\bid="([^"]+)"', _markup_only(document))


def _nav_hrefs(document: str) -> list[str]:
    match = re.search(r'<nav\b[^>]*>(.*?)</nav>', _markup_only(document), flags=re.S)
    assert match is not None
    return re.findall(r'href="([^"]+)"', match.group(1))


def test_public_section_constants_are_ordered_and_labelled():
    assert REPORT_SECTIONS == (
        "cover",
        "highlights",
        "overview",
        "time",
        "relations",
        "content",
        "method",
    )
    assert REPORT_SECTION_LABELS == {
        "cover": "封面",
        "highlights": "高光",
        "overview": "总览",
        "time": "时间",
        "relations": "关系",
        "content": "内容",
        "method": "方法",
    }


def test_default_and_explicit_all_sections_preserve_legacy_document(sample: dict, default_html: str):
    assert render_report(sample, sections=None) == default_html
    assert render_report(sample, sections=REPORT_SECTIONS) == default_html
    assert render_report(sample, sections=set(REPORT_SECTIONS)) == default_html
    assert _section_ids(default_html) == list(REPORT_SECTIONS)


@pytest.mark.parametrize(
    ("sections", "expected"),
    [
        (["cover"], ["cover"]),
        (["highlights"], ["highlights"]),
        (["overview"], ["overview"]),
        (["time"], ["time"]),
        (["relations"], ["relations"]),
        (["content"], ["content"]),
        (["method"], ["method"]),
        (["time", "cover", "relations"], ["cover", "time", "relations"]),
        ({"method", "overview"}, ["overview", "method"]),
        (("content", "highlights"), ["highlights", "content"]),
    ],
)
def test_arbitrary_section_combinations(sample: dict, sections, expected: list[str]):
    document = render_report(sample, sections=sections)
    markup = _markup_only(document)

    assert _section_ids(document) == expected
    assert _nav_hrefs(document) == [f"#{section}" for section in expected if section != "cover"]
    assert "%%" not in markup
    if "cover" not in expected:
        assert 'href="#cover"' not in markup
        assert "回到封面" not in markup


def test_selection_is_deduplicated_and_emitted_in_report_order(sample: dict):
    document = render_report(
        sample,
        sections=["content", "cover", "time", "cover", "overview", "time"],
    )

    assert _section_ids(document) == ["cover", "overview", "time", "content"]
    assert _nav_hrefs(document) == ["#overview", "#time", "#content"]


def test_navigation_removes_unselected_sections_and_method_body(sample: dict):
    document = render_report(sample, sections=["overview"])
    markup = _markup_only(document)

    assert _nav_hrefs(document) == ["#overview"]
    assert 'href="#highlights"' not in markup
    assert 'href="#method"' not in markup
    assert "统计高光" not in markup
    assert "统计口径与隐私边界" not in markup
    assert "口径说明" not in markup
    assert sample["warnings"][0] not in markup
    assert '<footer class="site-footer"' in markup


def test_cover_only_is_a_complete_document_without_broken_chapter_links(sample: dict):
    document = render_report(sample, sections=["cover"])
    markup = _markup_only(document)

    assert _section_ids(document) == ["cover"]
    assert _nav_hrefs(document) == []
    assert markup.count("<h1") == 1
    assert "cover__scroll" not in markup
    assert '<footer class="site-footer"' in markup
    assert "weanalyse-data" in document


@pytest.mark.parametrize(
    "sections",
    [
        "cover",
        b"cover",
        42,
        {"cover": True},
        iter(["cover"]),
        ["cover", 1],
    ],
)
def test_invalid_section_selection_types_raise_type_error(sample: dict, sections):
    with pytest.raises(TypeError, match="sections"):
        render_report(sample, sections=sections)


@pytest.mark.parametrize("sections", [["unknown"], ["cover", "unknown", "other"]])
def test_unknown_sections_raise_value_error(sample: dict, sections: list[str]):
    with pytest.raises(ValueError, match="未知报告章节"):
        render_report(sample, sections=sections)


@pytest.mark.parametrize("sections", [[], (), set()])
def test_empty_section_selection_raises_value_error(sample: dict, sections):
    with pytest.raises(ValueError, match="至少"):
        render_report(sample, sections=sections)


def test_write_report_forwards_sections(sample: dict, tmp_path: Path):
    out_path = tmp_path / "nested" / "selected.html"

    returned = write_report(sample, out_path, sections=("method", "cover", "method"))

    assert returned == out_path.resolve()
    document = out_path.read_text(encoding="utf-8")
    assert _section_ids(document) == ["cover", "method"]
    assert _nav_hrefs(document) == ["#method"]
    assert "统计口径与隐私边界" in _markup_only(document)
