"""Tests for conversation inventory, marketing hints and selection filtering."""
from __future__ import annotations

import copy
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from weanalyse.models import Dataset, Message, SourceInfo
from weanalyse.selection import (
    SelectionConfig,
    apply_selection,
    list_conversations,
    selection_summary,
    validate_selection,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
SOURCE = SourceInfo(format="test", path="inline", label="测试数据")


def at(year: int, month: int, day: int, hour: int = 12) -> int:
    return int(datetime(year, month, day, hour, tzinfo=SHANGHAI).timestamp())


def msg(
    timestamp: int,
    conversation: tuple[str, str, str],
    is_self: bool | None,
    sender: str,
    kind: str = "text",
    text: str = "你好",
) -> Message:
    conversation_id, name, conversation_kind = conversation
    return Message(
        timestamp=timestamp,
        conversation_id=conversation_id,
        conversation_name=name,
        conversation_kind=conversation_kind,
        is_self=is_self,
        sender=sender,
        kind=kind,
        text=text,
    )


def make_dataset(messages: list[Message], warnings: list[str] | None = None) -> Dataset:
    return Dataset(messages=messages, source=SOURCE, warnings=list(warnings or []))


NORMAL = ("g-normal", "大学室友群", "group")
MARKETING = ("g-marketing", "优惠券秒杀群", "group")
SYSTEM_ONLY = ("g-system", "只有系统消息的群", "group")
FRIEND = ("f-one", "林夏", "friend")
OFFICIAL = ("o-one", "夜读公众号", "official")


def inventory_dataset() -> Dataset:
    return make_dataset([
        msg(at(2025, 1, 1, 9), NORMAL, True, "我", text="周末打球吗"),
        msg(at(2025, 1, 2, 10), NORMAL, False, "陈晨", "image", "合照"),
        msg(at(2025, 1, 2, 11), NORMAL, None, "未知", text="方向未知"),
        msg(at(2025, 1, 3), NORMAL, None, "系统", "system", "陈晨撤回了一条消息"),
        msg(at(2025, 1, 4), MARKETING, False, "推广员", text="限时优惠，立即抢购"),
        msg(at(2025, 1, 4, 13), MARKETING, False, "推广员", "link", "购买链接"),
        msg(at(2025, 1, 5), SYSTEM_ONLY, None, "系统", "system", "你已加入群聊"),
        msg(at(2025, 1, 6), SYSTEM_ONLY, None, "系统", "system", "群公告已更新"),
    ])


def test_inventory_includes_system_only_and_marks_marketing_without_filtering():
    dataset = inventory_dataset()
    before = copy.deepcopy(dataset)

    inventory = list_conversations(dataset)
    by_id = {item["id"]: item for item in inventory}
    assert set(by_id) == {"g-normal", "g-marketing", "g-system"}

    normal = by_id["g-normal"]
    assert normal == {
        "id": "g-normal",
        "name": "大学室友群",
        "kind": "group",
        "messages": 3,
        "sent": 1,
        "received": 1,
        "system_messages": 1,
        "first_active": "2025-01-01",
        "last_active": "2025-01-02",
        "active_days": 2,
        "participants": 3,
        "message_types": [
            {"kind": "text", "label": "文字", "count": 2, "share": 0.6667},
            {"kind": "image", "label": "图片", "count": 1, "share": 0.3333},
        ],
        "suspected_marketing": False,
        "marketing_score": 0,
        "marketing_reasons": [],
    }

    marketing = by_id["g-marketing"]
    assert marketing["suspected_marketing"] is True
    assert marketing["marketing_score"] >= 4
    assert any("名称" in reason for reason in marketing["marketing_reasons"])

    system_only = by_id["g-system"]
    assert system_only["messages"] == 0
    assert system_only["system_messages"] == 2
    assert system_only["first_active"] is None
    assert system_only["last_active"] is None
    assert system_only["active_days"] == 0
    assert system_only["participants"] == 0
    assert system_only["message_types"] == []

    # The hint is advisory: an empty selection retains every advertising message.
    selected = apply_selection(dataset, SelectionConfig())
    assert len(selected.messages) == len(dataset.messages)
    assert {message.conversation_id for message in selected.messages} == set(by_id)
    assert dataset == before
    json.dumps(inventory, ensure_ascii=False, allow_nan=False)


def test_marketing_body_and_link_signals_are_explainable():
    messages = [
        msg(at(2025, 2, 1, 8 + index), ("g-deals", "每日分享", "group"), False, "分享者", "link", "限时优惠，立即抢购")
        for index in range(5)
    ]
    entry = list_conversations(make_dataset(messages))[0]
    assert entry["suspected_marketing"] is True
    assert any("营销用语" in reason for reason in entry["marketing_reasons"])
    assert any("链接/小程序" in reason for reason in entry["marketing_reasons"])


def test_link_volume_and_low_self_share_alone_do_not_flag_normal_group():
    messages = [
        msg(at(2025, 2, 2, 8 + index), NORMAL, False, "陈晨", "link", "课程资料")
        for index in range(8)
    ]
    entry = list_conversations(make_dataset(messages))[0]
    assert entry["suspected_marketing"] is False
    assert entry["marketing_score"] < 4
    assert any("自己发言" in reason for reason in entry["marketing_reasons"])


def test_exclude_wins_over_include():
    dataset = make_dataset([
        msg(at(2025, 3, 1), FRIEND, False, "林夏", text="好友保留"),
        msg(at(2025, 3, 2), NORMAL, False, "陈晨", text="群聊排除"),
        msg(at(2025, 3, 3), MARKETING, False, "推广员", text="不在包含列表"),
    ])
    selected = apply_selection(dataset, {
        "include_conversation_ids": ["f-one", "g-normal"],
        "exclude_conversation_ids": ["g-normal"],
    })
    assert [message.text for message in selected.messages] == ["好友保留"]


def test_combined_conversation_message_kind_and_direction_filters():
    dataset = make_dataset([
        msg(at(2025, 4, 1, 8), FRIEND, True, "我", text="好友文字"),
        msg(at(2025, 4, 1, 9), NORMAL, True, "我", text="自己发言"),
        msg(at(2025, 4, 1, 10), NORMAL, False, "陈晨", "image", "收到图片"),
        msg(at(2025, 4, 1, 11), NORMAL, False, "陈晨", text="收到文字"),
        msg(at(2025, 4, 1, 12), NORMAL, None, "系统", "system", "系统消息"),
        msg(at(2025, 4, 1, 13), NORMAL, None, "未知", "other", "未知方向"),
        msg(at(2025, 4, 1, 14), OFFICIAL, False, "夜读公众号", text="公众号文字"),
    ])
    config = SelectionConfig(
        include_conversation_ids=["f-one", "g-normal", "o-one"],
        conversation_kinds=["group"],
        message_kinds=["text", "image"],
        directions=["received"],
    )
    selected = apply_selection(dataset, config)
    assert [message.text for message in selected.messages] == ["收到图片", "收到文字"]

    unknown = apply_selection(dataset, {"directions": ["unknown"]})
    assert [message.text for message in unknown.messages] == ["系统消息", "未知方向"]


def test_selection_summary_reports_original_kept_and_removed_counts():
    dataset = inventory_dataset()
    summary = selection_summary(dataset, {
        "conversation_kinds": ["group"],
        "message_kinds": ["image"],
    })
    assert summary == {
        "original_messages": 8,
        "original_conversations": 3,
        "kept_messages": 1,
        "kept_conversations": 1,
        "removed_messages": 7,
        "removed_conversations": 2,
    }


def test_config_is_json_serialisable_and_returns_independent_lists():
    raw = {
        "include_conversation_ids": ["g-normal"],
        "exclude_conversation_ids": ["g-marketing"],
        "conversation_kinds": ["group"],
        "message_kinds": ["text"],
        "directions": ["received", "unknown"],
    }
    config = SelectionConfig.from_dict(raw)
    dumped = config.to_dict()
    assert json.loads(json.dumps(dumped, ensure_ascii=False)) == dumped
    assert validate_selection(config) == config

    raw["include_conversation_ids"].append("f-one")
    dumped["directions"].append("sent")
    assert config.include_conversation_ids == ["g-normal"]
    assert config.directions == ["received", "unknown"]


@pytest.mark.parametrize(
    ("config", "match"),
    [
        ({"include_conversation_ids": "g-normal"}, "必须是列表"),
        ({"exclude_conversation_ids": ("g-normal",)}, "必须是列表"),
        ({"conversation_kinds": None}, "必须是列表"),
        ({"message_kinds": "text"}, "必须是列表"),
        ({"directions": ["sent", 1]}, "非空字符串"),
        ({"conversation_kinds": ["room"]}, "未知值"),
        ({"message_kinds": ["advertisement"]}, "未知值"),
        ({"directions": ["incoming"]}, "未知值"),
        ({"include_conversation_ids": [""]}, "非空字符串"),
        ({"start": "2025-01-01"}, "未知字段"),
        (["not", "an", "object"], "必须是对象"),
    ],
)
def test_invalid_configs_raise_chinese_errors(config, match):
    with pytest.raises(ValueError, match=match):
        SelectionConfig.from_dict(config)


def test_direct_config_and_post_construction_mutation_are_validated():
    with pytest.raises(ValueError, match="未知值"):
        SelectionConfig(directions=["incoming"])

    config = SelectionConfig()
    config.message_kinds.append("mystery")
    with pytest.raises(ValueError, match="未知值"):
        validate_selection(config)


def test_selection_returns_new_dataset_and_never_mutates_original():
    dataset = inventory_dataset()
    original_messages = list(dataset.messages)
    before = copy.deepcopy(dataset)

    selected = apply_selection(dataset, {"exclude_conversation_ids": ["g-marketing"]})
    assert dataset == before
    assert dataset.messages == original_messages
    assert selected is not dataset
    assert selected.messages is not dataset.messages
    assert selected.warnings is not dataset.warnings
    assert all(message not in selected.messages for message in dataset.messages if message.conversation_id == "g-marketing")

    selected.messages.pop()
    selected.warnings.append("只修改筛选结果")
    assert dataset == before
