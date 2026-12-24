"""Tests for the WeAnalyse analytics engine (CONTRACT section 3).

Small hand-written datasets with explicit Asia/Shanghai timestamps make every
number assertable exactly.  Synthetic data only: no real chats are used.
"""
from __future__ import annotations

import copy
import json
import math
import time
from datetime import datetime
from datetime import timezone as dt_timezone
from zoneinfo import ZoneInfo

import pytest

from weanalyse import text as text_module
from weanalyse.analytics import AnalyticsError, analyze
from weanalyse.anonymize import anonymize_dataset
from weanalyse.models import (
    HIGHLIGHT_TONES,
    MESSAGE_KIND_LABELS,
    Dataset,
    Message,
    SourceInfo,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
GENERATED_AT = "2026-12-23T15:00:00+08:00"
BASELINE_WARNING = "源警告：示例"

TEST_SOURCE = SourceInfo(
    format="weanalyse",
    path="inline-test",
    label="WeAnalyse 交换格式",
    note="测试用小样本",
)

F1 = ("f1", "林夏", "friend")
G1 = ("g1", "大学室友群", "group")
O1 = ("o1", "夜读公众号", "official")
F2 = ("f2", "阿泽", "friend")
U1 = ("u1", "旧同学", "unknown")


def at(year: int, month: int, day: int, hour: int = 12, minute: int = 0, second: int = 0) -> int:
    """Unix timestamp for a wall-clock time in Asia/Shanghai."""
    return int(datetime(year, month, day, hour, minute, second, tzinfo=SHANGHAI).timestamp())


def utc_at(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=dt_timezone.utc).timestamp())


def msg(ts: int, conv: tuple[str, str, str], is_self, sender: str, kind: str = "text", text: str = "") -> Message:
    cid, name, ckind = conv
    return Message(
        timestamp=ts,
        conversation_id=cid,
        conversation_name=name,
        conversation_kind=ckind,
        is_self=is_self,
        sender=sender,
        kind=kind,
        text=text,
    )


def make_dataset(messages, warnings=None) -> Dataset:
    return Dataset(messages=list(messages), source=TEST_SOURCE, warnings=list(warnings or []))


def baseline_messages() -> list[Message]:
    """24 messages / 6 active days / 8-day window (2025-01-06..2025-01-13)."""
    return [
        msg(at(2025, 1, 6, 9, 15), F1, True, "我", text="早安，今天也要加油呀"),
        msg(at(2025, 1, 6, 9, 16), F1, False, "林夏", text="哈哈哈哈[捂脸]"),
        msg(at(2025, 1, 6, 20, 0), F1, True, "我", text="晚上一起吃饭吗"),
        msg(at(2025, 1, 6, 21, 30), F1, None, "系统", "system", "你撤回了一条消息"),
        msg(at(2025, 1, 7, 0, 30), F1, False, "林夏", text="还没睡吗"),
        msg(at(2025, 1, 7, 1, 15), G1, True, "我", text="谁还没睡"),
        msg(at(2025, 1, 7, 8, 0), G1, False, "陈晨", text="早八人报道"),
        msg(at(2025, 1, 7, 8, 5), G1, False, "周舟", text="今天几点上课"),
        msg(at(2025, 1, 8, 12, 0), G1, False, "陈晨", text="八点半[强]"),
        msg(at(2025, 1, 8, 12, 5), G1, True, "我", text="收到，马上到"),
        msg(at(2025, 1, 8, 13, 0), U1, None, "未知", text="这是谁的消息"),
        msg(at(2025, 1, 10, 9, 0), F2, False, "阿泽", text="周末打球吗"),
        msg(at(2025, 1, 10, 9, 5), F2, True, "我", text="好啊，周末见"),
        msg(at(2025, 1, 10, 10, 0), G1, False, "陈晨", text="打球叫我"),
        msg(at(2025, 1, 10, 10, 1), G1, False, "何一", text="我也去"),
        msg(at(2025, 1, 10, 10, 2), G1, False, "周舟", text="带我一个"),
        msg(at(2025, 1, 10, 18, 0), O1, False, "夜读公众号", "link", "一篇好文章"),
        msg(at(2025, 1, 11, 15, 0), G1, False, "何一", text="哈哈哈哈[捂脸]"),
        msg(at(2025, 1, 11, 15, 5), G1, True, "我", text="哈哈哈哈[捂脸]"),
        msg(at(2025, 1, 11, 21, 0), F1, False, "林夏", "sticker", "猫猫点赞"),
        msg(at(2025, 1, 12, 10, 0), F1, True, "我", text="谢谢你的表情"),
        msg(at(2025, 1, 12, 10, 5), F1, False, "林夏", "image", ""),
        msg(at(2025, 1, 12, 10, 6), F1, False, "林夏", "voice", ""),
        msg(at(2025, 1, 13, 9, 0), F1, None, "系统", "system", "你撤回了一条消息"),
    ]


def baseline_dataset() -> Dataset:
    messages = baseline_messages()
    assert len(messages) == 24
    return make_dataset(messages, [BASELINE_WARNING])


@pytest.fixture(scope="module")
def payload() -> dict:
    return analyze(baseline_dataset(), generated_at=GENERATED_AT, title="测试年度报告")


def test_baseline_summary_exact(payload):
    assert payload["summary"] == {
        "total_messages": 22,
        "sent": 7,
        "received": 14,
        "unknown_direction": 1,
        "sent_ratio": 0.3182,
        "system_messages": 2,
        "all_messages": 24,
        "active_days": 6,
        "sent_active_days": 6,
        "received_active_days": 6,
        "days": 8,
        "active_days_ratio": 0.75,
        "conversations": 5,
        "friends": 2,
        "groups": 1,
        "official": 1,
        "unknown_conversations": 1,
        "avg_per_day": 2.75,
        "avg_per_active_day": 3.6667,
        "text_messages": 18,
        "avg_text_length": 5.8889,
        "total_text_chars": 106,
        "media_messages": 4,
        "media_ratio": 0.1818,
        "late_night_messages": 2,
        "late_night_sent": 1,
        "late_night_received": 1,
        "late_night_unknown": 0,
        "late_night_ratio": 0.0909,
        "busiest_hour": 10,
        "busiest_weekday": 4,
        "busiest_weekday_label": "周五",
        "peak_day": {"date": "2025-01-10", "count": 6},
        "longest_streak": {"start": "2025-01-06", "end": "2025-01-08", "days": 3},
    }


def test_baseline_meta(payload):
    assert payload["schema_version"] == 1
    meta = payload["meta"]
    assert meta["title"] == "测试年度报告"
    assert meta["generator"] == "WeAnalyse 2.1.0"
    assert meta["generated_at"] == GENERATED_AT
    assert meta["timezone"] == "Asia/Shanghai"
    assert meta["source"] == {
        "format": "weanalyse",
        "label": "WeAnalyse 交换格式",
        "note": "测试用小样本",
    }
    assert meta["period"] == {
        "start": "2025-01-06",
        "end": "2025-01-13",
        "days": 8,
        "active_days": 6,
        "label": "2025 年",
    }
    assert meta["anonymized"] is False
    assert "本地" in meta["privacy"]


def test_baseline_daily_zero_filled(payload):
    daily = payload["time"]["daily"]
    assert [item["date"] for item in daily] == [
        "2025-01-06",
        "2025-01-07",
        "2025-01-08",
        "2025-01-09",
        "2025-01-10",
        "2025-01-11",
        "2025-01-12",
        "2025-01-13",
    ]
    assert [item["total"] for item in daily] == [3, 4, 3, 0, 6, 3, 3, 0]
    assert [item["sent"] for item in daily] == [2, 1, 1, 0, 1, 1, 1, 0]
    assert [item["received"] for item in daily] == [1, 3, 1, 0, 5, 2, 2, 0]
    # 01-13 only contains a system message: it stays inside the window but is not active.
    assert daily[-1] == {"date": "2025-01-13", "total": 0, "sent": 0, "received": 0}


def test_baseline_hourly_exact(payload):
    hourly = payload["time"]["hourly"]
    assert [item["hour"] for item in hourly] == list(range(24))
    expected = {
        0: (1, 0, 1),
        1: (1, 1, 0),
        8: (2, 0, 2),
        9: (4, 2, 2),
        10: (6, 1, 5),
        12: (2, 1, 1),
        13: (1, 0, 0),
        15: (2, 1, 1),
        18: (1, 0, 1),
        20: (1, 1, 0),
        21: (1, 0, 1),
    }
    for item in hourly:
        assert (item["total"], item["sent"], item["received"]) == expected.get(item["hour"], (0, 0, 0))


def test_baseline_weekday_exact(payload):
    weekday = payload["time"]["weekday"]
    assert [item["weekday"] for item in weekday] == list(range(7))
    assert [item["label"] for item in weekday] == ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    assert [item["total"] for item in weekday] == [3, 4, 3, 0, 6, 3, 3]
    assert [item["sent"] for item in weekday] == [2, 1, 1, 0, 1, 1, 1]
    assert [item["received"] for item in weekday] == [1, 3, 1, 0, 5, 2, 2]


def test_baseline_hour_weekday_matrix_is_7_by_24(payload):
    matrix = payload["time"]["hour_weekday"]
    assert len(matrix) == 7
    assert all(len(row) == 24 for row in matrix)
    # Outer index is weekday (0 = Monday), inner index is hour (0..23).
    assert matrix[0][9] == 2  # Monday 09:00
    assert matrix[1][0] == 1  # Tuesday 00:30 (late night)
    assert matrix[4][10] == 3  # Friday 10:00
    assert matrix[6][10] == 3  # Sunday 10:00
    assert matrix[3] == [0] * 24  # Thursday has no messages
    for index in range(7):
        assert sum(matrix[index]) == payload["time"]["weekday"][index]["total"]
    for hour in range(24):
        assert sum(matrix[index][hour] for index in range(7)) == payload["time"]["hourly"][hour]["total"]


def test_baseline_monthly_exact(payload):
    assert payload["time"]["monthly"] == [{"month": "2025-01", "total": 22, "sent": 7, "received": 14}]


def test_baseline_relations_exact(payload):
    relations = payload["relations"]
    assert relations["top_contacts"] == [
        {
            "name": "林夏",
            "messages": 8,
            "sent": 3,
            "received": 5,
            "share": 0.3636,
            "active_days": 4,
            "last_active": "2025-01-12",
        },
        {
            "name": "阿泽",
            "messages": 2,
            "sent": 1,
            "received": 1,
            "share": 0.0909,
            "active_days": 1,
            "last_active": "2025-01-10",
        },
    ]
    assert relations["top_groups"] == [
        {
            "name": "大学室友群",
            "messages": 10,
            "sent": 3,
            "received": 7,
            "share": 0.4545,
            "active_days": 4,
            "last_active": "2025-01-11",
            "participants": 4,
            "self_share": 0.3,
            "top_speakers_count": 4,
            "top_speakers_share": 1.0,
        }
    ]
    assert relations["group_speakers"] == [
        {
            "conversation": "大学室友群",
            "total": 10,
            "speakers": [
                {"name": "我", "messages": 3, "share": 0.3},
                {"name": "陈晨", "messages": 3, "share": 0.3},
                {"name": "何一", "messages": 2, "share": 0.2},
                {"name": "周舟", "messages": 2, "share": 0.2},
            ],
        }
    ]
    # top_contacts only take friends while friends exist (unknown is excluded).
    assert "旧同学" not in [item["name"] for item in relations["top_contacts"]]


def test_baseline_conversations_full_list(payload):
    assert payload["conversations"] == [
        {
            "name": "大学室友群",
            "kind": "group",
            "messages": 10,
            "sent": 3,
            "received": 7,
            "share": 0.4545,
            "active_days": 4,
            "last_active": "2025-01-11",
        },
        {
            "name": "林夏",
            "kind": "friend",
            "messages": 8,
            "sent": 3,
            "received": 5,
            "share": 0.3636,
            "active_days": 4,
            "last_active": "2025-01-12",
        },
        {
            "name": "阿泽",
            "kind": "friend",
            "messages": 2,
            "sent": 1,
            "received": 1,
            "share": 0.0909,
            "active_days": 1,
            "last_active": "2025-01-10",
        },
        {
            "name": "夜读公众号",
            "kind": "official",
            "messages": 1,
            "sent": 0,
            "received": 1,
            "share": 0.0455,
            "active_days": 1,
            "last_active": "2025-01-10",
        },
        {
            "name": "旧同学",
            "kind": "unknown",
            "messages": 1,
            "sent": 0,
            "received": 0,
            "share": 0.0455,
            "active_days": 1,
            "last_active": "2025-01-08",
        },
    ]


def test_baseline_content_exact(payload):
    content = payload["content"]
    assert content["types"] == [
        {"kind": "text", "label": "文字", "count": 18, "share": 0.8182},
        {"kind": "image", "label": "图片", "count": 1, "share": 0.0455},
        {"kind": "voice", "label": "语音", "count": 1, "share": 0.0455},
        {"kind": "sticker", "label": "表情", "count": 1, "share": 0.0455},
        {"kind": "link", "label": "链接", "count": 1, "share": 0.0455},
    ]
    assert content["word_tokens_total"] == 22
    words = content["top_words"]
    assert words[0] == {"word": "哈哈哈哈", "count": 3, "share": 0.1364}
    assert [item["word"] for item in words[:4]] == ["哈哈哈哈", "今天", "周末", "打球"]
    assert len(words) <= 60
    for item in words:
        assert len(item["word"]) >= 2
        assert item["share"] == round(item["count"] / content["word_tokens_total"], 4)
    assert [item["count"] for item in words] == sorted((item["count"] for item in words), reverse=True)
    assert content["top_emojis"] == [{"name": "[捂脸]", "count": 3}, {"name": "[强]", "count": 1}]
    assert content["top_stickers"] == [{"name": "猫猫点赞", "count": 1}]
    assert content["sticker_count"] == 1


def test_baseline_highlights_exact(payload):
    highlights = payload["highlights"]
    assert [item["id"] for item in highlights] == [
        "peak-day",
        "golden-hour",
        "top-contact",
        "longest-chat-streak",
        "longest-streak",
        "top-word",
        "top-emoji",
    ]
    assert 0 <= len(highlights) <= 7
    for item in highlights:
        expected_keys = {"id", "kicker", "title", "value", "body", "tone"}
        assert set(item) == expected_keys
        assert item["tone"] in HIGHLIGHT_TONES
        assert item["kicker"] and item["title"] and item["value"] and item["body"]
    by_id = {item["id"]: item for item in highlights}
    assert by_id["peak-day"]["kicker"] == "消息最多的一天"
    assert by_id["peak-day"]["title"] == "1 月 10 日"
    assert by_id["peak-day"]["value"] == "6 条"
    assert by_id["peak-day"]["body"] == (
        "当天共 6 条消息，是日均 2.8 条的 2.2 倍；最活跃的会话是「大学室友群」（3 条）。"
    )
    assert by_id["golden-hour"]["kicker"] == "消息最多的一小时"
    assert by_id["golden-hour"]["title"] == "10:00 – 11:00"
    assert by_id["golden-hour"]["value"] == "6 条"
    assert by_id["golden-hour"]["body"] == "这一小时共 6 条消息，占全部消息的 27.3%，为全天消息量最高的一小时。"
    assert by_id["top-contact"]["kicker"] == "最常聊天的人"
    assert by_id["top-contact"]["title"] == "林夏"
    assert by_id["top-contact"]["value"] == "8 条"
    assert by_id["top-contact"]["body"] == "和「林夏」的消息量占全部消息的 36.4%，在 4 个自然日里有过对话。"
    assert by_id["longest-chat-streak"]["kicker"] == "最长连续聊天的人"
    assert by_id["longest-chat-streak"]["title"] == "林夏"
    assert by_id["longest-chat-streak"]["value"] == "2 天"
    assert by_id["longest-chat-streak"]["body"] == (
        "2025-01-06 至 2025-01-07，连续 2 天每天都有该好友会话的非系统消息；段内共 4 条。"
    )
    assert by_id["longest-streak"]["title"] == "3 天"
    assert by_id["longest-streak"]["value"] == "1 月 6 日 – 1 月 8 日"
    assert by_id["longest-streak"]["body"] == "从 1 月 6 日到 1 月 8 日，连续 3 天每天都有消息，共 10 条。"
    assert by_id["top-word"]["title"] == "「哈哈哈哈」"
    assert by_id["top-word"]["value"] == "3 次"
    assert by_id["top-word"]["body"] == (
        "「哈哈哈哈」共出现 3 次，占全部有效词频的 13.6%；语料含保留会话中的他人与群聊消息。"
    )
    assert by_id["top-emoji"]["title"] == "[捂脸]"
    assert by_id["top-emoji"]["value"] == "3 次"
    assert by_id["top-emoji"]["body"] == "在文字消息里出现 3 次，占所有方括号表情的 75.0%。"


def test_baseline_warnings_and_methodology(payload):
    warnings = payload["warnings"]
    assert warnings[0] == BASELINE_WARNING
    assert any("无法判断收发方向" in item for item in warnings)
    notes = payload["methodology"]["notes"]
    assert 6 <= len(notes) <= 12
    assert all(isinstance(note, str) and note.strip() for note in notes)
    joined = "".join(notes)
    for needle in (
        "Asia/Shanghai",
        "total_messages",
        "active_days",
        "word_tokens_total",
        "hour_weekday[weekday][hour]",
        "peak_day",
        "longest_streak",
        "longest_chat_streak",
    ):
        assert needle in joined


def _iter_floats(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from _iter_floats(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_floats(child)
    elif isinstance(value, float):
        yield value


def test_payload_is_strict_json_with_four_decimal_finite_floats(payload):
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    assert json.loads(encoded) == payload
    floats = list(_iter_floats(payload))
    assert floats, "payload should contain ratios"
    for value in floats:
        assert math.isfinite(value)
        assert value == round(value, 4)
        assert value >= 0.0


def test_contract_shape(payload):
    assert set(payload) >= {
        "schema_version",
        "meta",
        "summary",
        "highlights",
        "time",
        "relations",
        "content",
        "conversations",
        "methodology",
        "warnings",
    }
    assert payload["schema_version"] == 1
    assert set(payload["meta"]) >= {
        "title",
        "generator",
        "generated_at",
        "timezone",
        "source",
        "period",
        "anonymized",
        "privacy",
    }
    assert set(payload["meta"]["source"]) >= {"format", "label", "note"}
    assert set(payload["meta"]["period"]) >= {"start", "end", "days", "active_days", "label"}
    assert set(payload["summary"]) >= {
        "total_messages",
        "sent",
        "received",
        "unknown_direction",
        "sent_ratio",
        "system_messages",
        "all_messages",
        "active_days",
        "days",
        "active_days_ratio",
        "conversations",
        "friends",
        "groups",
        "official",
        "avg_per_day",
        "avg_per_active_day",
        "text_messages",
        "avg_text_length",
        "total_text_chars",
        "media_messages",
        "media_ratio",
        "late_night_messages",
        "late_night_ratio",
        "busiest_hour",
        "busiest_weekday",
        "busiest_weekday_label",
        "peak_day",
        "longest_streak",
    }
    assert set(payload["summary"]["peak_day"]) >= {"date", "count"}
    assert set(payload["summary"]["longest_streak"]) >= {"start", "end", "days"}

    time_block = payload["time"]
    assert set(time_block) >= {"daily", "monthly", "hourly", "weekday", "hour_weekday"}
    assert all(set(item) >= {"date", "total", "sent", "received"} for item in time_block["daily"])
    assert all(set(item) >= {"month", "total", "sent", "received"} for item in time_block["monthly"])
    assert all(set(item) >= {"hour", "total", "sent", "received"} for item in time_block["hourly"])
    assert all(set(item) >= {"weekday", "label", "total", "sent", "received"} for item in time_block["weekday"])
    assert len(time_block["hour_weekday"]) == 7
    assert all(len(row) == 24 for row in time_block["hour_weekday"])

    relations = payload["relations"]
    assert set(relations) >= {"top_contacts", "top_groups", "group_speakers", "longest_chat_streak"}
    assert set(relations["longest_chat_streak"]) >= {
        "name", "kind", "conversation_id", "start", "end", "days", "messages",
    }
    for item in relations["top_contacts"]:
        assert set(item) >= {"name", "messages", "sent", "received", "share", "active_days", "last_active"}
    for item in relations["top_groups"]:
        assert set(item) >= {
            "name",
            "messages",
            "sent",
            "received",
            "share",
            "active_days",
            "last_active",
            "participants",
        }
    for group in relations["group_speakers"]:
        assert set(group) >= {"conversation", "total", "speakers"}
        for speaker in group["speakers"]:
            assert set(speaker) >= {"name", "messages", "share"}

    content = payload["content"]
    assert set(content) >= {
        "types",
        "top_words",
        "word_tokens_total",
        "top_emojis",
        "top_stickers",
        "sticker_count",
    }
    for item in content["types"]:
        assert set(item) >= {"kind", "label", "count", "share"}
        assert item["label"] == MESSAGE_KIND_LABELS[item["kind"]]
    for item in content["top_words"]:
        assert set(item) >= {"word", "count", "share"}
    for item in content["top_emojis"] + content["top_stickers"]:
        assert set(item) >= {"name", "count"}

    for item in payload["conversations"]:
        assert set(item) >= {"name", "kind", "messages", "sent", "received", "share", "active_days", "last_active"}
    assert set(payload["methodology"]) >= {"notes"}
    assert isinstance(payload["warnings"], list)


def test_bucket_totals_are_consistent(payload):
    summary = payload["summary"]
    time_block = payload["time"]
    assert sum(item["total"] for item in time_block["daily"]) == summary["total_messages"]
    assert sum(item["sent"] for item in time_block["daily"]) == summary["sent"]
    assert sum(item["received"] for item in time_block["daily"]) == summary["received"]
    assert sum(item["total"] for item in time_block["monthly"]) == summary["total_messages"]
    assert sum(item["total"] for item in time_block["hourly"]) == summary["total_messages"]
    assert sum(item["total"] for item in time_block["weekday"]) == summary["total_messages"]
    assert sum(sum(row) for row in time_block["hour_weekday"]) == summary["total_messages"]
    assert sum(item["count"] for item in payload["content"]["types"]) == summary["total_messages"]
    assert sum(item["messages"] for item in payload["conversations"]) == summary["total_messages"]
    assert sum(item["sent"] for item in payload["conversations"]) == summary["sent"]
    assert sum(item["received"] for item in payload["conversations"]) == summary["received"]
    assert payload["summary"]["all_messages"] == (
        payload["summary"]["total_messages"] + payload["summary"]["system_messages"]
    )


def tie_dataset() -> Dataset:
    """2025-03-03 is a Monday. Two equal peak days and two equal streaks."""
    conv = ("tf", "测试好友", "friend")
    counts = {3: 1, 4: 3, 5: 3, 7: 1, 8: 1, 9: 1}
    messages = []
    for day, count in counts.items():
        for index in range(count):
            messages.append(msg(at(2025, 3, day, 10, index), conv, True, "我", text="测试消息"))
    return make_dataset(messages)


def test_ties_take_the_earlier_bucket():
    p = analyze(tie_dataset(), generated_at=GENERATED_AT)
    summary = p["summary"]
    assert summary["total_messages"] == 10
    assert summary["days"] == 7
    assert summary["active_days"] == 6
    assert summary["active_days_ratio"] == 0.8571
    assert [item["total"] for item in p["time"]["daily"]] == [1, 3, 3, 0, 1, 1, 1]
    # Peak day: 03-04 and 03-05 both have 3 -> earlier day wins.
    assert summary["peak_day"] == {"date": "2025-03-04", "count": 3}
    # Streak: 03-03..03-05 and 03-07..03-09 are both 3 days -> earlier streak wins.
    assert summary["longest_streak"] == {"start": "2025-03-03", "end": "2025-03-05", "days": 3}
    # Weekday: Tuesday and Wednesday both have 3 -> lower weekday index (earlier) wins.
    assert summary["busiest_weekday"] == 1
    assert summary["busiest_weekday_label"] == "周二"
    assert summary["busiest_hour"] == 10


def test_longest_chat_streak_compares_conversations_and_counts_segment_messages():
    busy = ("busy", "消息多但断档", "friend")
    messages = [
        msg(at(2025, 1, 1, 9, 0), busy, True, "我", text="第一天一"),
        msg(at(2025, 1, 1, 9, 1), busy, False, "消息多但断档", text="第一天二"),
        msg(at(2025, 1, 2, 9, 0), busy, True, "我", text="第二天"),
        msg(at(2025, 1, 2, 9, 1), busy, None, "系统", "system", "系统消息不算活跃"),
        msg(at(2025, 1, 2, 9, 0), F2, False, "阿泽", text="一"),
        msg(at(2025, 1, 3, 9, 0), F2, True, "我", text="二"),
        msg(at(2025, 1, 3, 10, 0), F2, False, "阿泽", text="三"),
        msg(at(2025, 1, 4, 9, 0), F2, True, "我", text="四"),
        msg(at(2025, 1, 5, 9, 0), F2, None, "系统", "system", "不能延长连续段"),
        *[msg(at(2025, 1, day, 12, 0), G1, False, "群友", text="群聊不计") for day in range(1, 6)],
    ]
    p = analyze(make_dataset(reversed(messages)), generated_at=GENERATED_AT, top_n=0)
    assert p["relations"]["top_contacts"] == []
    assert p["relations"]["longest_chat_streak"] == {
        "name": "阿泽",
        "kind": "friend",
        "conversation_id": "f2",
        "start": "2025-01-02",
        "end": "2025-01-04",
        "days": 3,
        "messages": 4,
    }
    card = next(item for item in p["highlights"] if item["id"] == "longest-chat-streak")
    assert card["title"] == "阿泽"
    assert card["value"] == "3 天"
    assert card["body"] == "2025-01-02 至 2025-01-04，连续 3 天每天都有该好友会话的非系统消息；段内共 4 条。"


def test_longest_chat_streak_tiebreaks_within_and_across_conversations():
    messages = [
        msg(at(2025, 1, day, 9, index), F1, True, "我", text="消息")
        for day, count in ((1, 1), (2, 1), (5, 2), (6, 1))
        for index in range(count)
    ]
    earlier = analyze(make_dataset(messages), generated_at=GENERATED_AT)["relations"]["longest_chat_streak"]
    assert (earlier["start"], earlier["end"], earlier["days"], earlier["messages"]) == (
        "2025-01-01", "2025-01-02", 2, 2,
    )

    def two_day_run(conv, start_day):
        return [
            msg(at(2025, 1, start_day + offset, 9, 0), conv, True, "我", text="消息")
            for offset in range(2)
        ]

    early = ("early", "泽", "friend")
    late = ("late", "阿", "friend")
    p = analyze(make_dataset(two_day_run(late, 3) + two_day_run(early, 1)), generated_at=GENERATED_AT)
    assert p["relations"]["longest_chat_streak"]["conversation_id"] == "early"

    same_start_a = ("same-start-a", "阿泽", "friend")
    same_start_b = ("same-start-b", "林夏", "friend")
    p = analyze(
        make_dataset(two_day_run(same_start_a, 1) + two_day_run(same_start_b, 1)), generated_at=GENERATED_AT,
    )
    assert p["relations"]["longest_chat_streak"]["conversation_id"] == "same-start-a"

    same_name_a = ("same-name-a", "同名", "friend")
    same_name_b = ("same-name-b", "同名", "friend")
    p = analyze(
        make_dataset(two_day_run(same_name_b, 1) + two_day_run(same_name_a, 1)), generated_at=GENERATED_AT,
    )
    assert p["relations"]["longest_chat_streak"]["conversation_id"] == "same-name-b"


def test_longest_chat_streak_tiebreak_is_stable_under_anonymization():
    first = ("b", "阿", "friend")
    second = ("a", "张", "friend")
    messages = [
        msg(at(2025, 1, 1, 8, 0), first, True, "我", text="甲一"),
        msg(at(2025, 1, 1, 8, 1), first, False, "阿", text="甲二"),
        msg(at(2025, 1, 2, 8, 0), first, True, "我", text="甲三"),
        msg(at(2025, 1, 2, 8, 1), first, False, "阿", text="甲四"),
        msg(at(2025, 1, 1, 9, 0), second, True, "我", text="乙一"),
        msg(at(2025, 1, 2, 9, 0), second, True, "我", text="乙二"),
    ]
    original = make_dataset(messages)
    before = analyze(original, generated_at=GENERATED_AT)["relations"]["longest_chat_streak"]
    after = analyze(
        anonymize_dataset(original), generated_at=GENERATED_AT, anonymized=True,
    )["relations"]["longest_chat_streak"]
    keys = ("start", "end", "days", "messages")
    assert before["conversation_id"] == "b"
    assert after["conversation_id"] == "anon-friend-01"
    assert {key: after[key] for key in keys} == {key: before[key] for key in keys}
    assert after["messages"] == 4


def test_longest_chat_streak_empty_and_single_day():
    group_only = analyze(
        make_dataset([msg(at(2025, 2, 1, 9, 0), G1, False, "群友", text="仅群聊")]),
        generated_at=GENERATED_AT,
    )
    assert group_only["relations"]["longest_chat_streak"] == {}
    assert "longest-chat-streak" not in {item["id"] for item in group_only["highlights"]}

    messages = [
        msg(at(2025, 2, 1, 9, 0), F1, False, "林夏", text="一"),
        msg(at(2025, 2, 1, 9, 1), F1, True, "我", text="二"),
        msg(at(2025, 2, 2, 9, 0), F1, None, "系统", "system", "次日只有系统消息"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    assert p["relations"]["longest_chat_streak"] == {
        "name": "林夏", "kind": "friend", "conversation_id": "f1",
        "start": "2025-02-01", "end": "2025-02-01", "days": 1, "messages": 2,
    }
    card = next(item for item in p["highlights"] if item["id"] == "longest-chat-streak")
    assert card["value"] == "1 天"
    assert "2025-02-01 至 2025-02-01" in card["body"] and "段内共 2 条" in card["body"]


def boundary_messages() -> list[Message]:
    """Same instants seen from Asia/Shanghai vs UTC: 2025-01-05T15:30Z .. 22:00Z."""
    return [
        msg(utc_at(2025, 1, 5, 15, 30), F1, True, "我", text="边界一"),
        msg(utc_at(2025, 1, 5, 16, 30), F1, False, "林夏", text="边界二"),
        msg(utc_at(2025, 1, 5, 21, 59), F1, False, "林夏", text="边界三"),
        msg(utc_at(2025, 1, 5, 22, 0), F1, True, "我", text="边界四"),
    ]


def test_timezone_crosses_midnight_for_shanghai():
    p = analyze(make_dataset(boundary_messages()), generated_at=GENERATED_AT)
    summary = p["summary"]
    assert p["meta"]["timezone"] == "Asia/Shanghai"
    assert summary["days"] == 2
    assert summary["active_days"] == 2
    assert summary["active_days_ratio"] == 1.0
    assert [item["date"] for item in p["time"]["daily"]] == ["2025-01-05", "2025-01-06"]
    assert [(item["total"], item["sent"], item["received"]) for item in p["time"]["daily"]] == [(1, 1, 0), (3, 1, 2)]
    assert summary["peak_day"] == {"date": "2025-01-06", "count": 3}
    assert summary["longest_streak"] == {"start": "2025-01-05", "end": "2025-01-06", "days": 2}
    assert p["relations"]["longest_chat_streak"] == {
        "name": "林夏", "kind": "friend", "conversation_id": "f1",
        "start": "2025-01-05", "end": "2025-01-06", "days": 2, "messages": 4,
    }
    # 23:30 Sunday, then 00:30 / 05:59 / 06:00 Monday (Shanghai).
    assert [item["total"] for item in p["time"]["hourly"] if item["total"]] == [1, 1, 1, 1]
    assert [item["hour"] for item in p["time"]["hourly"] if item["total"]] == [0, 5, 6, 23]
    assert summary["busiest_hour"] == 0  # all four hours tie at 1 -> earliest hour
    assert summary["busiest_weekday"] == 0
    assert summary["busiest_weekday_label"] == "周一"
    assert [item["total"] for item in p["time"]["weekday"]] == [3, 0, 0, 0, 0, 0, 1]
    # 00:30 and 05:59 are late night; 06:00 and 23:30 are not.
    assert summary["late_night_messages"] == 2
    assert summary["late_night_ratio"] == 0.5
    matrix = p["time"]["hour_weekday"]
    assert matrix[6][23] == 1  # Sunday 23:00
    assert matrix[0][0] == 1  # Monday 00:00
    assert matrix[0][5] == 1  # Monday 05:00
    assert matrix[0][6] == 1  # Monday 06:00
    assert sum(sum(row) for row in matrix) == 4
    assert p["time"]["monthly"] == [{"month": "2025-01", "total": 4, "sent": 2, "received": 2}]


def test_timezone_utc_puts_everything_on_one_day():
    p = analyze(make_dataset(boundary_messages()), timezone="UTC", generated_at=GENERATED_AT)
    summary = p["summary"]
    assert p["meta"]["timezone"] == "UTC"
    assert summary["days"] == 1
    assert summary["active_days"] == 1
    assert [item["date"] for item in p["time"]["daily"]] == ["2025-01-05"]
    assert p["time"]["daily"][0]["total"] == 4
    assert [item["hour"] for item in p["time"]["hourly"] if item["total"]] == [15, 16, 21, 22]
    assert summary["busiest_hour"] == 15
    assert summary["busiest_weekday"] == 6
    assert summary["busiest_weekday_label"] == "周日"
    # UTC hours 15..22 are not in 00:00-05:59.
    assert summary["late_night_messages"] == 0
    assert summary["late_night_ratio"] == 0.0
    assert summary["peak_day"] == {"date": "2025-01-05", "count": 4}
    assert summary["longest_streak"] == {"start": "2025-01-05", "end": "2025-01-05", "days": 1}
    assert p["relations"]["longest_chat_streak"] == {
        "name": "林夏", "kind": "friend", "conversation_id": "f1",
        "start": "2025-01-05", "end": "2025-01-05", "days": 1, "messages": 4,
    }
    matrix = p["time"]["hour_weekday"]
    assert matrix[6][15] == 1 and matrix[6][16] == 1 and matrix[6][21] == 1 and matrix[6][22] == 1
    assert sum(sum(row) for row in matrix) == 4
    assert p["meta"]["period"]["label"] == "2025 年 1 月 5 日"


def test_monthly_continuity_and_cross_year_period():
    conv = ("mf", "跨年好友", "friend")
    messages = [
        msg(at(2024, 11, 30, 10, 0), conv, True, "我", text="十一月"),
        msg(at(2025, 1, 2, 9, 0), conv, False, "跨年好友", text="一月"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    monthly = p["time"]["monthly"]
    assert [item["month"] for item in monthly] == ["2024-11", "2024-12", "2025-01"]
    assert [item["total"] for item in monthly] == [1, 0, 1]
    assert p["summary"]["days"] == 34
    assert p["summary"]["active_days"] == 2
    assert len(p["time"]["daily"]) == 34
    assert p["time"]["daily"][0]["date"] == "2024-11-30"
    assert p["time"]["daily"][-1]["date"] == "2025-01-02"
    assert p["meta"]["period"]["label"] == "2024–2025 年"


def test_empty_dataset_raises_analytics_error():
    with pytest.raises(AnalyticsError) as info:
        analyze(make_dataset([]))
    assert "没有可分析的消息" in str(info.value)
    assert isinstance(info.value, ValueError)


def test_only_system_messages_raise_analytics_error():
    ds = make_dataset([msg(at(2025, 1, 1, 10, 0), F1, None, "系统", "system", "系统消息")])
    with pytest.raises(AnalyticsError) as info:
        analyze(ds)
    assert "系统消息" in str(info.value)


def test_all_invalid_timestamps_raise_analytics_error():
    ds = make_dataset([msg("not-a-timestamp", F1, True, "我", text="坏时间")])
    with pytest.raises(AnalyticsError) as info:
        analyze(ds)
    assert "时间戳" in str(info.value)


def test_invalid_timezone_raises_analytics_error():
    with pytest.raises(AnalyticsError):
        analyze(baseline_dataset(), timezone="Mars/Olympus_Mons")


def test_invalid_timestamp_rows_are_skipped_with_warning():
    ds = make_dataset([
        msg(at(2025, 1, 1, 10, 0), F1, True, "我", text="有效消息"),
        msg(None, F1, True, "我", text="无效时间"),
    ])
    p = analyze(ds, generated_at=GENERATED_AT)
    assert p["summary"]["total_messages"] == 1
    assert any("时间戳无效" in item for item in p["warnings"])


def test_top_contacts_does_not_present_unknown_conversations_as_people():
    conv_u = ("cu", "神秘会话", "unknown")
    conv_g = ("cg", "闲聊群", "group")
    messages = [
        msg(at(2025, 2, 1, 9, 0), conv_u, False, "某人", text="你好你好"),
        msg(at(2025, 2, 1, 9, 1), conv_u, True, "我", text="你好呀呀"),
        msg(at(2025, 2, 2, 9, 0), conv_g, False, "张三", text="群消息来了"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    assert p["relations"]["top_contacts"] == []
    assert p["summary"]["friends"] == 0
    assert p["summary"]["unknown_conversations"] == 1
    assert p["summary"]["conversations"] == 2
    assert [item["name"] for item in p["relations"]["top_groups"]] == ["闲聊群"]
    assert p["relations"]["group_speakers"] == [
        {"conversation": "闲聊群", "total": 1, "speakers": [{"name": "张三", "messages": 1, "share": 1.0}]}
    ]
    assert [h["id"] for h in p["highlights"]].count("top-contact") == 0


def test_unknown_senders_are_not_ranked_as_a_person_or_participant():
    messages = [
        msg(at(2025, 2, 1, 9, 0), G1, False, "陈晨", text="已知甲"),
        msg(at(2025, 2, 1, 9, 1), G1, False, "陈晨", text="已知乙"),
        msg(at(2025, 2, 1, 9, 2), G1, None, "", text="未知甲"),
        msg(at(2025, 2, 1, 9, 3), G1, None, "   ", text="未知乙"),
        msg(at(2025, 2, 1, 9, 4), G1, True, "自己的旧名字", text="本人"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    group = p["relations"]["top_groups"][0]
    assert group["participants"] == 2
    assert group["unknown_sender_messages"] == 2
    speakers = p["relations"]["group_speakers"][0]
    assert speakers["unknown_sender_messages"] == 2
    assert speakers["speakers"] == [
        {"name": "陈晨", "messages": 2, "share": 0.4},
        {"name": "我", "messages": 1, "share": 0.2},
    ]
    assert sum(item["messages"] for item in speakers["speakers"]) + speakers["unknown_sender_messages"] == 5


def test_multi_year_peak_has_year_and_words_use_window_scope():
    messages = [
        msg(at(2019, 8, 5, 9, 0), F1, True, "我", text="公园散步"),
        msg(at(2019, 8, 5, 9, 1), F1, False, "林夏", text="公园看花"),
        msg(at(2020, 1, 1, 9, 0), F1, True, "我", text="公园跑步"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    highlights = {item["id"]: item for item in p["highlights"]}
    assert highlights["peak-day"]["title"] == "2019 年 8 月 5 日"
    assert highlights["top-word"]["kicker"] == "统计期热词"


def test_contact_insights_sessions_and_response_distributions():
    messages = [
        msg(at(2025, 1, 1, 9, 0), F1, False, "林夏", text="早"),
        msg(at(2025, 1, 1, 9, 2), F1, True, "我", text="早呀"),
        msg(at(2025, 1, 1, 9, 4), F1, False, "林夏", text="吃了吗"),
        msg(at(2025, 1, 1, 10, 0), F1, True, "我", text="吃了"),
        msg(at(2025, 1, 1, 10, 10), F1, False, "林夏", text="好"),
        msg(at(2025, 1, 1, 11, 10), F1, True, "我", text="嗯"),
        msg(at(2025, 1, 2, 9, 0), F1, True, "我", text="我发起"),
        msg(at(2025, 1, 2, 9, 1), F1, False, "林夏", text="对方回复"),
        msg(at(2025, 1, 3, 9, 0), F1, False, "林夏", text="对方发起"),
        msg(at(2025, 1, 3, 9, 0, 30), F1, True, "我", text="本人回复"),
        msg(at(2025, 1, 3, 9, 0, 40), G1, False, "群友", text="群聊不计入"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    insight = p["relations"]["contact_insights"][0]
    assert insight["sessions"] == 3
    assert insight["left_censored_sessions"] == 1
    assert insight["self_initiated_sessions"] == 1
    assert insight["other_initiated_sessions"] == 1
    assert insight["self_initiation_share"] == 0.5
    assert insight["self_response"] == {"samples": 4, "median_seconds": 1740, "p90_seconds": 3600}
    assert insight["other_response"] == {"samples": 3, "median_seconds": 120, "p90_seconds": 600}


def test_conversation_sessions_distribution_peak_and_contact_context():
    messages = [
        msg(at(2025, 1, 1, 8, 0), F1, False, "林夏", text="一"),
        msg(at(2025, 1, 1, 9, 0), F1, True, "我", text="二"),
        msg(at(2025, 1, 1, 15, 0, 1), F1, True, "我", text="新片段"),
        msg(at(2025, 1, 2, 9, 0), F1, False, "林夏", text="三"),
        msg(at(2025, 1, 2, 9, 1), F1, True, "我", text="四"),
        msg(at(2025, 1, 2, 9, 2), F1, False, "林夏", text="五"),
        msg(at(2025, 1, 2, 9, 3), F1, True, "我", text="六"),
        msg(at(2025, 1, 1, 7, 0), G1, False, "陈晨", text="群一"),
        msg(at(2025, 1, 1, 13, 0), G1, False, "陈晨", text="恰好六小时"),
    ]
    p = analyze(make_dataset(reversed(messages)), generated_at=GENERATED_AT)
    sessions = p["time"]["conversation_sessions"]
    assert sessions["count"] == 4
    assert sessions["messages_per_session"] == {"samples": 4, "median_messages": 2, "p90_messages": 4}
    assert sessions["span"] == {"samples": 4, "median_seconds": 1890, "p90_seconds": 21600}
    assert sessions["single_message_sessions"] == 1
    assert sessions["single_message_session_share"] == 0.25
    peak = sessions["most_active"]
    assert peak["conversation"] == "林夏" and peak["kind"] == "friend"
    assert peak["messages"] == 4 and peak["sent"] == 2 and peak["received"] == 2
    assert peak["start"] == "2025-01-02T09:00:00+08:00"
    assert peak["end"] == "2025-01-02T09:03:00+08:00"
    assert peak["span_seconds"] == 180 and peak["left_censored"] is False
    insight = p["relations"]["contact_insights"][0]
    assert insight["messages_per_session"] == {"samples": 3, "median_messages": 2, "p90_messages": 4}
    assert insight["session_span"] == {"samples": 3, "median_seconds": 180, "p90_seconds": 3600}
    assert insight["two_sided_sessions"] == 2
    assert insight["two_sided_session_share"] == 0.6667


def test_conversation_sessions_sort_by_absolute_time_across_dst_fold():
    first = utc_at(2025, 11, 2, 5, 30)   # 01:30 -04:00
    second = utc_at(2025, 11, 2, 5, 45)  # 01:45 -04:00
    third = utc_at(2025, 11, 2, 6, 0)    # 01:00 -05:00, 30 minutes after first
    messages = [
        msg(first, F1, False, "林夏", text="回拨前"),
        msg(third, F1, False, "林夏", text="回拨后"),
        msg(second, F1, True, "我", text="中间"),
    ]
    p = analyze(make_dataset(messages), timezone="America/New_York", generated_at=GENERATED_AT)
    sessions = p["time"]["conversation_sessions"]
    assert sessions["count"] == 1
    assert sessions["most_active"]["start_timestamp"] == first
    assert sessions["most_active"]["end_timestamp"] == third
    assert sessions["most_active"]["span_seconds"] == 1800
    assert sessions["most_active"]["start"] == "2025-11-02T01:30:00-04:00"
    assert sessions["most_active"]["end"] == "2025-11-02T01:00:00-05:00"


def test_group_concentration_and_participation_include_unknown_direction():
    g2 = ("g2", "仅收到群", "group")
    g3 = ("g3", "仅系统群", "group")
    messages = [
        msg(at(2025, 2, 1, 9, 0), G1, True, "我", text="本人"),
        msg(at(2025, 2, 1, 9, 1), G1, False, "甲", text="甲一"),
        msg(at(2025, 2, 1, 9, 2), G1, False, "甲", text="甲二"),
        msg(at(2025, 2, 1, 9, 3), G1, False, "乙", text="乙一"),
        msg(at(2025, 2, 1, 9, 4), G1, None, "", text="未知"),
        msg(at(2025, 2, 1, 10, 0), g2, False, "丙", text="收到"),
        msg(at(2025, 2, 1, 10, 0), g3, None, "系统", "system", "仅系统"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    group = p["relations"]["top_groups"][0]
    assert group["self_share"] == 0.2
    assert group["top_speakers_count"] == 3
    assert group["top_speakers_share"] == 0.8
    assert group["unknown_sender_messages"] == 1
    assert p["relations"]["group_overview"] == {
        "groups": 2, "groups_with_self_messages": 1, "self_participation_share": 0.5,
    }
    without_rankings = analyze(make_dataset(messages), generated_at=GENERATED_AT, top_n=0)
    assert without_rankings["relations"]["top_groups"] == []
    assert without_rankings["relations"]["group_overview"] == p["relations"]["group_overview"]


def test_personal_text_lengths_questions_and_words_are_separate():
    messages = [
        msg(at(2025, 3, 1, 9, 0), F1, True, "我", text="公园"),
        msg(at(2025, 3, 1, 9, 1), F1, True, "我", text="公园?"),
        msg(at(2025, 3, 1, 9, 2), F1, True, "我", text="今天 去哪里？"),
        msg(at(2025, 3, 1, 9, 3), F1, False, "林夏", text="秘密"),
        msg(at(2025, 3, 1, 9, 4), F1, False, "林夏", text="公园 散步"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    content = p["content"]
    assert content["self_text"] == {
        "messages": 3,
        "length": {"samples": 3, "median_characters": 3, "p90_characters": 7},
        "question_messages": 2,
        "question_share": 0.6667,
    }
    assert content["other_text"] == {
        "messages": 2,
        "length": {"samples": 2, "median_characters": 4, "p90_characters": 5},
        "question_messages": 0,
        "question_share": 0.0,
    }
    self_words = {item["word"]: item["count"] for item in content["self_top_words"]}
    assert self_words["公园"] == 2
    assert "秘密" not in self_words
    assert "秘密" in {item["word"] for item in content["top_words"]}


def test_small_counts_laughter_and_quick_responses_exact():
    messages = [
        msg(at(2025, 3, 2, 9, 0), F1, False, "林夏", text="哈哈"),
        msg(at(2025, 3, 2, 9, 0, 5), F1, True, "我", text="哈哈哈哈"),
        msg(at(2025, 3, 2, 9, 0, 15), F1, True, "我", text="哈哈"),
        msg(at(2025, 3, 2, 9, 0, 25), F1, False, "林夏", text="哈"),
        msg(at(2025, 3, 2, 9, 0, 40), F1, True, "我", text="哈？"),
        msg(at(2025, 3, 2, 9, 0, 50), G1, False, "群友", text="哈哈"),
        msg(at(2025, 3, 2, 9, 0, 51), G1, True, "我", text="哈哈"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    laughter = p["content"]["small_counts"]["laughter"]
    assert laughter["self"] == {
        "characters": 9, "messages": 4, "runs": 4, "longest_run": 4,
        "common_runs": [{"length": 2, "count": 2}, {"length": 1, "count": 1}, {"length": 4, "count": 1}],
    }
    assert laughter["other"] == {
        "characters": 5, "messages": 3, "runs": 3, "longest_run": 2,
        "common_runs": [{"length": 2, "count": 2}, {"length": 1, "count": 1}],
    }
    assert p["relations"]["quick_responses"] == {
        "threshold_seconds": 10,
        "self": {"samples": 2, "within_threshold": 1, "share": 0.5},
        "other": {"samples": 1, "within_threshold": 1, "share": 1.0},
    }


def test_small_counts_sticker_streak_ignores_system_but_breaks_on_text():
    messages = [
        msg(at(2025, 3, 3, 12, 0), F1, True, "我", "sticker", "一"),
        msg(at(2025, 3, 3, 12, 1), F1, False, "林夏", "sticker", "二"),
        msg(at(2025, 3, 3, 12, 1, 30), F1, None, "系统", "system", "系统事件"),
        msg(at(2025, 3, 3, 12, 2), F1, True, "我", "sticker", "三"),
        msg(at(2025, 3, 3, 12, 3), F1, True, "我", text="打断"),
        msg(at(2025, 3, 3, 12, 4), F1, False, "林夏", "sticker", "单个"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    streak = p["content"]["small_counts"]["sticker_streak"]
    assert streak["messages"] == 3 and streak["sent"] == 2 and streak["received"] == 1
    assert streak["start_timestamp"] == at(2025, 3, 3, 12, 0)
    assert streak["end_timestamp"] == at(2025, 3, 3, 12, 2)
    assert streak["span_seconds"] == 120
    assert streak["reader_range_unambiguous"] is True


def test_same_second_order_is_stable_for_contact_and_quick_responses():
    same_second = at(2025, 3, 4, 9, 0)
    messages = [
        msg(same_second, F1, False, "林夏", text="先"),
        msg(same_second, F1, True, "我", text="同秒"),
        msg(same_second + 5, F1, False, "林夏", text="后"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    insight = p["relations"]["contact_insights"][0]
    assert insight["ambiguous_order_switches"] == 1
    assert insight["self_response"]["samples"] == 0
    assert insight["other_response"] == {"samples": 1, "median_seconds": 5, "p90_seconds": 5}
    assert p["relations"]["quick_responses"]["self"] == {
        "samples": 0, "within_threshold": 0, "share": 0.0,
    }
    assert p["relations"]["quick_responses"]["other"] == {
        "samples": 1, "within_threshold": 1, "share": 1.0,
    }


def test_same_second_sticker_segments_disable_ambiguous_range_link():
    same_second = at(2025, 3, 5, 9, 0)
    messages = [
        msg(same_second, F1, True, "我", "sticker", "一"),
        msg(same_second, F1, False, "林夏", "sticker", "二"),
        msg(same_second, F1, True, "我", text="打断"),
        msg(same_second, F1, False, "林夏", "sticker", "三"),
        msg(same_second, F1, True, "我", "sticker", "四"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    streak = p["content"]["small_counts"]["sticker_streak"]
    assert streak["messages"] == 2
    assert streak["start_timestamp"] == streak["end_timestamp"] == same_second
    assert streak["reader_range_unambiguous"] is False


def test_small_counts_same_calendar_day_uses_generated_date():
    messages = [
        msg(at(2024, 12, 24, 9, 0), F1, True, "我", text="一"),
        msg(at(2025, 12, 24, 9, 0), F1, True, "我", text="二"),
        msg(at(2025, 12, 24, 10, 0), F1, False, "林夏", text="三"),
        msg(at(2026, 12, 24, 9, 0), F1, True, "我", text="四"),
        msg(at(2026, 12, 23, 9, 0), F1, True, "我", text="排除"),
    ]
    p = analyze(make_dataset(messages), generated_at="2026-12-24T12:00:00+08:00")
    assert p["content"]["small_counts"]["same_calendar_day"] == {
        "month": 12, "day": 24, "years_with_messages": 3, "messages": 4,
        "peak_year": 2025, "peak_year_messages": 2,
    }


def test_yearly_buckets_sum_to_summary():
    messages = [
        msg(at(2019, 12, 31, 23, 30), F1, True, "我", text="去年"),
        msg(at(2020, 1, 1, 0, 30), F1, True, "我", text="深夜"),
        msg(at(2020, 1, 1, 8, 0), F1, False, "林夏", text="今年"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    rows = p["time"]["yearly"]
    assert len(rows) == 2
    assert sum(row["total"] for row in rows) == p["summary"]["total_messages"] == 3
    assert sum(row["late_night_messages"] for row in rows) == 1
    assert rows[0]["year"] == 2019 and rows[0]["total"] == 1
    assert rows[1]["total"] == 2 and rows[1]["late_night_sent"] == 1
    assert rows[1]["active_days"] == 1 and rows[1]["sent_active_days"] == 1


def test_contact_insights_exact_six_hours_and_same_second_order():
    messages = [
        msg(at(2025, 1, 1, 8, 0), F1, False, "林夏", text="对方"),
        msg(at(2025, 1, 1, 14, 0), F1, True, "我", text="恰好六小时"),
        msg(at(2025, 1, 1, 14, 1), F1, False, "林夏", text="继续"),
        msg(at(2025, 1, 1, 20, 1, 2), F1, True, "我", text="新片段"),
        msg(at(2025, 1, 2, 9, 0), F1, False, "林夏", text="同秒对方"),
        msg(at(2025, 1, 2, 9, 0), F1, True, "我", text="同秒本人"),
    ]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    insight = p["relations"]["contact_insights"][0]
    assert insight["sessions"] == 3
    assert insight["self_response"]["samples"] == 1
    assert insight["self_response"]["median_seconds"] == 21600
    assert insight["ambiguous_order_switches"] == 1


def test_highlights_only_generated_when_data_exists():
    conv = ("cg", "闲聊群", "group")
    p = analyze(make_dataset([msg(at(2025, 2, 1, 9, 0), conv, False, "张三", "image", "图片")]), generated_at=GENERATED_AT)
    assert [h["id"] for h in p["highlights"]] == ["peak-day", "golden-hour", "longest-streak"]
    assert p["relations"]["top_contacts"] == []
    assert p["content"]["top_words"] == []
    assert p["content"]["word_tokens_total"] == 0
    assert p["content"]["top_emojis"] == []
    assert p["content"]["top_stickers"] == []
    assert p["content"]["sticker_count"] == 0
    assert p["summary"]["text_messages"] == 0
    assert p["summary"]["avg_text_length"] == 0.0
    assert p["summary"]["media_messages"] == 1
    assert json.dumps(p, ensure_ascii=False, allow_nan=False)


def test_word_filtering_and_normalisation():
    conv = ("wf", "词汇测试", "friend")
    texts = [
        "公园散步，公园看花 https://example.com/path?x=1 12345 然后 我们 啊 ！！",
        "公园 https://example.com/other 2025 然后",
        "Python hello HELLO",
    ]
    messages = [msg(at(2025, 4, 1, 10, index), conv, True, "我", text=text) for index, text in enumerate(texts)]
    p = analyze(make_dataset(messages), generated_at=GENERATED_AT)
    words = {item["word"]: item["count"] for item in p["content"]["top_words"]}
    assert words["公园"] == 3
    assert words["hello"] == 2
    assert words["python"] == 1
    for banned in ("https", "example", "com", "12345", "2025", "然后", "我们", "啊", "！！"):
        assert banned not in words
    assert all(len(word) >= 2 for word in words)
    assert all(not any(ch.isdigit() for ch in word) for word in words)
    assert all("[" not in word and "]" not in word for word in words)
    assert p["content"]["word_tokens_total"] == sum(item["count"] for item in p["content"]["top_words"])


def test_extract_emojis_pattern():
    found = text_module.extract_emojis("[捂脸] 和 [强] 还有 [123456789] [a b] [] [ok]")
    assert found == ["[捂脸]", "[强]", "[ok]"]


def test_count_words_regex_fallback_when_jieba_missing(monkeypatch):
    monkeypatch.setattr(text_module, "_load_jieba", lambda: None)
    result = text_module.count_words(["公园散步公园看花"], max_words=5)
    assert result.method == "regex"
    assert result.warnings and "jieba" in result.warnings[0]
    assert result.top_words[0] == ("公园", 2)
    assert result.total_tokens == 7


class _BrokenJieba:
    def cut(self, text):
        raise RuntimeError("boom")


def test_count_words_jieba_failure_falls_back(monkeypatch):
    monkeypatch.setattr(text_module, "_load_jieba", lambda: _BrokenJieba())
    result = text_module.count_words(["公园散步公园看花"], max_words=5)
    assert result.method == "regex"
    assert any("jieba 分词失败" in warning for warning in result.warnings)
    assert result.top_words[0] == ("公园", 2)


def test_analyze_warns_but_still_works_without_jieba(monkeypatch):
    monkeypatch.setattr(text_module, "_load_jieba", lambda: None)
    p = analyze(baseline_dataset(), generated_at=GENERATED_AT)
    assert p["content"]["top_words"]
    assert p["content"]["word_method"] == "regex"
    assert any("jieba" in warning for warning in p["warnings"])
    assert p["content"]["word_tokens_total"] > 0
    assert json.dumps(p, ensure_ascii=False, allow_nan=False)


def test_top_n_and_max_words_limits():
    p = analyze(baseline_dataset(), top_n=1, max_words=2, generated_at=GENERATED_AT)
    assert len(p["relations"]["top_contacts"]) == 1
    assert len(p["relations"]["top_groups"]) == 1
    assert len(p["content"]["top_words"]) == 2
    assert p["content"]["word_tokens_total"] == 22  # total is independent of max_words
    assert len(p["conversations"]) == 5  # full list is never truncated by top_n
    assert p["summary"]["conversations"] == 5
    assert p["relations"]["group_speakers"][0]["total"] == 10
    # limit=0 still returns a valid payload with empty rankings
    p0 = analyze(baseline_dataset(), top_n=0, max_words=0, generated_at=GENERATED_AT)
    assert p0["relations"]["top_contacts"] == []
    assert p0["content"]["top_words"] == []
    assert p0["content"]["word_tokens_total"] == 22
    assert "top-contact" not in [h["id"] for h in p0["highlights"]]
    assert "top-word" not in [h["id"] for h in p0["highlights"]]
    assert p0["relations"]["contact_insights"] == []


def test_unknown_message_and_conversation_kinds_are_normalised():
    conv = ("wc", "未知类会话", "mystery-kind")
    ds = make_dataset([msg(at(2025, 5, 1, 10, 0), conv, True, "我", "telepathy", "hello world")])
    p = analyze(ds, generated_at=GENERATED_AT)
    assert p["content"]["types"] == [{"kind": "other", "label": "其他", "count": 1, "share": 1.0}]
    assert p["conversations"][0]["kind"] == "unknown"
    assert p["summary"]["official"] == 0


def test_default_title_and_generated_at():
    ds = make_dataset([msg(at(2025, 1, 1, 10, 0), F1, True, "我", text="你好世界")])
    p = analyze(ds)
    assert p["meta"]["title"] == "我的微信数据报告"
    assert p["meta"]["timezone"] == "Asia/Shanghai"
    parsed = datetime.fromisoformat(p["meta"]["generated_at"])
    assert parsed.tzinfo is not None
    assert p["meta"]["anonymized"] is False
    p_anon = analyze(ds, anonymized=True, generated_at=GENERATED_AT)
    assert p_anon["meta"]["anonymized"] is True
    assert "匿名" in p_anon["meta"]["privacy"]


def anonymize_messages() -> list[Message]:
    f1 = ("c-friend-a", "林夏", "friend")
    f2 = ("c-friend-b", "阿泽", "friend")
    g = ("c-group", "大学室友群", "group")
    o = ("c-official", "夜读公众号", "official")
    u = ("c-unknown", "旧同学", "unknown")
    return [
        msg(at(2025, 1, 6, 9, 0), f1, False, "林夏", text="林夏，晚上好，林夏！"),
        msg(at(2025, 1, 6, 9, 1), f1, True, "我", text="晚上好，林夏"),
        msg(at(2025, 1, 7, 8, 0), g, False, "陈晨", text="林夏也来吗"),
        msg(at(2025, 1, 7, 8, 1), g, False, "林夏", text="我来"),
        msg(at(2025, 1, 7, 8, 2), g, False, "陈晨", text="陈晨和陈晨"),
        msg(at(2025, 1, 7, 8, 3), g, True, "我", text="我请客"),
        msg(at(2025, 1, 7, 8, 4), g, None, "系统", "system", "陈晨撤回了一条消息"),
        msg(at(2025, 1, 8, 9, 0), f2, False, "阿泽", text="阿泽在此"),
        msg(at(2025, 1, 9, 9, 0), o, False, "夜读公众号", text="夜读公众号 推送"),
        msg(at(2025, 1, 10, 9, 0), u, None, "未知", text="旧同学 是谁"),
        msg(at(2025, 1, 11, 9, 0), g, False, "陈晨", text="大学室友群 今天好安静"),
    ]


def test_anonymize_dataset_stable_mapping_and_text_scrub():
    original = make_dataset(anonymize_messages(), ["提醒：林夏 有 3 条撤回"])
    before = copy.deepcopy(original)
    anon = anonymize_dataset(original)
    assert original == before  # input is never mutated
    assert len(anon.messages) == len(original.messages)

    label_by_id = {}
    for message in anon.messages:
        label_by_id.setdefault(message.conversation_id, message.conversation_name)
    assert label_by_id == {
        "anon-friend-01": "好友 01",
        "anon-group-01": "群聊 01",
        "anon-friend-02": "好友 02",
        "anon-official-01": "公众号 01",
        "anon-unknown-01": "未知会话 01",
    }

    assert [(m.conversation_name, m.sender) for m in anon.messages] == [
        ("好友 01", "成员 01"),
        ("好友 01", "我"),
        ("群聊 01", "成员 01"),
        ("群聊 01", "成员 02"),
        ("群聊 01", "成员 01"),
        ("群聊 01", "我"),
        ("群聊 01", "系统"),
        ("好友 02", "成员 01"),
        ("公众号 01", "成员 01"),
        ("未知会话 01", "成员 01"),
        ("群聊 01", "成员 01"),
    ]

    assert [m.text for m in anon.messages] == [
        "好友 01，晚上好，好友 01！",
        "晚上好，好友 01",
        "成员 02也来吗",
        "我来",
        "成员 01和成员 01",
        "我请客",
        "成员 01撤回了一条消息",
        "好友 02在此",
        "公众号 01 推送",
        "未知会话 01 是谁",
        "群聊 01 今天好安静",
    ]
    assert anon.warnings == ["提醒：好友 01 有 3 条撤回"]

    original_names = ["林夏", "阿泽", "大学室友群", "夜读公众号", "旧同学", "陈晨"]
    blob = "\n".join(
        [m.conversation_name for m in anon.messages]
        + [m.sender for m in anon.messages]
        + [m.text for m in anon.messages]
        + [m.conversation_id for m in anon.messages]
        + anon.warnings
    )
    for name in original_names:
        assert name not in blob

    assert [m.timestamp for m in anon.messages] == [m.timestamp for m in original.messages]
    assert [m.is_self for m in anon.messages] == [m.is_self for m in original.messages]
    assert [m.kind for m in anon.messages] == [m.kind for m in original.messages]
    assert [m.conversation_kind for m in anon.messages] == [m.conversation_kind for m in original.messages]

    # Stable and idempotent: same input -> same output; anonymising again is a no-op.
    again = anonymize_dataset(original)
    assert again.messages == anon.messages
    assert again.warnings == anon.warnings
    assert anonymize_dataset(anon).messages == anon.messages


def test_analyze_anonymized_payload_contains_no_original_names():
    original = make_dataset(anonymize_messages(), ["提醒：林夏 有 3 条撤回"])
    anon = anonymize_dataset(original)
    p = analyze(anon, anonymized=True, generated_at=GENERATED_AT)
    assert p["meta"]["anonymized"] is True
    assert "匿名" in p["meta"]["privacy"]
    blob = json.dumps(p, ensure_ascii=False)
    for name in ["林夏", "阿泽", "大学室友群", "夜读公众号", "旧同学", "陈晨"]:
        assert name not in blob, name
    assert p["relations"]["top_contacts"][0]["name"] == "好友 01"
    assert p["relations"]["top_groups"][0]["name"] == "群聊 01"
    assert p["conversations"][0]["name"] == "群聊 01"
    assert p["summary"]["total_messages"] == 10
    assert p["summary"]["sent"] == 2
    assert p["summary"]["received"] == 7
    assert p["summary"]["unknown_direction"] == 1


def test_long_non_text_payload_is_truncated_then_scrubbed():
    conv = ("cf", "长载荷好友", "friend")
    long_image = "林夏" + "长" * 5000 + "林夏"
    long_link = "林夏的链接 " + "链" * 5000
    messages = [
        msg(at(2025, 1, 1, 10, 0), conv, False, "林夏", "image", long_image),
        msg(at(2025, 1, 1, 10, 1), conv, False, "林夏", "link", long_link),
        msg(at(2025, 1, 1, 10, 2), conv, True, "我", "text", "林夏" + "字" * 5000),
        msg(at(2025, 1, 1, 10, 3), conv, None, "系统", "system", "林夏撤回了一条消息 " + "系" * 1000),
    ]
    anon = anonymize_dataset(make_dataset(messages))
    image_text = anon.messages[0].text
    assert len(image_text) <= 210  # truncated to 200 chars, then the label is a bit longer
    assert "林夏" not in image_text
    assert "成员 01" in image_text
    assert len(anon.messages[1].text) <= 210
    assert "林夏" not in anon.messages[1].text
    assert "成员 01" in anon.messages[1].text
    # text and system messages are never truncated and are scrubbed in full.
    assert len(anon.messages[2].text) > 5000
    assert "林夏" not in anon.messages[2].text
    assert "成员 01" in anon.messages[2].text
    assert len(anon.messages[3].text) > 1000
    assert "林夏" not in anon.messages[3].text
    assert "成员 01" in anon.messages[3].text


def test_trie_scrub_longest_match_and_per_conversation_labels():
    conv = ("ct", "测试好友", "friend")
    messages = [
        msg(at(2025, 6, 1, 10, 0), conv, False, "小明", text="小明和小明哥和小明"),
        msg(at(2025, 6, 1, 10, 1), conv, False, "小明哥", text="小明哥来了"),
        msg(at(2025, 6, 1, 10, 2), conv, False, "小明", text="小明"),
    ]
    anon = anonymize_dataset(make_dataset(messages))
    assert [m.sender for m in anon.messages] == ["成员 01", "成员 02", "成员 01"]
    assert [m.text for m in anon.messages] == [
        "成员 01和成员 02和成员 01",
        "成员 02来了",
        "成员 01",
    ]


def test_anonymize_truncation_keeps_text_based_metrics():
    conv = ("ct2", "普通好友", "friend")
    original = make_dataset([
        msg(at(2025, 7, 1, 10, 0), conv, True, "我", text="你好世界"),
        msg(at(2025, 7, 1, 10, 1), conv, False, "普通好友", "image", "普通好友" + "图" * 3000),
        msg(at(2025, 7, 1, 10, 2), conv, False, "普通好友", text="再见"),
    ])
    anon = anonymize_dataset(original)
    before = analyze(original, generated_at=GENERATED_AT)
    after = analyze(anon, anonymized=True, generated_at=GENERATED_AT)
    assert before["summary"] == after["summary"]
    before_time = copy.deepcopy(before["time"])
    after_time = copy.deepcopy(after["time"])
    before_peak = before_time["conversation_sessions"]["most_active"]
    after_peak = after_time["conversation_sessions"]["most_active"]
    assert before_peak["conversation"] == "普通好友"
    assert after_peak["conversation"] == "好友 01"
    before_peak.pop("conversation")
    after_peak.pop("conversation")
    assert before_time == after_time
    assert before["content"]["top_words"] == after["content"]["top_words"]
    assert before["content"]["self_top_words"] == after["content"]["self_top_words"]
    assert before["content"]["self_text"] == after["content"]["self_text"]
    assert before["content"]["other_text"] == after["content"]["other_text"]
    assert before["content"]["word_tokens_total"] == after["content"]["word_tokens_total"]
    assert before["content"]["sticker_count"] == after["content"]["sticker_count"]


def test_top_word_scope_requires_full_year_or_current_ytd():
    def word_kicker(messages, generated_at):
        result = analyze(make_dataset(messages), generated_at=generated_at)
        return next(item["kicker"] for item in result["highlights"] if item["id"] == "top-word")

    short = [
        msg(at(2025, 1, 1), F1, False, "林夏", text="今天天气很好"),
        msg(at(2025, 1, 2), F1, False, "林夏", text="今天天气很好"),
    ]
    full_year = [
        msg(at(2025, 1, 1), F1, False, "林夏", text="今天天气很好"),
        msg(at(2025, 12, 31), F1, False, "林夏", text="今天天气很好"),
    ]
    ytd = [
        msg(at(2026, 1, 1), F1, False, "林夏", text="今天天气很好"),
        msg(at(2026, 1, 2), F1, False, "林夏", text="今天天气很好"),
    ]
    assert word_kicker(short, GENERATED_AT) == "统计期热词"
    assert word_kicker(full_year, GENERATED_AT) == "年度热词"
    assert word_kicker(ytd, "2026-01-02T23:00:00+08:00") == "年度热词"


def _perf_dataset(count: int = 30000) -> Dataset:
    convs = [(f"c{index}", f"测试会话{index}", "group" if index % 4 == 0 else "friend") for index in range(20)]
    templates = [
        "今天天气真好，我们一起去公园散步吧",
        "哈哈哈哈，这个视频太搞笑了[捂脸]",
        "好的，收到，明天见",
        "周末有空吗？一起吃饭",
        "这个项目进展怎么样了，需要帮忙吗",
        "晚安，早点休息",
        "今天加班到很晚，累死了",
        "分享一个链接 https://example.com/a/b 看看",
        "你吃饭了吗？",
        "新年快乐，万事如意[玫瑰]",
    ]
    senders = ["张三", "李四", "王五", "赵六"]
    base = at(2025, 1, 1, 0, 0)
    messages = []
    for index in range(count):
        cid, cname, ckind = convs[index % 20]
        is_self = index % 3 == 0
        sender = "我" if is_self else senders[index % 4]
        if index % 10 == 0:
            kind, text = "image", ""
        elif index % 17 == 0:
            kind, text = "sticker", "猫猫点赞"
        else:
            kind, text = "text", templates[index % len(templates)]
        messages.append(
            Message(
                timestamp=base + index * 120 + (index % 7) * 900,
                conversation_id=cid,
                conversation_name=cname,
                conversation_kind=ckind,
                is_self=is_self,
                sender=sender,
                kind=kind,
                text=text,
            )
        )
    return make_dataset(messages)


def test_performance_30k_messages_under_3_seconds():
    ds = _perf_dataset(30000)
    text_module.count_words(["预热 jieba 词典"])  # exclude one-off dictionary loading from the timing
    started = time.perf_counter()
    p = analyze(ds, generated_at=GENERATED_AT)
    elapsed = time.perf_counter() - started
    assert p["summary"]["total_messages"] == 30000
    assert p["summary"]["days"] > 0
    assert len(p["time"]["daily"]) == p["summary"]["days"]
    assert elapsed <= 3.0, f"analyze(30000) took {elapsed:.2f}s"

def test_anonymize_pure_digit_sender_name_does_not_corrupt_numbers():
    """A sender nicknamed "66" must not rewrite "237664" inside warnings/text."""
    messages = [
        Message(
            timestamp=at(2025, 1, 6, 9, 0),
            conversation_id="c-group",
            conversation_name="测试群",
            conversation_kind="group",
            is_self=False,
            sender="66",
            kind="text",
            text="66 你好 237664",
        ),
        Message(
            timestamp=at(2025, 1, 6, 9, 1),
            conversation_id="c-group",
            conversation_name="测试群",
            conversation_kind="group",
            is_self=True,
            sender="我",
            kind="text",
            text="hi",
        ),
    ]
    original = make_dataset(messages, ["数据：237664 条消息"])
    anon = anonymize_dataset(original)
    assert anon.warnings == ["数据：237664 条消息"]
    assert anon.messages[0].sender == "成员 01"
    assert "237664" in anon.messages[0].text
    assert anon.messages[0].conversation_name == "群聊 01"
