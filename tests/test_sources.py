"""Tests for weanalyse.sources: the four adapters, detection and WIF."""
from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from weanalyse.models import Dataset, Message, SourceInfo
from weanalyse.sources import (
    FORMAT_LABELS,
    SUPPORTED_FORMATS,
    SourceError,
    detect_format,
    load_dataset,
    wechatmsg_csv,
    write_interchange,
)
from weanalyse.sources.legacy_ios import decode_remark

# ---------------------------------------------------------------------------
# Shared builders
# ---------------------------------------------------------------------------


def _chat(wxid: str) -> str:
    return "Chat_" + hashlib.md5(wxid.encode("utf-8")).hexdigest()


def _blob(name: str) -> bytes:
    raw = name.encode("utf-8")
    return bytes([0x0A, len(raw)]) + raw


def _make_contacts(path: Path, pairs: list[tuple[str, str]]) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE Friend (userName TEXT PRIMARY KEY, type INTEGER, dbContactRemark BLOB, "
        "dbContactProfile BLOB, dbContactChatRoom TEXT)"
    )
    conn.executemany(
        "INSERT INTO Friend VALUES (?, ?, ?, ?, ?)",
        [(wxid, 1, _blob(name), b"", "") for wxid, name in pairs],
    )
    conn.commit()
    conn.close()


def _make_table(conn: sqlite3.Connection, table: str, rows: list[tuple], columns=("Type", "CreateTime", "Message", "Des")) -> None:
    cols = ", ".join('"' + c + '"' for c in columns)
    conn.execute('CREATE TABLE "' + table.replace('"', '""') + '" (' + cols + ")")
    if rows:
        conn.executemany(
            'INSERT INTO "' + table.replace('"', '""') + '" VALUES (' + ", ".join("?" for _ in columns) + ")",
            rows,
        )


_T0 = int(datetime(2025, 1, 1, 8, 0, 0).timestamp())


def _seed_legacy(tmp_path: Path) -> dict:
    """Create a tiny but feature-complete legacy iOS fixture."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    contacts = tmp_path / "WCDB_Contact.sqlite"
    _make_contacts(
        contacts,
        [
            ("wxid_friend_a", "小夏"),
            ("wxid_member_b", "阿航"),
            ("9001@chatroom", "测试群"),
            ("gh_test", "测试号"),
        ],
    )
    mm = tmp_path / "MM.sqlite"
    conn = sqlite3.connect(mm)
    friend_rows = [
        (1, _T0, "早上好", 0),
        (1, _T0 + 60, "早呀", 1),
        (3, _T0 + 120, '<msg><img md5="abc"/></msg>', 1),
        (34, _T0 + 180, '<msg><voicemsg voicelength="5" /></msg>', 1),
        (43, _T0 + 240, '<msg><videomsg md5="v1"/></msg>', 1),
        (62, _T0 + 300, '<msg><videomsg md5="v2"/></msg>', 1),
        (47, _T0 + 360, '<msg><emoji md5="e" desc="猫猫震惊"/></msg>', 1),
        (48, _T0 + 420, '<msg><location poiname="公园" label="公园"/></msg>', 1),
        (49, _T0 + 480, '<msg><appmsg><title>好文章</title><type>5</type></appmsg></msg>', 1),
        (49, _T0 + 540, '<msg><appmsg><title>¥88.00</title><type>2000</type></appmsg></msg>', 0),
        (49, _T0 + 600, '<msg><appmsg><title>恭喜发财</title><type>2001</type></appmsg></msg>', 1),
        (49, _T0 + 660, '<msg><appmsg><title>原话</title><type>57</type></appmsg></msg>', 1),
        (49, _T0 + 720, '<msg><appmsg><title>周报.docx</title><type>6</type></appmsg></msg>', 1),
        (49, _T0 + 780, '<msg><appmsg><title>打车</title><type>33</type></appmsg></msg>', 1),
        (49, _T0 + 840, '<msg><appmsg><title>坏子类型</title><type>9999</type></appmsg></msg>', 1),
        (50, _T0 + 900, '<msg><voip/></msg>', 1),
        (42, _T0 + 960, '<msg><card nickname="小王"/></msg>', 1),
        (10000, _T0 + 1020, "你已添加了测试好友，现在可以开始聊天了。", 1),
        (10002, _T0 + 1080, "小夏撤回了一条消息", 1),
        (1000, _T0 + 1140, "阿航 拍了拍 我", 1),
        (7777, _T0 + 1200, '<msg><img md5="x"/></msg>', 1),
        (8888, _T0 + 1260, "未知内容", 1),
        (1, "not-a-time", "坏时间", 1),
        (1, _T0 + 1320, "补充一句", 1),
    ]
    _make_table(conn, _chat("wxid_friend_a"), friend_rows)
    _make_table(
        conn,
        _chat("9001@chatroom"),
        [
            (1, _T0 + 2000, "wxid_member_b:\n群里好", 1),
            (1, _T0 + 2060, "阿航:中文前缀", 1),
            (1, _T0 + 2120, "未知成员:冒号前缀", 1),
            (3, _T0 + 2180, '<msg fromusername="wxid_member_b"><img md5="q"/></msg>', 1),
            (47, _T0 + 2240, "<msg fromusername='wxid_member_b'><emoji md5='e' desc='熊猫头'/></msg>", 1),
            (1, _T0 + 2300, "我发的群消息", 0),
            (10000, _T0 + 2360, "阿航邀请小夏加入了群聊", 1),
        ],
    )
    _make_table(conn, _chat("gh_test"), [(1, _T0 + 3000, "每日一句", 1)])
    _make_table(conn, _chat("wxid_ghost"), [(1, _T0 + 4000, "陌生人消息", 1)])
    # Missing required columns -> warning, skipped.
    _make_table(conn, _chat("wxid_badcol"), [(1, _T0 + 5000)], columns=("Type", "CreateTime"))
    # Invalid Chat_ name -> warning, ignored.
    _make_table(conn, "Chat_not_hex", [(1, _T0 + 6000, "忽略我", 1)])
    conn.commit()
    conn.close()
    return {"mm": mm, "contacts": contacts}


def _by_text(messages: list[Message], text: str) -> Message:
    matches = [message for message in messages if message.text == text]
    assert matches, "no message with text " + repr(text)
    return matches[0]


# ---------------------------------------------------------------------------
# detect_format
# ---------------------------------------------------------------------------


def test_detect_format_unknown_and_missing(tmp_path):
    assert detect_format(tmp_path / "nope") == "unknown"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert detect_format(empty) == "unknown"
    junk = tmp_path / "notes.txt"
    junk.write_text("hello", encoding="utf-8")
    assert detect_format(junk) == "unknown"
    assert detect_format(junk / "child") == "unknown"
    assert SUPPORTED_FORMATS == ("legacy-ios", "wda-json", "wechatmsg-csv", "weanalyse", "wechat4")
    assert set(FORMAT_LABELS) == set(SUPPORTED_FORMATS)
    assert all(FORMAT_LABELS[name].strip() for name in SUPPORTED_FORMATS)


def test_detect_format_legacy_dir_and_single_file(tmp_path):
    fixture = _seed_legacy(tmp_path)
    assert detect_format(tmp_path) == "legacy-ios"
    assert detect_format(fixture["mm"]) == "legacy-ios"
    assert detect_format(fixture["contacts"]) == "legacy-ios"


# ---------------------------------------------------------------------------
# legacy-ios
# ---------------------------------------------------------------------------


def test_legacy_ios_parses_all_message_rules(tmp_path):
    _seed_legacy(tmp_path)
    dataset = load_dataset(tmp_path)

    assert dataset.source.format == "legacy-ios"
    assert dataset.source.path == str(tmp_path)
    assert dataset.source.label == "iOS 旧版备份 · MM.sqlite"
    assert dataset.source.note

    messages = dataset.messages
    assert len(messages) == 32
    assert all(messages[i].timestamp <= messages[i + 1].timestamp for i in range(len(messages) - 1))

    # Friend one-to-one
    first = _by_text(messages, "早上好")
    assert first.is_self is True and first.sender == "我" and first.kind == "text"
    assert first.conversation_name == "小夏" and first.conversation_kind == "friend"
    assert first.conversation_id == _chat("wxid_friend_a")
    assert first.timestamp == _T0

    reply = _by_text(messages, "早呀")
    assert reply.is_self is False and reply.sender == "小夏"

    # Numeric type mapping
    expected_kind_text = {
        "图片": ("image", "图片"),
        "语音 5 秒": ("voice", "语音 5 秒"),
        "猫猫震惊": ("sticker", "猫猫震惊"),
        "位置：公园": ("location", "位置：公园"),
        "好文章": ("link", "好文章"),
        "转账 ¥88.00": ("transfer", "转账 ¥88.00"),
        "红包：恭喜发财": ("redpacket", "红包：恭喜发财"),
        "引用：原话": ("quote", "引用：原话"),
        "文件：周报.docx": ("file", "文件：周报.docx"),
        "小程序：打车": ("applet", "小程序：打车"),
        "通话": ("call", "通话"),
        "名片：小王": ("card", "名片：小王"),
        "坏子类型": ("link", "坏子类型"),
    }
    for text, (kind, stored) in expected_kind_text.items():
        message = _by_text(messages, text)
        assert message.kind == kind, text
        assert message.text == stored
    assert sum(1 for m in messages if m.kind == "video") == 2

    # Content sniffing for unknown numeric types
    sniffed = next(m for m in messages if m.timestamp == _T0 + 1200)
    assert sniffed.kind == "image"
    other = next(m for m in messages if m.timestamp == _T0 + 1260)
    assert other.kind == "other" and other.text == "未知内容"

    # System messages & recall
    added = _by_text(messages, "你已添加了测试好友，现在可以开始聊天了。")
    assert added.kind == "system" and added.is_self is None and added.sender == "系统"
    recall = _by_text(messages, "撤回消息")
    assert recall.kind == "system" and recall.is_self is None and recall.sender == "系统"
    pat = _by_text(messages, "阿航 拍了拍 我")
    assert pat.kind == "system"
    join = _by_text(messages, "阿航邀请小夏加入了群聊")
    assert join.kind == "system"

    # Group sender parsing: wxid prefix, Chinese prefix, XML attrs, self
    group_msg = _by_text(messages, "群里好")
    assert group_msg.conversation_kind == "group"
    assert group_msg.conversation_name == "测试群"
    assert group_msg.sender == "阿航" and group_msg.is_self is False
    assert _by_text(messages, "中文前缀").sender == "阿航"
    assert _by_text(messages, "冒号前缀").sender == "未知成员"
    attr_img = next(m for m in messages if m.timestamp == _T0 + 2180)
    assert attr_img.kind == "image" and attr_img.sender == "阿航"
    attr_sticker = next(m for m in messages if m.timestamp == _T0 + 2240)
    assert attr_sticker.kind == "sticker" and attr_sticker.sender == "阿航" and attr_sticker.text == "熊猫头"
    my_group = _by_text(messages, "我发的群消息")
    assert my_group.is_self is True and my_group.sender == "我"

    # Official & unknown contact fallback
    official = _by_text(messages, "每日一句")
    assert official.conversation_kind == "official" and official.conversation_name == "测试号"
    assert official.sender == "测试号" and official.is_self is False
    ghost = _by_text(messages, "陌生人消息")
    assert ghost.conversation_kind == "unknown"
    assert ghost.conversation_name == _chat("wxid_ghost")
    assert ghost.sender == _chat("wxid_ghost")

    # Bad-time row skipped, missing column table skipped, invalid name ignored
    assert all(m.text != "坏时间" for m in messages)
    assert _by_text(messages, "补充一句").timestamp == _T0 + 1320
    assert any("跳过 1 条时间无法解析" in w for w in dataset.warnings)
    assert any("缺少列" in w for w in dataset.warnings)
    assert any("Chat_not_hex" in w for w in dataset.warnings)
    assert any("未收录的数字类型" in w for w in dataset.warnings)

    # All 16 canonical kinds are represented in this fixture.
    kinds = {m.kind for m in messages}
    assert len(kinds) == 16


def test_legacy_ios_without_contacts_still_works(tmp_path):
    fixture = _seed_legacy(tmp_path)
    only_mm = tmp_path / "no_contacts"
    only_mm.mkdir()
    (only_mm / "MM.sqlite").write_bytes(fixture["mm"].read_bytes())
    dataset = load_dataset(only_mm)
    assert len(dataset.messages) == 32
    assert all(m.conversation_kind == "unknown" for m in dataset.messages)
    assert all(m.conversation_name == m.conversation_id for m in dataset.messages)
    assert any("未找到联系人库" in w for w in dataset.warnings)
    assert all(m.sender for m in dataset.messages)


def test_legacy_ios_readonly_and_single_file_input(tmp_path):
    fixture = _seed_legacy(tmp_path)
    before = hashlib.sha256(fixture["mm"].read_bytes()).hexdigest()
    single = load_dataset(fixture["mm"])
    assert single.source.path == str(fixture["mm"])
    assert len(single.messages) == 32
    after = hashlib.sha256(fixture["mm"].read_bytes()).hexdigest()
    assert before == after
    with pytest.raises(SourceError) as excinfo:
        load_dataset(fixture["contacts"])
    assert "WCDB_Contact.sqlite" in str(excinfo.value)


def test_legacy_ios_table_name_injection_is_ignored(tmp_path):
    contacts = tmp_path / "WCDB_Contact.sqlite"
    _make_contacts(contacts, [("wxid_friend_a", "小夏")])
    mm = tmp_path / "MM.sqlite"
    conn = sqlite3.connect(mm)
    _make_table(conn, _chat("wxid_friend_a"), [(1, _T0, "正常消息", 0)])
    evil = 'Chat_' + "a" * 32 + '"; DROP TABLE Friend;--'
    conn.execute('CREATE TABLE "' + evil.replace('"', '""') + '" ("Type" INTEGER, "CreateTime" INTEGER, "Message" TEXT, "Des" INTEGER)')
    conn.execute('INSERT INTO "' + evil.replace('"', '""') + '" VALUES (1, ?, ?, 1)', (_T0, "有毒"))
    conn.commit()
    conn.close()
    dataset = load_dataset(tmp_path)
    assert [m.text for m in dataset.messages] == ["正常消息"]
    assert any("不符合 Chat_" in w for w in dataset.warnings)


def test_decode_remark_handles_none_str_bytes_and_varint():
    assert decode_remark(None) == ""
    assert decode_remark("备注名") == "备注名"
    assert decode_remark(_blob("林夏")) == "林夏"
    assert decode_remark(bytearray(_blob("测试群"))) == "测试群"
    assert decode_remark("林夏".encode("utf-8")) == "林夏"
    assert decode_remark(b"\xff\xfe\xfa") == ""
    assert decode_remark(b"") == ""

    long_name = "长" * 66
    raw = long_name.encode("utf-8")
    assert len(raw) == 198
    varint_blob = b"\x0a" + bytes([0x80 | (len(raw) & 0x7F), len(raw) >> 7]) + raw
    assert decode_remark(varint_blob) == long_name


def test_legacy_ios_contact_remark_fallback(tmp_path):
    contacts = tmp_path / "WCDB_Contact.sqlite"
    conn = sqlite3.connect(contacts)
    conn.execute("CREATE TABLE Friend (userName TEXT, dbContactRemark BLOB)")
    conn.executemany(
        "INSERT INTO Friend VALUES (?, ?)",
        [("wxid_no_remark", None), ("wxid_bad_blob", b"\xff\xfe\xfa"), ("wxid_str_remark", "字符串备注")],
    )
    conn.commit()
    conn.close()
    conn = sqlite3.connect(tmp_path / "MM.sqlite")
    for wxid, text in (("wxid_no_remark", "无备注"), ("wxid_bad_blob", "坏备注"), ("wxid_str_remark", "字符串备注消息")):
        _make_table(conn, _chat(wxid), [(1, _T0, text, 1)])
    conn.commit()
    conn.close()
    dataset = load_dataset(tmp_path)
    names = {m.text: m.conversation_name for m in dataset.messages}
    assert names["无备注"] == "wxid_no_remark"
    assert names["坏备注"] == "wxid_bad_blob"
    assert names["字符串备注消息"] == "字符串备注"


# ---------------------------------------------------------------------------
# wda-json
# ---------------------------------------------------------------------------


def test_wda_json_bare_messages_default_to_friend(tmp_path):
    path = tmp_path / "bare.json"
    path.write_text(
        json.dumps({"messages": [{"createTime": 1735689600, "isSent": False, "renderType": "text", "content": "嗨"}]}),
        encoding="utf-8",
    )
    dataset = load_dataset(path)
    message = dataset.messages[0]
    assert message.conversation_kind == "friend"
    assert message.conversation_name == "bare"
    assert message.sender == "bare"


def _wda_doc() -> dict:
    return {
        "schemaVersion": 1,
        "conversation": {"username": "9001@chatroom", "displayName": "测试群", "isGroup": True},
        "messages": [
            {"createTime": 1735689600, "isSent": True, "senderDisplayName": "我", "renderType": "text", "content": "大家好"},
            {"createTime": 1735689660, "isSent": False, "senderDisplayName": "阿航", "renderType": "text", "content": "你好"},
            {"createTime": 1735689720, "isSent": False, "senderUsername": "wxid_member", "renderType": "image", "content": ""},
            {"createTime": 1735689780, "isSent": False, "senderDisplayName": "阿航", "renderType": "voice", "content": "语音内容"},
            {"createTime": 1735689840, "isSent": False, "senderDisplayName": "阿航", "renderType": "video", "content": "视频"},
            {"createTime": 1735689900, "isSent": False, "senderDisplayName": "阿航", "renderType": "emoji", "content": "[捂脸]"},
            {"createTime": 1735689960, "isSent": False, "senderDisplayName": "阿航", "renderType": "link", "content": "文章", "title": "文章标题"},
            {"createTime": 1735690020, "isSent": False, "senderDisplayName": "阿航", "renderType": "location", "content": "公园"},
            {"createTime": 1735690080, "isSent": False, "senderDisplayName": "阿航", "renderType": "card", "content": "名片"},
            {"createTime": 1735690140, "isSent": False, "senderDisplayName": "阿航", "renderType": "call", "content": "通话"},
            {"createTime": 1735690200, "isSent": False, "senderDisplayName": "阿航", "renderType": "file", "content": "文件"},
            {"createTime": 1735690260, "isSent": False, "senderDisplayName": "阿航", "renderType": "transfer", "content": "转账"},
            {"createTime": 1735690320, "isSent": False, "senderDisplayName": "阿航", "renderType": "redpacket", "content": "红包"},
            {"createTime": 1735690380, "isSent": False, "senderDisplayName": "阿航", "renderType": "quote", "content": "引用"},
            {"createTime": 1735690440, "isSent": False, "senderDisplayName": "阿航", "renderType": "applet", "content": "小程序"},
            {"createTime": 1735690500, "isSent": False, "senderDisplayName": "阿航", "renderType": "miniProgram", "content": "小程序2"},
            {"createTime": 1735690560, "isSent": False, "senderDisplayName": "阿航", "renderType": "chatHistory", "content": "聊天记录"},
            {"createTime": 1735690620, "isSent": True, "renderType": "system", "content": "你撤回了一条消息"},
            {"createTime": 1735690680, "isSent": False, "senderDisplayName": "阿航", "renderType": "mysteryRender", "type": 3, "content": "图片"},
            {"createTime": 1735690740, "isSent": False, "senderDisplayName": "阿航", "type": "语音", "content": "语音"},
            {"createTime": 1735690800, "isSent": False, "senderDisplayName": "阿航", "renderType": "text", "title": "标题兜底"},
            {"createTime": "not a time", "isSent": False, "senderDisplayName": "阿航", "renderType": "text", "content": "坏时间"},
        ],
    }


def test_wda_json_kinds_senders_and_times(tmp_path):
    path = tmp_path / "messages.json"
    path.write_text(json.dumps(_wda_doc(), ensure_ascii=False), encoding="utf-8")
    assert detect_format(path) == "wda-json"
    assert detect_format(tmp_path) == "wda-json"
    dataset = load_dataset(path)
    assert dataset.source.format == "wda-json"
    messages = dataset.messages
    assert len(messages) == 21

    by_text = {m.text: m for m in messages}
    assert by_text["大家好"].is_self is True and by_text["大家好"].sender == "我"
    assert by_text["你好"].is_self is False and by_text["你好"].sender == "阿航"
    assert by_text["大家好"].conversation_kind == "group"
    assert by_text["大家好"].conversation_name == "测试群"
    assert by_text["大家好"].conversation_id == "9001@chatroom"

    expected = {
        "你好": "text", "[捂脸]": "sticker", "文章": "link", "公园": "location",
        "名片": "card", "通话": "call", "文件": "file", "转账": "transfer",
        "红包": "redpacket", "引用": "quote", "小程序": "applet", "小程序2": "applet",
        "聊天记录": "other", "语音": "voice",
    }
    for text, kind in expected.items():
        assert by_text[text].kind == kind, (text, by_text[text].kind)
    images = [m for m in messages if m.kind == "image"]
    assert len(images) == 2
    assert any(m.text == "图片" for m in images)
    assert any(m.sender == "wxid_member" for m in images)
    assert by_text["视频"].kind == "video"
    assert by_text["标题兜底"].kind == "text"

    system = next(m for m in messages if m.kind == "system")
    assert system.sender == "系统" and system.is_self is None
    assert any("坏时间" not in m.text for m in messages)
    assert all(m.text != "坏时间" for m in messages)
    assert any("跳过 1 条时间无法解析" in w for w in dataset.warnings)

    # createTime epoch → exact value; createTimeText is covered separately below.
    assert by_text["大家好"].timestamp == 1735689600


def test_wda_json_single_chat_sender_fallback_and_time_text(tmp_path):
    doc = {
        "schemaVersion": 1,
        "conversation": {"username": "wxid_linxia", "displayName": "林夏", "isGroup": False},
        "messages": [
            {"createTimeText": "2025-01-01 08:00:00", "isSent": True, "renderType": "text", "content": "在吗"},
            {"createTimeText": "2025-01-01 08:01:00", "isSent": False, "renderType": "text", "content": "在的"},
            {"createTimeText": "2025-01-01 08:02:00", "renderType": "text", "content": "没有 isSent"},
        ],
    }
    path = tmp_path / "linxia.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    dataset = load_dataset(path)
    assert dataset.source.format == "wda-json"
    messages = dataset.messages
    assert [m.sender for m in messages] == ["我", "林夏", "林夏"]
    assert messages[1].is_self is False
    assert messages[2].is_self is None
    assert messages[0].timestamp == int(datetime.strptime("2025-01-01 08:00:00", "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("Asia/Shanghai")).timestamp())
    assert messages[1].conversation_kind == "friend"
    assert any("缺少 isSent" in w for w in dataset.warnings)


def test_wda_json_aggregate_and_zip(tmp_path):
    aggregate = {
        "schemaVersion": 1,
        "conversations": [
            {
                "username": "wxid_linxia",
                "displayName": "林夏",
                "isGroup": False,
                "messages": [
                    {"createTime": 1735689600, "isSent": True, "renderType": "text", "content": "你好"},
                    {"createTime": 1735689660, "isSent": False, "renderType": "text", "content": "嗨"},
                ],
            },
            {
                "username": "gh_news",
                "displayName": "每日新闻",
                "isGroup": False,
                "messages": [
                    {"createTime": 1735689720, "isSent": False, "renderType": "text", "content": "今日要闻"},
                ],
            },
        ],
    }
    folder = tmp_path / "wda_dir"
    folder.mkdir()
    (folder / "all.json").write_text(json.dumps(aggregate, ensure_ascii=False), encoding="utf-8")
    (folder / "broken.json").write_text("{not json", encoding="utf-8")
    (folder / "unrelated.json").write_text(json.dumps({"hello": "world"}), encoding="utf-8")
    assert detect_format(folder) == "wda-json"
    dataset = load_dataset(folder)
    assert len(dataset.messages) == 3
    assert {m.conversation_name for m in dataset.messages} == {"林夏", "每日新闻"}
    assert next(m for m in dataset.messages if m.conversation_name == "每日新闻").conversation_kind == "official"
    assert any("无法解析的 JSON" in w for w in dataset.warnings)
    assert any("不含有 messages" in w for w in dataset.warnings)

    zpath = tmp_path / "wda.zip"
    with zipfile.ZipFile(zpath, "w") as archive:
        archive.write(folder / "all.json", "export/all.json")
        archive.writestr("export/media/pic.jpg", b"fake image bytes")
    assert detect_format(zpath) == "wda-json"
    zds = load_dataset(zpath)
    assert len(zds.messages) == 3
    assert zds.source.path == str(zpath)
    assert zds.source.format == "wda-json"


def test_wda_json_metadata_plus_top_level_messages(tmp_path):
    doc = {
        "schemaVersion": 1,
        "conversations": [
            {"username": "wxid_linxia", "displayName": "林夏", "isGroup": False},
            {"username": "9001@chatroom", "displayName": "测试群", "isGroup": True},
        ],
        "messages": [
            {"createTime": 1735689600, "isSent": False, "conversationUsername": "wxid_linxia", "renderType": "text", "content": "林夏消息"},
            {"createTime": 1735689660, "isSent": False, "conversationUsername": "9001@chatroom", "senderDisplayName": "阿航", "renderType": "text", "content": "群消息"},
        ],
    }
    path = tmp_path / "agg.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    dataset = load_dataset(path)
    assert {m.conversation_name for m in dataset.messages} == {"林夏", "测试群"}
    group = next(m for m in dataset.messages if m.conversation_kind == "group")
    assert group.sender == "阿航"
    single = next(m for m in dataset.messages if m.conversation_kind == "friend")
    assert single.sender == "林夏"


# ---------------------------------------------------------------------------
# wechatmsg-csv
# ---------------------------------------------------------------------------


def _write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


_OLD_HEADER = [
    "localId", "TalkerId", "Type", "SubType", "IsSender", "CreateTime", "Status",
    "StrContent", "StrTime", "Remark", "NickName", "Sender",
]


def test_wechatmsg_csv_old_columns(tmp_path):
    rows = [
        ["1", "wxid_linxia", "1", "", "1", "1735689600", "2", "早上好", "2025-01-01 08:00:00", "林夏", "夏夏", "我"],
        ["2", "wxid_linxia", "1", "", "0", "1735689660", "2", "早呀", "2025-01-01 08:01:00", "林夏", "夏夏", "林夏"],
        ["3", "wxid_linxia", "3", "", "0", "1735689720", "2", "[图片]", "2025-01-01 08:02:00", "林夏", "夏夏", "林夏"],
        ["4", "wxid_linxia", "49", "2000", "1", "1735689780", "2", "[转账] ¥88", "2025-01-01 08:03:00", "林夏", "夏夏", "我"],
        ["5", "wxid_linxia", "1", "", "0", "1735689840000", "2", "毫秒时间", "", "林夏", "夏夏", "林夏"],
        ["6", "wxid_linxia", "1", "", "0", "1735689900", "2", "只有 epoch", "2025/01/01 08:05:00", "林夏", "夏夏", "林夏"],
    ]
    path = tmp_path / "林夏.csv"
    _write_csv(path, _OLD_HEADER, rows)
    assert detect_format(path) == "wechatmsg-csv"
    dataset = load_dataset(path)
    assert dataset.source.format == "wechatmsg-csv"
    messages = dataset.messages
    assert len(messages) == 6
    assert messages[0].conversation_name == "林夏"
    assert messages[0].conversation_id == "wxid_linxia"
    assert messages[0].conversation_kind == "friend"
    assert messages[0].is_self is True and messages[0].sender == "我"
    assert messages[1].is_self is False and messages[1].sender == "林夏"
    assert messages[2].kind == "image"
    assert messages[3].kind == "transfer"
    assert messages[0].timestamp == int(
        datetime.strptime("2025-01-01 08:00:00", "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=ZoneInfo("Asia/Shanghai")
        ).timestamp()
    )
    assert messages[4].timestamp == 1735689840
    assert messages[5].timestamp == int(datetime.strptime("2025/01/01 08:05:00", "%Y/%m/%d %H:%M:%S").replace(tzinfo=ZoneInfo("Asia/Shanghai")).timestamp())
    assert dataset.warnings == []


def test_wechatmsg_csv_single_aggregate_file_splits_every_talker(tmp_path):
    path = tmp_path / "messages.csv"
    rows = [
        ["1", "wxid_a", "1", "", "0", "1735689600", "2", "甲收到", "2025-01-01 08:00:00", "阿甲", "甲", "阿甲"],
        ["2", "wxid_a", "1", "", "1", "1735689601", "2", "甲发出", "2025-01-01 08:00:01", "阿甲", "甲", "我"],
        ["3", "wxid_b", "1", "", "0", "1735689602", "2", "乙收到", "2025-01-01 08:00:02", "阿乙", "乙", "阿乙"],
        ["4", "9001@chatroom", "1", "", "0", "1735689603", "2", "群消息", "2025-01-01 08:00:03", "测试群", "群", "群友"],
        ["5", "", "1", "", "0", "1735689604", "2", "无ID", "2025-01-01 08:00:04", "", "", "某人"],
    ]
    _write_csv(path, _OLD_HEADER, rows)

    dataset = load_dataset(path, format="wechatmsg-csv")
    by_text = {message.text: message for message in dataset.messages}
    assert {message.conversation_id for message in dataset.messages if message.text != "无ID"} == {
        "wxid_a", "wxid_b", "9001@chatroom",
    }
    assert by_text["甲收到"].conversation_name == "阿甲"
    assert by_text["甲发出"].is_self is True
    assert by_text["乙收到"].conversation_name == "阿乙"
    assert by_text["群消息"].conversation_kind == "group"
    assert by_text["群消息"].conversation_name == "测试群"
    assert by_text["无ID"].conversation_id.startswith("messages-missing-talker-")
    assert dataset.source.note == "1 个 CSV 文件 · 4 个会话"


def test_blank_talkers_from_same_named_aggregate_files_stay_separate(tmp_path):
    for folder, text in (("a", "blank-A"), ("b", "blank-B")):
        directory = tmp_path / folder
        directory.mkdir()
        _write_csv(directory / "messages.csv", _OLD_HEADER, [
            ["1", "wxid_" + folder, "1", "", "0", "1735689600", "2", "known-" + folder, "2025-01-01 08:00:00", folder, folder, folder],
            ["2", "", "1", "", "0", "1735689601", "2", text, "2025-01-01 08:00:01", "", "", "unknown"],
        ])

    dataset = load_dataset(tmp_path)
    blank_ids = {message.conversation_id for message in dataset.messages if message.text.startswith("blank-")}
    assert len(blank_ids) == 2
    assert all("missing-talker" in conversation_id for conversation_id in blank_ids)


def test_blank_talker_id_is_stable_across_zip_extractions(tmp_path):
    csv_path = tmp_path / "messages.csv"
    _write_csv(csv_path, _OLD_HEADER, [
        ["1", "wxid_known", "1", "", "0", "1735689600", "2", "known", "2025-01-01 08:00:00", "known", "known", "known"],
        ["2", "", "1", "", "0", "1735689601", "2", "blank", "2025-01-01 08:00:01", "", "", "unknown"],
    ])
    archive = tmp_path / "memo.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.write(csv_path, "nested/messages.csv")

    def blank_id():
        dataset = load_dataset(archive)
        return next(message.conversation_id for message in dataset.messages if message.text == "blank")

    assert blank_id() == blank_id()


@pytest.mark.parametrize(("timezone", "expected"), [
    ("Asia/Shanghai", 1735689600),
    ("UTC", 1735718400),
])
def test_wechatmsg_csv_naive_time_uses_requested_timezone(tmp_path, timezone, expected):
    path = tmp_path / "林夏.csv"
    rows = [["1", "wxid_linxia", "1", "", "1", "1735689600", "2", "早上好", "2025-01-01 08:00:00", "林夏", "夏夏", "我"]]
    _write_csv(path, _OLD_HEADER, rows)
    dataset = load_dataset(path, timezone=timezone)
    assert dataset.messages[0].timestamp == expected


def test_wechatmsg_csv_header_reads_bounded_prefix_without_read_bytes(tmp_path, monkeypatch):
    # End the 64 KiB prefix after the first byte of a UTF-8 character.  The
    # incremental decoder must not mistake that incomplete tail for GB18030.
    prefix = "\ufeff类型,发送人,时间,内容,".encode("utf-8")
    padding_size = 64 * 1024 - len(prefix) - 1
    path = tmp_path / "bounded.csv"
    path.write_bytes(prefix + b"a" * padding_size + "汉".encode("utf-8") + b"\r\n")

    def reject_read_bytes(*args, **kwargs):
        raise AssertionError("read_csv_header must not read the whole file")

    monkeypatch.setattr(Path, "read_bytes", reject_read_bytes)
    header = wechatmsg_csv.read_csv_header(path)
    assert header[:4] == ["类型", "发送人", "时间", "内容"]
    assert header[4] == "a" * padding_size


def test_wechatmsg_csv_streams_gb18030_quoted_newlines_and_blank_rows(tmp_path, monkeypatch):
    path = tmp_path / "林夏.csv"
    with path.open("w", encoding="gb18030", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(_OLD_HEADER)
        writer.writerow(
            ["1", "wxid_linxia", "1", "", "1", "1735689600", "2", "第一行\n第二行, 含逗号",
             "2025-01-01 08:00:00", "林夏", "夏夏", "我"]
        )
        writer.writerow([])
        writer.writerow(
            ["2", "wxid_linxia", "1", "", "0", "1735689660", "2", "下一条",
             "2025-01-01 08:01:00", "林夏", "夏夏", "林夏"]
        )

    def reject_read_bytes(*args, **kwargs):
        raise AssertionError("CSV loading must not use Path.read_bytes")

    monkeypatch.setattr(Path, "read_bytes", reject_read_bytes)
    assert wechatmsg_csv.read_csv_header(path) == _OLD_HEADER
    dataset = load_dataset(path)
    assert [message.text for message in dataset.messages] == ["第一行\n第二行, 含逗号", "下一条"]


def test_wechatmsg_csv_group_and_new_chinese_columns(tmp_path):
    new_header = ["消息ID", "类型", "发送人", "时间", "内容", "备注", "昵称", "更多信息"]
    lx_rows = [
        ["1", "文本", "阿明", "2025-02-01 21:30:00", "新年快乐", "林夏", "夏夏", ""],
        ["2", "文本", "林夏", "2025-02-01 21:31:00", "新年快乐！", "林夏", "夏夏", ""],
        ["3", "图片", "林夏", "2025-02-01 21:32:00", "[图片]", "林夏", "夏夏", ""],
        ["4", "表情包", "阿明", "2025-02-01 21:33:00", "[捂脸]", "林夏", "夏夏", ""],
        ["5", "引用消息", "林夏", "2025-02-01 21:34:00", "引用：新年快乐", "林夏", "夏夏", ""],
        ["6", "转账", "阿明", "2025-02-01 21:35:00", "¥88.00", "林夏", "夏夏", ""],
        ["7", "系统消息", "阿明", "2025-02-01 21:36:00", "你撤回了一条消息", "林夏", "夏夏", ""],
    ]
    cy_rows = [
        ["1", "文本", "阿明", "2025-02-02 10:00:00", "早", "陈知远", "知远", ""],
        ["2", "文本", "陈知远", "2025-02-02 10:01:00", "早呀", "陈知远", "知远", ""],
        ["3", "语音", "陈知远", "2025-02-02 10:02:00", "[语音]", "陈知远", "知远", ""],
        ["4", "视频", "陈知远", "2025-02-02 10:03:00", "[视频]", "陈知远", "知远", ""],
        ["5", "文件", "陈知远", "2025-02-02 10:04:00", "周报.docx", "陈知远", "知远", ""],
        ["6", "位置分享", "陈知远", "2025-02-02 10:05:00", "公园", "陈知远", "知远", ""],
        ["7", "分享链接", "陈知远", "2025-02-02 10:06:00", "文章", "陈知远", "知远", ""],
        ["8", "音视频通话", "陈知远", "2025-02-02 10:07:00", "通话", "陈知远", "知远", ""],
        ["9", "小程序", "陈知远", "2025-02-02 10:08:00", "打车", "陈知远", "知远", ""],
        ["10", "名片", "陈知远", "2025-02-02 10:09:00", "小王", "陈知远", "知远", ""],
        ["11", "红包", "陈知远", "2025-02-02 10:10:00", "恭喜发财", "陈知远", "知远", ""],
        ["12", "语音通话", "陈知远", "2025-02-02 10:11:00", "语音通话", "陈知远", "知远", ""],
    ]
    _write_csv(tmp_path / "林夏.csv", new_header, lx_rows)
    _write_csv(tmp_path / "陈知远.csv", new_header, cy_rows)
    assert detect_format(tmp_path) == "wechatmsg-csv"
    dataset = load_dataset(tmp_path)
    messages = dataset.messages
    assert len(messages) == 19

    assert {m.conversation_name for m in messages} == {"林夏", "陈知远"}
    assert {m.conversation_kind for m in messages} == {"friend"}
    assert any("未找到 IsSender" in w and "阿明" in w for w in dataset.warnings)
    assert any("未找到 TalkerId" in w for w in dataset.warnings)

    by_text = {m.text: m for m in messages}
    assert by_text["新年快乐"].is_self is True and by_text["新年快乐"].sender == "我"
    assert by_text["新年快乐！"].is_self is False and by_text["新年快乐！"].sender == "林夏"
    assert by_text["[捂脸]"].kind == "sticker" and by_text["[捂脸]"].is_self is True
    assert by_text["引用：新年快乐"].kind == "quote"
    assert by_text["¥88.00"].kind == "transfer"
    assert by_text["你撤回了一条消息"].kind == "system"
    assert by_text["你撤回了一条消息"].sender == "系统"
    assert by_text["你撤回了一条消息"].is_self is None
    assert by_text["早呀"].conversation_name == "陈知远"
    assert by_text["早呀"].is_self is False

    # All Chinese label kinds map correctly.
    assert by_text["[语音]"].kind == "voice"
    assert by_text["[视频]"].kind == "video"
    assert by_text["周报.docx"].kind == "file"
    assert by_text["公园"].kind == "location"
    assert by_text["文章"].kind == "link"
    assert by_text["通话"].kind == "call"
    assert by_text["语音通话"].kind == "call"
    assert by_text["打车"].kind == "applet"
    assert by_text["小王"].kind == "card"
    assert by_text["恭喜发财"].kind == "redpacket"
    assert by_text["[图片]"].kind == "image"


def test_wechatmsg_csv_unknown_direction_warning(tmp_path):
    header = ["消息ID", "类型", "发送人", "时间", "内容", "备注", "昵称", "更多信息"]
    rows = [
        ["1", "文本", "张三", "2025-03-01 09:00:00", "你好", "", "", ""],
        ["2", "文本", "李四", "2025-03-01 09:01:00", "你也好", "", "", ""],
    ]
    _write_csv(tmp_path / "陌生会话.csv", header, rows)
    dataset = load_dataset(tmp_path)
    assert len(dataset.messages) == 2
    assert all(m.is_self is None for m in dataset.messages)
    assert any(
        "无法判断收发方向：请在导出中保留 IsSender 列或使用 WDA JSON" in w for w in dataset.warnings
    )


def test_wechatmsg_csv_bad_rows_and_bad_values(tmp_path):
    old = ["localId", "TalkerId", "Type", "IsSender", "CreateTime", "StrTime", "StrContent"]
    rows = [
        ["1", "wxid_linxia", "1", "1", "1735689600", "2025-01-01 08:00:00", "好"],
        ["2", "wxid_linxia", "1", "notabool", "1735689660", "2025-01-01 08:01:00", "坏 flag"],
        ["3", "wxid_linxia", "1", "0", "bad-time", "", "坏时间"],
    ]
    _write_csv(tmp_path / "林夏.csv", old, rows)
    dataset = load_dataset(tmp_path)
    assert len(dataset.messages) == 2
    assert dataset.messages[0].is_self is True
    assert dataset.messages[1].is_self is None
    assert any("IsSender" in w for w in dataset.warnings)
    assert any("时间无法解析" in w for w in dataset.warnings)

    windowed = load_dataset(tmp_path, start="2025-01-01", end="2025-01-01")
    assert len(windowed.messages) == 2
    assert any("时间无法解析" in warning for warning in windowed.warnings)


def test_wechatmsg_csv_local_day_window_is_inclusive_and_passed_through_zip(tmp_path):
    tz = ZoneInfo("Asia/Shanghai")
    start_epoch = int(datetime(2025, 1, 1, 0, 0, 0, tzinfo=tz).timestamp())
    end_epoch = int(datetime(2025, 1, 1, 23, 59, 59, tzinfo=tz).timestamp())
    header = ["localId", "TalkerId", "Type", "IsSender", "CreateTime", "StrTime", "StrContent"]
    rows = [
        ["1", "wxid_linxia", "1", "1", str(start_epoch - 1), "", "开始前"],
        ["2", "wxid_linxia", "1", "1", str(start_epoch), "", "起点"],
        ["3", "wxid_linxia", "1", "0", str(end_epoch), "", "终点"],
        ["4", "wxid_linxia", "1", "0", str(end_epoch + 1), "", "结束后"],
    ]
    path = tmp_path / "林夏.csv"
    _write_csv(path, header, rows)

    # No window retains the original full-load behaviour.
    full = load_dataset(path, timezone="Asia/Shanghai")
    assert [message.text for message in full.messages] == ["开始前", "起点", "终点", "结束后"]
    start_only = load_dataset(path, start="2025-01-01", timezone="Asia/Shanghai")
    assert [message.text for message in start_only.messages] == ["起点", "终点", "结束后"]
    end_only = load_dataset(path, end="2025-01-01", timezone="Asia/Shanghai")
    assert [message.text for message in end_only.messages] == ["开始前", "起点", "终点"]

    zpath = tmp_path / "csv-window.zip"
    with zipfile.ZipFile(zpath, "w") as archive:
        archive.write(path, "export/林夏.csv")
    dataset = load_dataset(
        zpath, start="2025-01-01", end="2025-01-01", timezone="Asia/Shanghai"
    )
    assert [message.text for message in dataset.messages] == ["起点", "终点"]
    assert [message.timestamp for message in dataset.messages] == [start_epoch, end_epoch]
    assert dataset.source.path == str(zpath)


# ---------------------------------------------------------------------------
# WIF: write -> load round-trip
# ---------------------------------------------------------------------------


def _sample_dataset() -> Dataset:
    messages = [
        Message(1735689600, "c1", "林夏", "friend", True, "我", "text", "新年快乐"),
        Message(1735689660, "c1", "林夏", "friend", False, "林夏", "text", '他说："你好"，\n然后走了'),
        Message(1735689720, "c2", "测试群", "group", False, "阿航", "image", "图片"),
        Message(1735689780, "c2", "测试群", "group", None, "未知", "other", ""),
        Message(1735689840, "c3", "每日读诗", "official", False, "每日读诗", "link", "读诗吗, 好呀"),
    ]
    return Dataset(
        messages=messages,
        source=SourceInfo(format="legacy-ios", path="demo.sqlite", label="测试来源", note="单测"),
        warnings=["示例提示"],
    )


def test_wif_write_manifest_and_csv_format(tmp_path):
    dataset = _sample_dataset()
    out = tmp_path / "wif"
    result = write_interchange(dataset, out)
    assert result == out
    assert {p.name for p in out.iterdir()} == {"manifest.json", "conversations.csv", "messages.csv"}

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "weanalyse-interchange"
    assert manifest["version"] == 1
    assert manifest["count"] == 5
    assert manifest["generator"].startswith("weanalyse ")
    assert manifest["source"]["format"] == "legacy-ios"
    assert manifest["source"]["path"] == "demo.sqlite"
    assert "exported_at" in manifest

    raw = (out / "messages.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    lines = text.splitlines()
    assert lines[0] == "timestamp,conversation_id,is_self,sender,kind,text"
    assert "\n" in text  # embedded newline survived via csv quoting
    header = next(csv.reader([lines[0]]))
    assert header == ["timestamp", "conversation_id", "is_self", "sender", "kind", "text"]

    conv_raw = (out / "conversations.csv").read_bytes()
    assert conv_raw.startswith(b"\xef\xbb\xbf")
    conv_rows = list(csv.reader(conv_raw.decode("utf-8-sig").splitlines()))
    assert conv_rows[0] == ["conversation_id", "conversation_name", "conversation_kind"]
    assert len(conv_rows) == 4
    assert conv_rows[1] == ["c1", "林夏", "friend"]


def test_wif_round_trip_directory_zip_inline(tmp_path):
    dataset = _sample_dataset()
    out = tmp_path / "wif"
    write_interchange(dataset, out)

    assert detect_format(out) == "weanalyse"
    assert detect_format(out / "manifest.json") == "weanalyse"
    loaded = load_dataset(out)
    assert loaded.source.format == "weanalyse"
    assert loaded.source.path == str(out)
    assert loaded.messages == dataset.messages
    assert loaded.warnings == []

    via_manifest = load_dataset(out / "manifest.json")
    assert via_manifest.messages == dataset.messages
    assert via_manifest.source.path == str(out / "manifest.json")

    zpath = tmp_path / "wif.zip"
    with zipfile.ZipFile(zpath, "w") as archive:
        for item in out.iterdir():
            archive.write(item, "wf/" + item.name)
    assert detect_format(zpath) == "weanalyse"
    zloaded = load_dataset(zpath)
    assert zloaded.messages == dataset.messages
    assert zloaded.source.path == str(zpath)

    inline = tmp_path / "inline.csv"
    _write_csv(
        inline,
        ["timestamp", "conversation_id", "conversation_name", "conversation_kind", "is_self", "sender", "kind", "text"],
        [
            ["1735689600", "c1", "林夏", "friend", "1", "我", "text", "新年快乐"],
            ["1735689660", "c1", "林夏", "friend", "0", "林夏", "text", "早呀"],
        ],
    )
    assert detect_format(inline) == "weanalyse"
    iloaded = load_dataset(inline)
    assert len(iloaded.messages) == 2
    assert iloaded.messages[0].conversation_name == "林夏"
    assert iloaded.messages[0].conversation_kind == "friend"
    assert iloaded.messages[0].is_self is True


def test_wif_manifest_count_mismatch_warns(tmp_path):
    out = tmp_path / "wif"
    write_interchange(_sample_dataset(), out)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    manifest["count"] = 999
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    loaded = load_dataset(out)
    assert any("count=999" in w for w in loaded.warnings)
    assert len(loaded.messages) == 5


# ---------------------------------------------------------------------------
# Errors, empty inputs, zip detection
# ---------------------------------------------------------------------------


def test_errors_are_source_error_with_chinese_hint(tmp_path):
    with pytest.raises(SourceError) as excinfo:
        load_dataset(tmp_path / "missing")
    text = str(excinfo.value)
    assert "找不到" in text and "下一步" in text

    unsupported = tmp_path / "notes.txt"
    unsupported.write_text("hello", encoding="utf-8")
    with pytest.raises(SourceError) as excinfo:
        load_dataset(unsupported, format="nonsense")
    assert "格式" in str(excinfo.value)
    with pytest.raises(SourceError) as excinfo:
        load_dataset(unsupported)
    assert "无法自动识别" in str(excinfo.value)

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SourceError) as excinfo:
        load_dataset(empty)
    assert "无法自动识别" in str(excinfo.value)

    bad_zip = tmp_path / "bad.zip"
    bad_zip.write_bytes(b"not a zip")
    with pytest.raises(SourceError) as excinfo:
        load_dataset(bad_zip)
    assert "zip" in str(excinfo.value).lower()


def test_empty_wda_and_empty_csv_raise_source_error(tmp_path):
    empty_json = tmp_path / "empty.json"
    empty_json.write_text(json.dumps({"messages": []}), encoding="utf-8")
    with pytest.raises(SourceError) as excinfo:
        load_dataset(empty_json)
    assert "任何消息" in str(excinfo.value)

    empty_csv = tmp_path / "messages.csv"
    empty_csv.write_text("localId,TalkerId,Type,IsSender,CreateTime,StrTime,StrContent\n", encoding="utf-8")
    with pytest.raises(SourceError) as excinfo:
        load_dataset(empty_csv)
    assert "CSV" in str(excinfo.value) or "消息" in str(excinfo.value)


def test_zip_with_csv_is_detected_and_loaded(tmp_path):
    folder = tmp_path / "csvs"
    folder.mkdir()
    header = ["localId", "TalkerId", "Type", "IsSender", "CreateTime", "StrTime", "StrContent"]
    _write_csv(
        folder / "林夏.csv",
        header,
        [
            ["1", "wxid_linxia", "1", "1", "1735689600", "2025-01-01 08:00:00", "早"],
            ["2", "wxid_linxia", "1", "0", "1735689660", "2025-01-01 08:01:00", "早呀"],
        ],
    )
    zpath = tmp_path / "csv.zip"
    with zipfile.ZipFile(zpath, "w") as archive:
        archive.write(folder / "林夏.csv", "export/林夏.csv")
        archive.writestr("export/readme.txt", "说明")
    assert detect_format(zpath) == "wechatmsg-csv"
    dataset = load_dataset(zpath)
    assert len(dataset.messages) == 2
    assert dataset.source.path == str(zpath)
    assert dataset.messages[0].conversation_name == "林夏"


def test_zip_with_legacy_sqlite_is_detected(tmp_path):
    fixture = _seed_legacy(tmp_path / "legacy")
    zpath = tmp_path / "legacy.zip"
    with zipfile.ZipFile(zpath, "w") as archive:
        archive.write(fixture["mm"], "backup/MM.sqlite")
        archive.write(fixture["contacts"], "backup/WCDB_Contact.sqlite")
    assert detect_format(zpath) == "legacy-ios"
    dataset = load_dataset(zpath)
    assert len(dataset.messages) == 32
    assert dataset.source.path == str(zpath)
    assert any(m.conversation_name == "小夏" for m in dataset.messages)
