"""Tests for the synthetic legacy iOS demo generator (weanalyse.demo)."""
from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from datetime import date

import pytest

from weanalyse.analytics import analyze
from weanalyse.demo import generate_demo
from weanalyse.models import MESSAGE_KINDS, dataset_date_range
from weanalyse.sources import detect_format, load_dataset

CHAT_TABLE_RE = re.compile(r"^Chat_[0-9a-f]{32}$")


@pytest.fixture(scope="module")
def demo_out(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo-ios")
    start = time.perf_counter()
    result = generate_demo(out, seed=2025, quiet=True)
    elapsed = time.perf_counter() - start
    return {"out": out, "result": result, "elapsed": elapsed}


@pytest.fixture(scope="module")
def demo(demo_out):
    return load_dataset(demo_out["out"])


@pytest.fixture(scope="module")
def payload(demo):
    return analyze(demo, generated_at="2026-01-01T00:00:00+08:00")


def _legacy_get_name(blob: bytes) -> str:
    """Replica of WeAnalyse 1.0 basicTool.GetName blob decoding (read-only)."""
    namelength = bytearray(blob)[1]
    return bytearray(blob)[2:2 + namelength].decode("utf-8")


def test_generate_demo_structure_and_contact_blob_layout(demo_out):
    out = demo_out["out"]
    assert demo_out["result"] == out.resolve()
    assert {p.name for p in out.iterdir()} == {"MM.sqlite", "WCDB_Contact.sqlite"}

    conn = sqlite3.connect(out / "MM.sqlite")
    tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    conn.close()
    chat_tables = [name for name in tables if name.startswith("Chat_")]
    assert len(chat_tables) == 28
    assert all(CHAT_TABLE_RE.match(name) for name in chat_tables)
    assert len(set(chat_tables)) == 28

    contacts = sqlite3.connect(out / "WCDB_Contact.sqlite")
    rows = contacts.execute("SELECT userName, dbContactRemark FROM Friend").fetchall()
    contacts.close()
    assert len(rows) == 31
    names = {}
    for wxid, blob in rows:
        assert isinstance(blob, (bytes, bytearray)), wxid
        raw = bytes(blob)
        assert raw[1] == len(raw) - 2
        name = _legacy_get_name(raw)
        assert name and name == name.strip()
        assert name.encode("utf-8") == raw[2:2 + raw[1]]
        names[wxid] = name

    assert names["wxid_linxia2025"] == "林夏"
    assert names["10001@chatroom"] == "大学室友群"
    assert names["gh_weather2025"] == "城市天气"
    assert "妈妈" in names.values()
    assert len(set(names.values())) == 31

    # Each of the 28 conversation contacts hashes to an existing Chat_ table.
    for wxid in ["wxid_linxia2025", "10001@chatroom", "gh_weather2025"]:
        assert "Chat_" + hashlib.md5(wxid.encode("utf-8")).hexdigest() in chat_tables


def test_generate_demo_is_fast_and_has_valid_dates(demo_out, demo):
    assert demo_out["elapsed"] < 10.0
    assert detect_format(demo_out["out"]) == "legacy-ios"
    assert demo.source.format == "legacy-ios"
    assert demo.source.path == str(demo_out["out"])
    assert len(demo.messages) == 26180
    assert all(m.timestamp <= n.timestamp for m, n in zip(demo.messages, demo.messages[1:]))
    start, end = dataset_date_range(demo)
    assert start.isoformat() == "2025-01-01"
    assert end.isoformat() == "2025-12-31"


def test_demo_story_and_required_coverage(demo, payload):
    summary = payload["summary"]
    assert 22000 <= summary["total_messages"] <= 30000
    assert summary["total_messages"] == 26000
    assert summary["system_messages"] == 180
    assert summary["all_messages"] == 26180
    assert summary["days"] == 365
    assert summary["active_days"] == 345
    assert summary["friends"] == 20 >= 18
    assert summary["groups"] == 6 >= 5
    assert summary["official"] == 2 >= 2

    # One obvious peak day: 2025-12-31, and only that day reaches 300.
    assert summary["peak_day"] == {"date": "2025-12-31", "count": 430}
    assert summary["peak_day"]["count"] >= 300
    daily = {item["date"]: item["total"] for item in payload["time"]["daily"]}
    assert [day for day, total in daily.items() if total >= 300] == ["2025-12-31"]

    # Longest streak = Nov 17 .. Dec 31 = 45 days.
    assert summary["longest_streak"] == {"start": "2025-11-17", "end": "2025-12-31", "days": 45}

    # Golden hour around 22:00, plus a non-trivial late-night tail.
    assert summary["busiest_hour"] == 22
    hourly = {item["hour"]: item["total"] for item in payload["time"]["hourly"]}
    golden = hourly[22] + hourly[23]
    assert golden / summary["total_messages"] >= 0.18
    assert summary["late_night_messages"] > 0
    assert 0.04 <= summary["late_night_ratio"] <= 0.15

    # Workday vs weekend contrast and holiday / year-end peaks.
    weekday_totals = []
    weekend_totals = []
    for item in payload["time"]["daily"]:
        current = date.fromisoformat(item["date"])
        (weekday_totals if current.weekday() < 5 else weekend_totals).append(item["total"])
    weekday_avg = sum(weekday_totals) / len(weekday_totals)
    weekend_avg = sum(weekend_totals) / len(weekend_totals)
    assert weekday_avg > weekend_avg * 1.5

    average = summary["total_messages"] / summary["days"]
    spring = [daily[f"2025-01-{day:02d}"] for day in range(28, 32)] + [
        daily[f"2025-02-{day:02d}"] for day in range(1, 5)
    ]
    national = [daily[f"2025-10-{day:02d}"] for day in range(1, 8)]
    year_end = [daily["2025-12-29"], daily["2025-12-30"], daily["2025-12-31"]]
    assert sum(spring) / len(spring) > average * 1.3
    assert sum(national) / len(national) > average * 1.3
    assert sum(year_end) / len(year_end) > average * 2

    # Clear top contact and top group speaker.
    top_contacts = payload["relations"]["top_contacts"]
    assert top_contacts[0]["name"] == "林夏"
    assert top_contacts[1]["messages"] * 2 < top_contacts[0]["messages"]
    assert top_contacts[0]["share"] >= 0.15

    top_groups = payload["relations"]["top_groups"]
    assert top_groups[0]["name"] == "大学室友群"
    assert top_groups[0]["participants"] == 5
    speakers = payload["relations"]["group_speakers"][0]
    assert speakers["conversation"] == "大学室友群"
    assert speakers["speakers"][0]["name"] == "周航"
    assert speakers["speakers"][0]["messages"] > speakers["speakers"][1]["messages"]
    assert "我" in [item["name"] for item in speakers["speakers"]]

    # 40+ readable Chinese words, 哈哈 on top, and the three signature emoji.
    words = [item["word"] for item in payload["content"]["top_words"]]
    assert len(words) >= 40
    assert len([word for word in words if re.fullmatch(r"[\u4e00-\u9fff]{2,}", word)]) >= 40
    assert words[0] == "哈哈"
    emojis = [item["name"] for item in payload["content"]["top_emojis"]]
    assert emojis[:3] == ["[捂脸]", "[强]", "[玫瑰]"]
    assert payload["content"]["top_stickers"][0]["name"] == "猫猫震惊"
    assert payload["content"]["sticker_count"] > 1000

    # All 16 canonical kinds appear, including system and the appmsg subtypes.
    kinds = {message.kind for message in demo.messages}
    assert kinds == set(MESSAGE_KINDS)
    for kind in ("text", "image", "sticker", "voice", "video", "link", "location",
                 "call", "transfer", "system", "quote"):
        assert kind in kinds
    assert sum(1 for message in demo.messages if message.kind == "system") == 180
    assert any(message.kind == "system" and message.text == "撤回消息" for message in demo.messages)

    assert summary["unknown_direction"] == 0
    assert summary["sent"] > 0 and summary["received"] > 0
    assert all(message.sender and message.conversation_name for message in demo.messages)
    assert all(not message.sender.isspace() for message in demo.messages)

    highlight_ids = [item["id"] for item in payload["highlights"]]
    assert highlight_ids == [
        "peak-day", "golden-hour", "top-contact", "longest-chat-streak",
        "longest-streak", "top-word", "top-emoji",
    ]


def test_demo_contact_names_resolve_through_legacy_adapter(demo_out, demo):
    conn = sqlite3.connect(demo_out["out"] / "WCDB_Contact.sqlite")
    rows = conn.execute("SELECT userName, dbContactRemark FROM Friend").fetchall()
    conn.close()
    decoded = {wxid: _legacy_get_name(blob) for wxid, blob in rows}

    conversation_names = {message.conversation_name for message in demo.messages}
    assert "林夏" in conversation_names
    assert "大学室友群" in conversation_names
    assert "城市天气" in conversation_names
    assert "每日读诗" in conversation_names
    assert all(name in decoded.values() for name in conversation_names)

    linxia_table = "Chat_" + hashlib.md5(b"wxid_linxia2025").hexdigest()
    linxia_messages = [m for m in demo.messages if m.conversation_id == linxia_table]
    assert linxia_messages
    assert all(m.conversation_name == decoded["wxid_linxia2025"] == "林夏" for m in linxia_messages)
    assert all(m.conversation_kind == "friend" for m in linxia_messages)


def test_demo_is_deterministic_and_seed_sensitive(tmp_path):
    first = generate_demo(tmp_path / "a", seed=77, scale=0.08, quiet=True)
    second = generate_demo(tmp_path / "b", seed=77, scale=0.08, quiet=True)
    other = generate_demo(tmp_path / "c", seed=78, scale=0.08, quiet=True)

    a = load_dataset(first)
    b = load_dataset(second)
    c = load_dataset(other)
    assert a.messages == b.messages
    assert hashlib.sha256(repr(a.messages).encode("utf-8")).hexdigest() == hashlib.sha256(
        repr(b.messages).encode("utf-8")
    ).hexdigest()
    assert a.messages != c.messages
    assert a.source.format == "legacy-ios"


def test_demo_scale_days_and_printed_summary(tmp_path, capsys):
    small = generate_demo(tmp_path / "small", seed=7, scale=0.1, quiet=True)
    small_ds = load_dataset(small)
    assert len(small_ds.messages) == 2600 + 18  # non-system budget + ~10% system

    short = generate_demo(tmp_path / "short", seed=7, days=30, scale=0.5, quiet=True)
    short_ds = load_dataset(short)
    start, end = dataset_date_range(short_ds)
    assert start.isoformat() == "2025-01-01"
    assert end <= date(2025, 1, 30)
    assert 500 < len(short_ds.messages) < 3000

    printed = generate_demo(tmp_path / "printed", seed=7, days=30, scale=0.05)
    captured = capsys.readouterr().out
    assert printed == (tmp_path / "printed").resolve()
    assert "已生成合成演示数据" in captured
    assert "消息：" in captured
    assert "峰值日" in captured

    with pytest.raises(ValueError):
        generate_demo(tmp_path / "bad", scale=0)
    with pytest.raises(ValueError):
        generate_demo(tmp_path / "bad2", days=0)
