"""Tests for the shared data model (Lead-owned)."""
from __future__ import annotations

from dataclasses import FrozenInstanceError, fields
from datetime import date, datetime

import pytest

import weanalyse
from weanalyse.anonymize import anonymize_dataset
from weanalyse.models import (
    CONVERSATION_KINDS,
    MESSAGE_KINDS,
    Dataset,
    MediaRef,
    Message,
    SourceInfo,
    dataset_date_range,
    filter_dataset,
    normalize_conversation_kind,
    normalize_message_kind,
    parse_date,
)


def _msg(ts: int, text: str = "hi", conv: str = "c1") -> Message:
    return Message(
        timestamp=ts,
        conversation_id=conv,
        conversation_name="测试会话",
        conversation_kind="friend",
        is_self=False,
        sender="朋友",
        kind="text",
        text=text,
    )


def _ds(messages: list[Message]) -> Dataset:
    return Dataset(messages=messages, source=SourceInfo(format="test", path="x", label="test"), warnings=["w"])


def test_version():
    assert weanalyse.__version__ == "2.2.0"


def test_kind_constants_are_consistent():
    assert "text" in MESSAGE_KINDS
    assert "system" in MESSAGE_KINDS
    assert set(CONVERSATION_KINDS) == {"friend", "group", "official", "unknown"}


def test_media_ref_contract_and_message_backward_compatible_construction():
    positional = (1, "wxid_chat", "会话", "friend", False, "朋友", "image", "正文")
    message = Message(*positional)
    assert message.media is None

    reference = MediaRef("wechat4", "D:/xwechat_files", "wxid_me", "wxid_chat", 7, 3, "message/0.db")
    assert reference.server_id == 0
    assert [field.name for field in fields(MediaRef)] == [
        "provider", "source_root", "account", "conversation_id", "local_id", "local_type", "shard", "server_id",
    ]
    assert not hasattr(reference, "__dict__")
    with pytest.raises(FrozenInstanceError):
        reference.shard = "other.db"

    assert Message(*positional, media=reference).media == reference


def test_anonymize_dataset_drops_private_media_reference():
    reference = MediaRef("wechat4", "private-root", "private-account", "c1", 7, 3, "private-shard")
    message = _msg(1)
    message.media = reference
    original = _ds([message])

    anonymized = anonymize_dataset(original)

    assert anonymized.messages[0].media is None
    assert original.messages[0].media == reference


def test_parse_date_accepts_iso_and_slash():
    assert parse_date("2025-01-02") == date(2025, 1, 2)
    assert parse_date("2025/01/02") == date(2025, 1, 2)
    assert parse_date(datetime(2025, 1, 2, 12, 30)) == date(2025, 1, 2)


@pytest.mark.parametrize("bad", ["", "2025-13-01", "2025-02-30", "not a date", "2025.01.02"])
def test_parse_date_rejects_bad_values(bad):
    with pytest.raises(ValueError):
        parse_date(bad)


def test_normalize_message_kind():
    assert normalize_message_kind("text") == "text"
    assert normalize_message_kind("表情包") == "sticker"
    assert normalize_message_kind("文本消息") == "text"
    assert normalize_message_kind("") == "other"
    assert normalize_message_kind("mystery") == "other"


def test_normalize_conversation_kind():
    assert normalize_conversation_kind("group") == "group"
    assert normalize_conversation_kind("群聊") == "group"
    assert normalize_conversation_kind("weird") == "unknown"


def test_filter_dataset_inclusive_local_day_boundary():
    # 2024-12-31 23:30 +08 and 2025-01-01 00:30 +08
    before = int(datetime(2024, 12, 31, 23, 30).astimezone().timestamp())
    # Construct using Asia/Shanghai explicitly without relying on machine tz.
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Shanghai")
    before = int(datetime(2024, 12, 31, 23, 30, tzinfo=tz).timestamp())
    after = int(datetime(2025, 1, 1, 0, 30, tzinfo=tz).timestamp())
    last = int(datetime(2025, 1, 2, 23, 59, tzinfo=tz).timestamp())
    ds = _ds([_msg(before), _msg(after), _msg(last)])
    out = filter_dataset(ds, start="2025-01-01", end="2025-01-01", timezone="Asia/Shanghai")
    assert [m.timestamp for m in out.messages] == [after]
    # original untouched and warnings copied
    assert len(ds.messages) == 3
    assert out.warnings == ["w"]
    assert out is not ds


def test_filter_dataset_only_start_and_only_end():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Shanghai")
    a = int(datetime(2025, 1, 1, 12, 0, tzinfo=tz).timestamp())
    b = int(datetime(2025, 2, 1, 12, 0, tzinfo=tz).timestamp())
    c = int(datetime(2025, 3, 1, 12, 0, tzinfo=tz).timestamp())
    ds = _ds([_msg(a), _msg(b), _msg(c)])
    assert [m.timestamp for m in filter_dataset(ds, start="2025-02-01", timezone="Asia/Shanghai").messages] == [b, c]
    assert [m.timestamp for m in filter_dataset(ds, end="2025-02-01", timezone="Asia/Shanghai").messages] == [a, b]
    assert filter_dataset(ds) is not ds  # returns a copy


def test_filter_dataset_start_after_end():
    ds = _ds([_msg(0)])
    with pytest.raises(ValueError):
        filter_dataset(ds, start="2025-02-01", end="2025-01-01")


def test_filter_dataset_unknown_timezone_raises():
    ds = _ds([_msg(0)])
    with pytest.raises(ValueError, match="时区"):
        filter_dataset(ds, start="2025-01-01", timezone="Moon/Base")


def test_dataset_date_range():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Shanghai")
    a = int(datetime(2025, 1, 1, 0, 30, tzinfo=tz).timestamp())
    b = int(datetime(2025, 12, 31, 23, 30, tzinfo=tz).timestamp())
    assert dataset_date_range(_ds([_msg(a), _msg(b)]), "Asia/Shanghai") == (date(2025, 1, 1), date(2025, 12, 31))
    assert dataset_date_range(_ds([])) is None


def test_dataset_sort_is_stable_and_returns_self():
    ds = _ds([_msg(10), _msg(5), _msg(5, conv="c2")])
    returned = ds.sort()
    assert returned is ds
    assert [m.timestamp for m in ds.messages] == [5, 5, 10]
