"""Tests for the optional WeChat 4.x local database adapter (wechat4).

No real wechatauto call is made here: path normalisation, type mapping, prefix
stripping and row normalisation are pure functions, and the SQL path is
exercised with a small sqlite snapshot behind a fake WeChatDB.
"""
from __future__ import annotations

import hashlib
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from weanalyse.sources import SUPPORTED_FORMATS, SourceError, detect_format, load_dataset, wechat4
from weanalyse.sources.wechat4 import (
    WECHAT4_TYPE_KINDS,
    kind_from_wechat4_type,
    normalize_wechat4_row,
    resolve_wechat4_path,
    strip_group_sender_prefix,
)

TZ = ZoneInfo("Asia/Shanghai")
LO = int(datetime(2026, 1, 1, 0, 0, 0, tzinfo=TZ).timestamp())
HI = int(datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=TZ).timestamp())


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _make_wechat4_tree(tmp_path: Path, *, account: str = "wxid_example_account_59c9"):
    root = tmp_path / "xwechat_files"
    account_dir = root / account
    db_storage = account_dir / "db_storage"
    (db_storage / "message").mkdir(parents=True)
    (db_storage / "contact").mkdir()
    return root, account_dir, db_storage


# ---------------------------------------------------------------------------
# Path normalisation + detection
# ---------------------------------------------------------------------------


def test_resolve_wechat4_path_accepts_all_four_forms(tmp_path):
    root, account_dir, db_storage = _make_wechat4_tree(tmp_path)

    from_root = resolve_wechat4_path(root)
    assert from_root is not None
    assert from_root.db_root == root and from_root.account is None
    assert from_root.input_kind == "root"

    from_account = resolve_wechat4_path(account_dir)
    assert from_account is not None
    assert from_account.db_root == root and from_account.account == account_dir.name
    assert from_account.input_kind == "account"

    from_db = resolve_wechat4_path(db_storage)
    assert from_db is not None
    assert from_db.db_root == root and from_db.account == account_dir.name
    assert from_db.input_kind == "db_storage"

    backup = root / "Backup" / "wxid_example_account"
    backup.mkdir(parents=True)
    from_backup = resolve_wechat4_path(backup)
    assert from_backup is not None
    assert from_backup.db_root == root and from_backup.account == account_dir.name
    assert from_backup.input_kind == "backup"
    assert "Backup 是 RMFH 加密元数据，不能直接解析；已改用同账号 db_storage" in from_backup.warning
    assert account_dir.name in from_backup.warning

    assert resolve_wechat4_path(tmp_path) is None
    assert resolve_wechat4_path(tmp_path / "missing") is None
    plain = tmp_path / "plain"
    plain.mkdir()
    assert resolve_wechat4_path(plain) is None


def test_detect_format_wechat4_and_backup_without_account(tmp_path):
    root, account_dir, db_storage = _make_wechat4_tree(tmp_path)
    assert detect_format(root) == "wechat4"
    assert detect_format(account_dir) == "wechat4"
    assert detect_format(db_storage) == "wechat4"
    backup = root / "Backup" / "wxid_example_account"
    backup.mkdir(parents=True)
    assert detect_format(backup) == "wechat4"
    assert "wechat4" in SUPPORTED_FORMATS

    orphan = root / "Backup" / "wxid_does_not_exist"
    orphan.mkdir(parents=True)
    assert detect_format(orphan) == "wechat4"  # looks like wechat4 -> load gives the real error
    with pytest.raises(SourceError) as excinfo:
        resolve_wechat4_path(orphan)
    text = str(excinfo.value)
    assert "RMFH" in text and "db_storage" in text


def test_missing_wechatauto_raises_actionable_source_error(tmp_path, monkeypatch):
    root, _, _ = _make_wechat4_tree(tmp_path)
    monkeypatch.setitem(sys.modules, "wechatauto", None)
    monkeypatch.setitem(sys.modules, "wechatauto.db", None)
    with pytest.raises(SourceError) as excinfo:
        load_dataset(root, format="wechat4")
    text = str(excinfo.value)
    assert "wechatauto-replica" in text
    assert "pip install -e" in text and ".[wechat4]" in text
    assert "下一步" in text


# ---------------------------------------------------------------------------
# Type mapping + prefix stripping + pure row normalisation
# ---------------------------------------------------------------------------


def test_wechat4_type_code_mapping_table():
    expected = {
        1: "text", 3: "image", 34: "voice", 43: "video", 47: "sticker", 11000: "sticker",
        48: "location", 50: "call", 10000: "system", 42: "card", 66: "card", 49: "link",
        244813135921: "quote", 21474836529: "link", 292057776177: "link",
        12884901937: "link", 4294967345: "link", 326417514545: "link",
        17179869233: "link", 141733920817: "applet", 154618822705: "applet",
        25769803825: "file", 8589934592049: "transfer", 8594229559345: "redpacket",
        219043332145: "video",
    }
    for code, kind in expected.items():
        assert WECHAT4_TYPE_KINDS[code] == kind
        assert kind_from_wechat4_type(code) == kind
        assert kind_from_wechat4_type(str(code)) == kind
    # Unknown numeric code falls back to content sniffing then other.
    assert kind_from_wechat4_type(777777, '<msg><img md5="x"/></msg>') == "image"
    assert kind_from_wechat4_type(777777, "纯文本") == "other"
    assert kind_from_wechat4_type(34359738417, "合并转发的聊天记录") == "other"
    assert kind_from_wechat4_type(None, "什么都没有") == "other"


def test_strip_group_sender_prefix_variants():
    assert strip_group_sender_prefix("wxid_abc:\n你好") == ("wxid_abc", "你好")
    assert strip_group_sender_prefix("wxid_abc: 你好") == ("wxid_abc", "你好")
    assert strip_group_sender_prefix("wxid_abc:\n") == ("wxid_abc", "")
    assert strip_group_sender_prefix("f954376109:\n收到") == ("f954376109", "收到")
    assert strip_group_sender_prefix("没有前缀的消息")[0] is None
    # "12:30 开会" is a time, not a numeric alias, unless the sender confirms it.
    assert strip_group_sender_prefix("12:30 开会")[0] is None
    assert strip_group_sender_prefix("12:30 开会", expected="12") == ("12", "30 开会")
    assert strip_group_sender_prefix("https://example.com")[0] is None


def _row(**overrides):
    base = {
        "type_code": 1,
        "content": "你好",
        "create_time": LO + 60,
        "sender_id": 2,
        "local_id": 1,
    }
    base.update(overrides)
    return base


def test_normalize_wechat4_row_group_sender_prefix_and_self():
    conversation = dict(conversation_id="9001@chatroom", conversation_name="测试群", conversation_kind="group")
    nicks = {"wxid_member": "阿航", "wxid_me": "我自己的昵称"}

    other = normalize_wechat4_row(
        _row(content="wxid_member:\n大家好"),
        sender_username="wxid_member",
        nickname_index=nicks,
        self_username="wxid_me",
        **conversation,
    )
    assert other.kind == "text"
    assert other.text == "大家好"
    assert other.sender == "阿航"
    assert other.is_self is False
    assert other.conversation_kind == "group" and other.conversation_name == "测试群"

    mine = normalize_wechat4_row(
        _row(content="我来说两句"), sender_username="wxid_me", nickname_index=nicks,
        self_username="wxid_me", **conversation,
    )
    assert mine.is_self is True and mine.sender == "我" and mine.text == "我来说两句"

    # Missing Name2Id resolution: do not guess direction; prefix still feeds sender.
    fallback = normalize_wechat4_row(
        _row(content="wxid_member:\n没有映射"), sender_username="", nickname_index=nicks,
        self_username="wxid_me", **conversation,
    )
    assert fallback.is_self is None
    assert fallback.sender == "阿航"
    assert fallback.text == "没有映射"

    no_prefix = normalize_wechat4_row(
        _row(content="没有前缀"), sender_username="", nickname_index=nicks,
        self_username="wxid_me", **conversation,
    )
    assert no_prefix.is_self is None and no_prefix.sender == "未知" and no_prefix.text == "没有前缀"


def test_normalize_wechat4_row_single_chat_system_and_types():
    single = dict(conversation_id="wxid_linxia", conversation_name="林夏", conversation_kind="friend")
    nicks = {"wxid_member": "阿航"}

    other = normalize_wechat4_row(_row(content="在吗"), sender_username="wxid_linxia", nickname_index=nicks,
                                  self_username="wxid_me", **single)
    assert other.is_self is False and other.sender == "林夏" and other.kind == "text"

    mine = normalize_wechat4_row(_row(content="在的"), sender_username="wxid_me", nickname_index=nicks,
                                 self_username="wxid_me", **single)
    assert mine.is_self is True and mine.sender == "我"

    system = normalize_wechat4_row(_row(type_code=10000, content="你撤回了一条消息"), sender_username="wxid_me",
                                   nickname_index=nicks, self_username="wxid_me", **single)
    assert system.kind == "system" and system.sender == "系统" and system.is_self is None

    quote = normalize_wechat4_row(_row(type_code=244813135921, content="引用内容"), sender_username="wxid_member",
                                  nickname_index=nicks, self_username="wxid_me", **single)
    assert quote.kind == "quote"

    # get_messages fallback has no type_code: map the Chinese display name.
    fallback_img = normalize_wechat4_row(_row(type_code=None, type="图片", content="[图片]"),
                                         sender_username="wxid_linxia", nickname_index=nicks,
                                         self_username="wxid_me", **single)
    assert fallback_img.kind == "image"

    with pytest.raises(ValueError):
        normalize_wechat4_row(_row(create_time="not-a-time"), sender_username="wxid_linxia", **single)


# ---------------------------------------------------------------------------
# Fake WeChatDB over a tiny sqlite workdir snapshot
# ---------------------------------------------------------------------------


class FakeWeChatDB:
    """Minimal stand-in for wechatauto.WeChatDB backed by a small sqlite file."""

    def __init__(self, workdir: Path, *, md5_index: dict, nicknames: dict, wxid: str = "wxid_me"):
        self.workdir = str(workdir)
        self.db_dir = str(workdir)
        self.wxid = wxid
        self.account = "wxid_example_account_59c9"
        self._md5_index = md5_index
        self._nicknames = nicknames
        self.rels = ["message\\message_0.db"]

    def _message_dbs(self):
        return list(self.rels)

    def _open(self, rel):
        return sqlite3.connect(str(Path(self.workdir) / rel.replace("\\", "__")))

    def _name2id_map(self, conn):
        return {int(row[0]): str(row[1]) for row in conn.execute("SELECT rowid, user_name FROM Name2Id")}

    def _shard_label(self, conn):
        database_path = conn.execute("PRAGMA database_list").fetchone()[2]
        return "shard-" + Path(database_path).name

    def _build_md5_index(self):
        return dict(self._md5_index)

    def _nickname_index(self):
        return dict(self._nicknames)

    def _export_row(self, row, names):
        return {
            "local_id": row["local_id"],
            "type_code": row["local_type"],
            "type": names.get(row["local_type"], str(row["local_type"])),
            "sender_id": row["real_sender_id"],
            "create_time": row["create_time"],
            "content": row["message_content"],
            "sort_seq": row["sort_seq"],
            "server_id": row["server_id"],
        }


def _build_fake_workdir(tmp_path: Path):
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    conn = sqlite3.connect(workdir / "message__message_0.db")
    conn.execute("CREATE TABLE TimeStamp(timestamp INTEGER)")
    conn.execute("INSERT INTO TimeStamp VALUES (?)", (LO,))
    conn.execute("CREATE TABLE Name2Id(user_name TEXT PRIMARY KEY, is_session INTEGER)")
    conn.executemany(
        "INSERT INTO Name2Id(rowid, user_name, is_session) VALUES (?, ?, ?)",
        [(1, "wxid_me", 1), (2, "wxid_member", 1)],
    )

    def make_table(username: str, rows: list[tuple]):
        table = "Msg_" + _md5(username)
        conn.execute(
            'CREATE TABLE "' + table + '" (local_id INTEGER PRIMARY KEY, server_id INTEGER, '
            "local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, "
            "message_content TEXT, packed_info_data BLOB)"
        )
        conn.executemany(
            'INSERT INTO "' + table + '" VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [(lid, 1000 + lid, lt, 1000000 + lid, rs, ct, content, None) for lid, lt, rs, ct, content in rows],
        )

    make_table(
        "9001@chatroom",
        [
            (1, 1, 2, LO, "wxid_member:\n大家好"),
            (2, 1, 1, LO + 60, "我来说两句"),
            (3, 244813135921, 2, LO + 120, "引用内容"),
            (4, 10000, None, LO + 180, "群公告：欢迎新人"),
            (5, 1, 999, LO + 240, "没有前缀"),
            (6, 43, 999, LO + 300, "视频"),
            (8, 1, 2, HI, "边界结束"),
            (9, 1, 2, LO - 1, "跨年前"),
            (10, 1, 2, HI + 1, "跨年后"),
            (11, 777777, 2, LO + 360, "hello"),
            (12, 3, 2, LO + 420, "[图片]"),
            (13, 47, 2, LO + 480, "动画表情"),
            (14, 8589934592049, 1, LO + 540, "¥88.00"),
            (15, 1, 2, LO + 600, "wxid_member:带空格的正文\n第二行"),
        ],
    )
    make_table(
        "wxid_linxia",
        [
            (101, 1, 2, LO + 30, "在吗"),
            (102, 1, 1, LO + 90, "在的"),
            (103, 3, 2, LO + 150, "[图片]"),
        ],
    )
    make_table("gh_news", [(201, 1, 2, LO + 15, "今日新闻")])
    conn.commit()
    conn.close()

    md5_index = {_md5(u): u for u in ("9001@chatroom", "wxid_linxia", "gh_news")}
    nicknames = {
        "9001@chatroom": "测试群", "wxid_linxia": "林夏", "gh_news": "每日新闻", "wxid_member": "阿航",
    }
    return FakeWeChatDB(workdir, md5_index=md5_index, nicknames=nicknames)


def test_wechat4_workdir_sql_path_filters_window_and_normalizes(tmp_path, monkeypatch):
    root, account_dir, db_storage = _make_wechat4_tree(tmp_path)
    fake = _build_fake_workdir(tmp_path)
    calls = []

    def fake_open(db_root, account):
        calls.append((Path(db_root), account))
        return fake, {}

    monkeypatch.setattr(wechat4, "_open_wechatdb", fake_open)
    dataset = load_dataset(root, start="2026-01-01", end="2026-12-31", timezone="Asia/Shanghai")
    assert calls == [(root, None)]
    assert dataset.source.format == "wechat4"
    assert dataset.source.path == str(root)
    assert dataset.source.label == wechat4.WECHAT4_LABEL

    texts = [message.text for message in dataset.messages]
    assert "跨年前" not in texts and "跨年后" not in texts
    assert "边界结束" in texts and "大家好" in texts
    assert dataset.messages == sorted(dataset.messages, key=lambda message: message.timestamp)

    assert len(dataset.messages) == 16
    by_text = {message.text: message for message in dataset.messages}

    group = by_text["大家好"]
    assert group.conversation_id == "9001@chatroom" and group.conversation_name == "测试群"
    assert group.conversation_kind == "group" and group.kind == "text"
    assert group.sender == "阿航" and group.is_self is False and group.timestamp == LO

    assert by_text["我来说两句"].is_self is True and by_text["我来说两句"].sender == "我"
    assert by_text["引用内容"].kind == "quote"
    assert by_text["群公告：欢迎新人"].kind == "system"
    assert by_text["群公告：欢迎新人"].sender == "系统"
    assert by_text["群公告：欢迎新人"].is_self is None
    assert by_text["没有前缀"].sender == "未知" and by_text["没有前缀"].is_self is None
    assert by_text["视频"].kind == "video" and by_text["视频"].is_self is None
    video_media = by_text["视频"].media
    assert video_media is not None
    assert video_media.provider == "wechat4"
    assert video_media.source_root == fake.db_dir
    assert video_media.account == fake.account
    assert video_media.conversation_id == "9001@chatroom"
    assert (video_media.local_id, video_media.local_type, video_media.server_id) == (6, 43, 1006)
    assert video_media.shard == "shard-message__message_0.db"
    assert by_text["大家好"].media is None
    assert by_text["hello"].kind == "other"
    assert by_text["[图片]"].kind == "image"
    assert by_text["动画表情"].kind == "sticker"
    assert by_text["动画表情"].media.local_id == 13
    assert by_text["¥88.00"].kind == "transfer" and by_text["¥88.00"].is_self is True
    assert by_text["带空格的正文\n第二行"].sender == "阿航"
    assert by_text["边界结束"].timestamp == HI

    single = by_text["在吗"]
    assert single.conversation_kind == "friend" and single.conversation_name == "林夏"
    assert single.sender == "林夏" and single.is_self is False
    assert by_text["在的"].is_self is True and by_text["在的"].sender == "我"
    group_image = next(message for message in dataset.messages if message.conversation_id == "9001@chatroom" and message.kind == "image")
    friend_image = next(message for message in dataset.messages if message.conversation_id == "wxid_linxia" and message.kind == "image")
    assert (group_image.media.local_id, group_image.media.server_id) == (12, 1012)
    assert (friend_image.media.local_id, friend_image.media.server_id) == (103, 1103)
    assert friend_image.media.shard == "shard-message__message_0.db"

    official = by_text["今日新闻"]
    assert official.conversation_kind == "official" and official.conversation_name == "每日新闻"
    assert official.sender == "每日新闻" and official.is_self is False

    assert any("数据来自本机微信 4.x 数据库直读" in w for w in dataset.warnings)
    assert any("local_type 未收录" in w for w in dataset.warnings)
    assert any("无法解析发送者" in w for w in dataset.warnings)


def test_wechat4_empty_window_raises_source_error(tmp_path, monkeypatch):
    root, _, _ = _make_wechat4_tree(tmp_path)
    fake = _build_fake_workdir(tmp_path)
    monkeypatch.setattr(wechat4, "_open_wechatdb", lambda db_root, account: (fake, {}))
    with pytest.raises(SourceError) as excinfo:
        load_dataset(root, start="2030-01-01", end="2030-01-02", timezone="Asia/Shanghai")
    text = str(excinfo.value)
    assert "日期范围内没有 wechat4 消息" in text


def test_wechat4_shard_timestamp_hint_skips_only_impossible_shards():
    def infos(ts_values):
        return [(str(i), None, ts, []) for i, ts in enumerate(ts_values)]

    data = infos([300, 100, 200])
    selected = wechat4._select_shards(data, 250, 350)
    assert sorted(info[2] for info in selected) == [200, 300]
    selected = wechat4._select_shards(data, 300, 400)
    assert sorted(info[2] for info in selected) == [200, 300]
    selected = wechat4._select_shards(data, None, 150)
    assert [info[2] for info in selected] == [100]
    selected = wechat4._select_shards(data, None, None)
    assert len(selected) == 3
    # Missing TimeStamp means "cannot skip" — the shard is always kept.
    data_with_none = infos([100, None, 300])
    selected = wechat4._select_shards(data_with_none, 250, 350)
    # The shard with an unknown TimeStamp is always kept; with it in the chain
    # we cannot safely infer the 100-shard's upper bound either, so it is kept too.
    assert any(info[2] is None for info in selected)
    assert 300 in [info[2] for info in selected]
    assert 100 in [info[2] for info in selected]
    gap_data = infos([100, None, 200])
    gap_selected = wechat4._select_shards(gap_data, 250, 350)
    assert 100 in [info[2] for info in gap_selected]


def test_wechat4_workdir_deduplicates_positive_server_id_across_shards(tmp_path, monkeypatch):
    root, _, _ = _make_wechat4_tree(tmp_path)
    fake = _build_fake_workdir(tmp_path)
    fake.rels.append("message\\message_1.db")
    conn = sqlite3.connect(Path(fake.workdir) / "message__message_1.db")
    conn.execute("CREATE TABLE TimeStamp(timestamp INTEGER)")
    conn.execute("INSERT INTO TimeStamp VALUES (?)", (LO,))
    conn.execute("CREATE TABLE Name2Id(user_name TEXT PRIMARY KEY, is_session INTEGER)")
    conn.execute("INSERT INTO Name2Id(rowid, user_name, is_session) VALUES (2, 'wxid_member', 1)")
    table = "Msg_" + _md5("9001@chatroom")
    conn.execute(
        'CREATE TABLE "' + table + '" (local_id INTEGER PRIMARY KEY, server_id INTEGER, '
        "local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, "
        "message_content TEXT, packed_info_data BLOB)"
    )
    # Same synced message as message_0 local_id=1, not merely identical text.
    conn.executemany(
        'INSERT INTO "' + table + '" VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [
            (900, 1001, 1, 1000001, 2, LO + 1, "wxid_member:\n大家好", None),
            # Same text/time shape but a different server_id is a distinct message.
            (901, 2001, 1, 1000002, 2, LO + 1, "wxid_member:\n大家好", None),
            # A duplicate media row keeps the first shard's precise locator.
            (902, 1012, 3, 1000012, 2, LO + 420, "[图片]", None),
        ],
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(wechat4, "_open_wechatdb", lambda db_root, account: (fake, {}))

    dataset = load_dataset(root, start="2026-01-01", end="2026-12-31", timezone="Asia/Shanghai")

    assert [message.text for message in dataset.messages].count("大家好") == 2
    assert len(dataset.messages) == 17
    assert any("2 条重复消息" in warning and "server_id" in warning for warning in dataset.warnings)
    group_images = [
        message for message in dataset.messages
        if message.conversation_id == "9001@chatroom" and message.kind == "image"
    ]
    assert len(group_images) == 1
    assert group_images[0].media.local_id == 12
    assert group_images[0].media.shard == "shard-message__message_0.db"


def test_wechat4_media_ref_whitelist_and_required_fields():
    db = SimpleNamespace(db_dir="D:/xwechat_files", account="wxid_account")
    exported = {"local_id": 9, "type_code": 3, "server_id": 99}

    for local_type in (3, 34, 43, 47, 11000, 73014455032):
        reference = wechat4._media_ref(
            db, dict(exported, type_code=local_type), conversation_id="wxid_chat", shard="exact-shard"
        )
        assert reference is not None and reference.local_type == local_type

    for local_type in (1, 49, 219043332145, 777777):
        assert wechat4._media_ref(
            db, dict(exported, type_code=local_type), conversation_id="wxid_chat", shard="exact-shard"
        ) is None

    assert wechat4._media_ref(
        db, {"local_id": 9, "type_code": 3}, conversation_id="wxid_chat", shard="exact-shard"
    ).server_id == 0
    assert wechat4._media_ref(
        db, dict(exported, local_id=None), conversation_id="wxid_chat", shard="exact-shard"
    ) is None
    assert wechat4._media_ref(
        db, dict(exported, local_id=0), conversation_id="wxid_chat", shard="exact-shard"
    ) is None
    assert wechat4._media_ref(
        db, dict(exported, type_code=None, local_type=None), conversation_id="wxid_chat", shard="exact-shard"
    ) is None
    assert wechat4._media_ref(
        db, dict(exported, server_id=-1), conversation_id="wxid_chat", shard="exact-shard"
    ) is None
    assert wechat4._media_ref(
        SimpleNamespace(db_dir="", account="wxid_account"), exported, conversation_id="wxid_chat", shard="exact-shard"
    ) is None
    assert wechat4._media_ref(
        SimpleNamespace(db_dir="root", account=""), exported, conversation_id="wxid_chat", shard="exact-shard"
    ) is None
    assert wechat4._media_ref(db, exported, conversation_id="", shard="exact-shard") is None
    assert wechat4._media_ref(db, exported, conversation_id="wxid_chat", shard="") is None


def test_wechat4_date_window_bounds_and_validation():
    assert wechat4._resolve_window("2026-01-01", "2026-12-31", "Asia/Shanghai") == (LO, HI)
    assert wechat4._resolve_window(None, None, "Asia/Shanghai") == (None, None)
    with pytest.raises(SourceError):
        wechat4._resolve_window("2026-02-01", "2026-01-01", "Asia/Shanghai")
    with pytest.raises(SourceError):
        wechat4._resolve_window("not-a-date", None, "Asia/Shanghai")
    with pytest.raises(SourceError):
        wechat4._resolve_window(None, None, "Not/AZone")


# ---------------------------------------------------------------------------
# Fallback: get_messages pagination when private helpers disappear
# ---------------------------------------------------------------------------


class FallbackDB:
    wxid = "wxid_me"
    account = "wxid_example_account_59c9"
    db_dir = "D:/xwechat_files"

    def _nickname_index(self):
        return {"wxid_member": "阿航", "wxid_me": "我自己"}

    def _build_md5_index(self):
        raise AttributeError("private helper removed in a future wechatauto")

    def list_message_chats(self):
        return [{"username": "9001@chatroom", "name": "测试群", "md5": _md5("9001@chatroom"), "message_count": 3}]

    def get_messages(self, user, limit=20, offset=0):
        data = [
            {"local_id": 3, "type": "文本", "sender_username": "wxid_member", "create_time": LO + 200,
             "content": "wxid_member:\n第三条", "sort_seq": 3, "shard": "message__message_0.db"},
            {"local_id": 2, "type": "图片", "sender_username": "wxid_member", "create_time": LO + 100,
             "content": "[图片]", "sort_seq": 2, "shard": "shard-message__message_0.db", "local_type": 3,
             "server_id": 202},
            {"local_id": 1, "type": "文本", "sender_username": "wxid_me", "create_time": LO + 50,
             "content": "第一条", "sort_seq": 1, "shard": "message__message_0.db"},
        ]
        return data[offset:offset + limit]


def test_wechat4_falls_back_to_get_messages_with_warning(tmp_path, monkeypatch):
    root, _, _ = _make_wechat4_tree(tmp_path)
    monkeypatch.setattr(wechat4, "_open_wechatdb", lambda db_root, account: (FallbackDB(), {}))
    dataset = load_dataset(root)
    texts = [message.text for message in dataset.messages]
    assert texts == ["第一条", "[图片]", "第三条"]
    assert dataset.messages[0].sender == "我" and dataset.messages[0].is_self is True
    assert dataset.messages[1].kind == "image"
    fallback_media = dataset.messages[1].media
    assert fallback_media is not None
    assert fallback_media.provider == "wechat4"
    assert fallback_media.source_root == FallbackDB.db_dir
    assert fallback_media.account == FallbackDB.account
    assert fallback_media.conversation_id == "9001@chatroom"
    assert (fallback_media.local_id, fallback_media.local_type, fallback_media.server_id) == (2, 3, 202)
    assert fallback_media.shard == "shard-message__message_0.db"
    assert dataset.messages[2].sender == "阿航"
    assert any("私有 SQL 接口不可用" in w for w in dataset.warnings)
    assert any("已降级为 get_messages 分页读取" in w for w in dataset.warnings)


def test_wechat4_fallback_does_not_stop_on_one_out_of_order_old_row(tmp_path, monkeypatch):
    class PagedFallbackDB(FallbackDB):
        def get_messages(self, user, limit=20, offset=0):
            first = {"local_id": 1, "type": "文本", "sender_username": "wxid_member",
                     "create_time": LO + 500, "content": "第一页窗口内", "sort_seq": 500,
                     "shard": "message__message_0.db"}
            old = {"local_id": 2, "type": "文本", "sender_username": "wxid_member",
                   "create_time": LO - 1, "content": "窗口外旧消息", "sort_seq": 499,
                   "shard": "message__message_0.db"}
            later = {"local_id": 3, "type": "文本", "sender_username": "wxid_member",
                     "create_time": LO + 400, "content": "第二页窗口内", "sort_seq": 1,
                     "shard": "message__message_0.db"}
            fillers = [dict(first, local_id=index + 10, content="填充", sort_seq=400 - index)
                       for index in range(498)]
            data = [first, old, *fillers, later]
            return data[offset:offset + limit]

    root, _, _ = _make_wechat4_tree(tmp_path)
    monkeypatch.setattr(wechat4, "_open_wechatdb", lambda db_root, account: (PagedFallbackDB(), {}))

    dataset = load_dataset(root, start="2026-01-01", end="2026-12-31", timezone="Asia/Shanghai")

    assert "第二页窗口内" in [message.text for message in dataset.messages]
    assert "窗口外旧消息" not in [message.text for message in dataset.messages]


def test_wechat4_fallback_deduplicates_chat_entries_and_prefers_resolved_direction(tmp_path, monkeypatch):
    class DuplicateFallbackDB(FallbackDB):
        def list_message_chats(self):
            chat = {"username": "9001@chatroom", "name": "测试群", "md5": _md5("9001@chatroom")}
            return [chat, dict(chat)]

        def get_messages(self, user, limit=20, offset=0):
            if offset:
                return []
            resolved = getattr(self, "calls", 0)
            self.calls = resolved + 1
            sender = "wxid_member" if resolved else ""
            return [{"local_id": 1, "server_id": 777, "type": "文本", "sender_username": sender,
                     "create_time": LO + 50, "content": "wxid_member:\n同一条", "sort_seq": 1,
                     "shard": "message__message_0.db"}]

    root, _, _ = _make_wechat4_tree(tmp_path)
    monkeypatch.setattr(wechat4, "_open_wechatdb", lambda db_root, account: (DuplicateFallbackDB(), {}))

    dataset = load_dataset(root)

    assert len(dataset.messages) == 1
    assert dataset.messages[0].text == "同一条"
    assert dataset.messages[0].is_self is False
    assert dataset.messages[0].sender == "阿航"
    assert any("1 条重复消息" in warning for warning in dataset.warnings)


# ---------------------------------------------------------------------------
# Non-wechat4 adapters accept (and ignore) the new window arguments
# ---------------------------------------------------------------------------


def test_other_adapters_accept_and_ignore_window_arguments(tmp_path):
    import json

    path = tmp_path / "messages.json"
    path.write_text(
        json.dumps({
            "conversation": {"username": "wxid_linxia", "displayName": "林夏", "isGroup": False},
            "messages": [
                {"createTime": 1735689600, "isSent": True, "renderType": "text", "content": "你好"},
            ],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    dataset = load_dataset(path, start="2030-01-01", end="2030-12-31", timezone="Asia/Shanghai")
    assert len(dataset.messages) == 1
    assert dataset.messages[0].text == "你好"
