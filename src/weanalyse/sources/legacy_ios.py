"""Legacy iOS WeChat backup adapter (MM.sqlite + WCDB_Contact.sqlite).

Input
-----
* a directory containing MM.sqlite and (optionally) WCDB_Contact.sqlite;
* the MM.sqlite file itself (the contact DB is looked up next to it);
* a zip containing that directory (materialised by sources.load_dataset).

Reading rules (see docs/CONTRACT.md section 2.1)
------------------------------------------------
* Every database is opened read-only via a file:...?mode=ro URI and reused
  for the whole load (one connection per database).  Message tables are only
  selected from sqlite_master after matching ^Chat_[0-9a-fA-F]{32}$ and are
  quoted with double quotes; no value is ever interpolated into SQL.
* Des == 0 -> sent by me; otherwise received.  System types 10000 / 10002 /
  1000 get sender "系统" and is_self=None; recall notices become "撤回消息".
* Group messages carry their sender either in an XML fromusername="..." /
  fromusername='...' attribute (possibly <fromusername> tag) or as a
  leading "wxid_x:\ncontent" prefix.  The wxid is mapped to the contact
  remark; unknown wxids are kept verbatim.  Received one-to-one messages use
  the conversation display name as sender.
* Type 49 is an appmsg envelope: its <appmsg><type> refines the default
  "link" into transfer (2000), redpacket (2001), quote (57), file (6) or
  applet (33/36); all other or unparseable 49 payloads stay link.
* Unknown numeric types fall back to content sniffing (<img, md5=, <appmsg,
  <voip, <location ...), then to "other".

Known limitations
-----------------
WeChat's numeric message types drifted between iOS versions; this adapter
implements the mapping above and logs an aggregate warning for unknown
numbers.  Non-text messages get a short human-readable summary in Message.text
(a title, not the full XML), except system messages which keep their text.
Contact names are decoded from the legacy dbContactRemark blob layout used by
WeAnalyse 1.0 basicTool.GetName: byte 1 is the UTF-8 byte length and
bytes [2:2+length] are the name.  A varint length and plain UTF-8 are also
accepted, and any failure falls back to the wxid.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from ..models import Dataset, Message
from ._common import (
    SourceError,
    clean_text,
    coerce_epoch,
    coerce_int,
    connect_readonly_sqlite,
    decode_text,
    iter_files,
    legacy_kind_for,
    make_dataset,
    parse_time_text,
    quote_identifier,
    summarize_non_text,
)

__all__ = ["load_legacy_ios", "decode_remark", "CHAT_TABLE_RE"]

CHAT_TABLE_RE = re.compile(r"^Chat_[0-9a-fA-F]{32}$")

_FROMUSERNAME_ATTR_RE = re.compile(r"""fromusername\s*=\s*(?:"([^"]+)"|'([^']+)')""", re.IGNORECASE)
_FROMUSERNAME_TAG_RE = re.compile(r"<fromusername>(.*?)</fromusername>", re.IGNORECASE)
_PREFIX_RE = re.compile(r"^([^\s:：]{1,120})[:：]\s*(.*)$", re.DOTALL)

_REQUIRED_COLUMNS = ("type", "createtime", "message", "des")
_KNOWN_TYPE_NUMBERS = frozenset({1, 3, 34, 42, 43, 62, 47, 48, 49, 50, 10000, 10002, 1000})

# Names that show up before ":" in ordinary text and must not be mistaken for
# a group sender prefix.
_NOT_SENDER_PREFIX = frozenset({"http", "https", "ftp", "mailto", "file", "wxid"})


def _looks_like_name(text: str) -> bool:
    if not text or len(text) > 80:
        return False
    bad = sum(1 for char in text if ord(char) < 32 or 0x7F <= ord(char) < 0xA0)
    return bad == 0


def decode_remark(blob: object) -> str:
    """Decode legacy dbContactRemark into a display name (empty when unusable).

    WeAnalyse 1.0 read blob[1] as the byte length and blob[2:2+length] as the
    UTF-8 name.  We try that exact layout first, then a protobuf varint length
    after a 0x0a field tag, then plain UTF-8.  Never raises.
    """
    if blob is None:
        return ""
    if isinstance(blob, str):
        return blob.strip()
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        return ""
    data = bytes(blob)
    if not data:
        return ""

    candidates: list[bytes] = []
    # Exact WeAnalyse 1.0 layout: blob[1] = byte length, blob[2:2+length] = name.
    if len(data) >= 2:
        length = data[1]
        if 1 <= length <= len(data) - 2:
            candidates.append(data[2: 2 + length])
    # Protobuf varint length variant (longer names): tag 0x0a + varint + bytes.
    if data[0] == 0x0A and len(data) >= 2:
        index = 1
        shift = 0
        length = 0
        terminated = False
        while index < len(data) and shift < 28:
            byte = data[index]
            index += 1
            length |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                terminated = True
                break
            shift += 7
        if terminated and 0 < length <= len(data) - index:
            candidates.append(data[index: index + length])
    # Last resort: the blob may just be UTF-8 text.
    candidates.append(data)

    for raw in candidates:
        try:
            name = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            continue
        if _looks_like_name(name):
            return name
    return ""


def _find_message_db(root: Path, warnings: list[str]) -> tuple[Path, Path | None]:
    """Locate MM.sqlite (or a sqlite file containing Chat_ tables) and contacts."""
    if root.is_file():
        if root.name.lower() in ("wcdb_contact.sqlite", "wcdb_contact.db"):
            raise SourceError(
                "传入的是联系人库 WCDB_Contact.sqlite，里面没有聊天消息。",
                "下一步：请改为传入同目录的 MM.sqlite 文件，或直接传入整个导出目录。",
            )
        mm_path = root
        search_root = root.parent
    else:
        search_root = root
        candidates = [
            candidate
            for candidate in search_root.rglob("*")
            if candidate.is_file() and candidate.name.lower() == "mm.sqlite" and "__MACOSX" not in candidate.parts
        ]
        if not candidates:
            # Be forgiving about the file name: accept any sqlite that holds Chat_ tables.
            other_sqlite = [
                candidate
                for candidate in iter_files(search_root, [".sqlite", ".db", ".sqlite3"])
                if candidate.name.lower() != "wcdb_contact.sqlite"
            ]
            candidates = [candidate for candidate in other_sqlite if _has_chat_tables(candidate)]
            if candidates:
                warnings.append(
                    f"未找到名为 MM.sqlite 的文件，已改用包含 Chat_ 消息表的 {candidates[0].name}。"
                )
        if not candidates:
            raise SourceError(
                f"在目录 {root} 中没有找到 legacy iOS 的 MM.sqlite（聊天消息库）。",
                "下一步：请确认目录里有 MM.sqlite 与 WCDB_Contact.sqlite，或直接传入 MM.sqlite 文件。",
            )
        candidates.sort(key=lambda item: (len(item.parts), str(item).lower()))
        mm_path = candidates[0]

    contact_path: Path | None = None
    for name in ("WCDB_Contact.sqlite", "wcdb_contact.sqlite", "WCDB_Contact.db"):
        candidate = mm_path.parent / name
        if candidate.is_file():
            contact_path = candidate
            break
    if contact_path is None:
        for candidate in search_root.rglob("*"):
            if candidate.is_file() and candidate.name.lower() == "wcdb_contact.sqlite":
                contact_path = candidate
                break
    return mm_path, contact_path


def _has_chat_tables(path: Path) -> bool:
    try:
        conn = connect_readonly_sqlite(path)
    except SourceError:
        return False
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        return any(CHAT_TABLE_RE.match(str(row[0])) for row in rows)
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def _load_contacts(contact_path: Path | None, warnings: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """Return (name by wxid, wxid by Chat_<md5> table)."""
    if contact_path is None:
        warnings.append(
            "未找到联系人库 WCDB_Contact.sqlite：会话名将使用表 id，群发送者与备注无法解析。"
        )
        return {}, {}

    try:
        conn = connect_readonly_sqlite(contact_path)
    except SourceError as exc:
        warnings.append(f"联系人库无法打开（{exc.message}）：已回退到 wxid / 表 id。")
        return {}, {}

    names: dict[str, str] = {}
    wxid_by_table: dict[str, str] = {}
    try:
        tables = [str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        friend_table = next((name for name in tables if name.lower() == "friend"), None)
        if friend_table is None:
            warnings.append("联系人库中没有 Friend 表：已回退到 wxid / 表 id。")
            return {}, {}
        columns = [str(row[1]) for row in conn.execute(f"PRAGMA table_info({quote_identifier(friend_table)})")]
        lower_columns = {column.lower(): column for column in columns}
        if "username" not in lower_columns:
            warnings.append("联系人库 Friend 表缺少 userName 列：已回退到 wxid / 表 id。")
            return {}, {}
        username_col = lower_columns["username"]
        remark_col = lower_columns.get("dbcontactremark")
        select_cols = quote_identifier(username_col)
        if remark_col:
            select_cols += ", " + quote_identifier(remark_col)
        sql = f"SELECT {select_cols} FROM {quote_identifier(friend_table)}"
        cursor = conn.execute(sql)
        while True:
            rows = cursor.fetchmany(1000)
            if not rows:
                break
            for row in rows:
                try:
                    wxid = decode_text(row[0]).strip()
                    if not wxid:
                        continue
                    name = decode_remark(row[1]) if remark_col and len(row) > 1 else ""
                    if not name:
                        name = wxid
                    names[wxid] = name
                    table = "Chat_" + hashlib.md5(wxid.encode("utf-8")).hexdigest()
                    wxid_by_table[table] = wxid
                except Exception:  # noqa: BLE001 - one bad contact row must not kill the load
                    continue
    except sqlite3.Error as exc:
        warnings.append(f"读取联系人库失败（{exc}）：已回退到 wxid / 表 id。")
        return {}, {}
    finally:
        conn.close()
    return names, wxid_by_table


def _parse_group_sender(content: str) -> tuple[str | None, str]:
    """Extract a group sender key and the message body.

    Returns (sender_wxid_or_name, body).  Sender is None when no sender is
    encoded in the payload.  XML fromusername attributes take priority over the
    leading "wxid_x:\ncontent" prefix format.
    """
    if not content:
        return None, content
    match = _FROMUSERNAME_ATTR_RE.search(content)
    if match is not None:
        key = (match.group(1) or match.group(2) or "").strip()
        if key:
            return key, content
    tag = _FROMUSERNAME_TAG_RE.search(content)
    if tag is not None:
        key = tag.group(1).strip()
        if key:
            return key, content
    prefix = _PREFIX_RE.match(content.lstrip())
    if prefix is not None:
        key = prefix.group(1).strip()
        if key and not key.startswith("<") and key.lower() not in _NOT_SENDER_PREFIX and not key.isdigit():
            return key, prefix.group(2)
    return None, content


def _classify_conversation(wxid: str | None) -> str:
    if not wxid:
        return "unknown"
    if "@chatroom" in wxid:
        return "group"
    if wxid.startswith("gh_"):
        return "official"
    return "friend"


def load_legacy_ios(
    path: str | Path, *, source_path: str | None = None, timezone: str = "Asia/Shanghai"
) -> Dataset:
    """Load a legacy iOS WeChat backup into a sorted Dataset."""
    root = Path(path)
    warnings: list[str] = []
    mm_path, contact_path = _find_message_db(root, warnings)
    contacts, wxid_by_table = _load_contacts(contact_path, warnings)

    try:
        conn = connect_readonly_sqlite(mm_path)
    except SourceError as exc:
        raise SourceError(
            f"无法打开 legacy iOS 消息库 {mm_path.name}：{exc.message}",
            "下一步：请确认 MM.sqlite 是从 iOS 备份中取出的未损坏文件；必要时重新导出后重试。",
        ) from exc

    messages: list[Message] = []
    skipped_bad_time = 0
    skipped_bad_direction = 0
    unknown_type_count = 0
    skipped_tables: list[str] = []
    total_tables = 0

    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Chat_%'"
        ).fetchall()
        raw_table_names = [str(row[0]) for row in rows]
        chat_tables = sorted(name for name in raw_table_names if CHAT_TABLE_RE.match(name))
        rejected = [name for name in raw_table_names if not CHAT_TABLE_RE.match(name)]
        if rejected:
            warnings.append(
                f"忽略 {len(rejected)} 个不符合 Chat_<32位hex> 命名的表：{', '.join(rejected[:5])}。"
            )
        if not chat_tables:
            raise SourceError(
                f"在 {mm_path.name} 中没有找到 Chat_<32位hex> 消息表，可能不是 legacy iOS 的 MM.sqlite。",
                "下一步：请确认文件是 iOS 备份里的 MM.sqlite；新版 Windows 微信请改用 WDA JSON 或 WeChatMsg CSV 导出。",
            )
        total_tables = len(chat_tables)

        for table in chat_tables:
            info = conn.execute(f"PRAGMA table_info({quote_identifier(table)})").fetchall()
            columns = [str(row[1]) for row in info]
            lower_columns = {column.lower(): column for column in columns}
            missing = [name for name in _REQUIRED_COLUMNS if name not in lower_columns]
            if missing:
                skipped_tables.append(table)
                warnings.append(
                    f"跳过消息表 {table}：缺少列 {', '.join(missing)}（需要 Type、CreateTime、Message、Des）。"
                )
                continue

            type_col = lower_columns["type"]
            time_col = lower_columns["createtime"]
            message_col = lower_columns["message"]
            des_col = lower_columns["des"]
            sql = (
                "SELECT " + quote_identifier(type_col) + ", " + quote_identifier(time_col)
                + ", " + quote_identifier(message_col) + ", " + quote_identifier(des_col)
                + " FROM " + quote_identifier(table)
            )

            wxid = wxid_by_table.get(table)
            if wxid is None:
                conversation_kind = "unknown"
                conversation_name = table
                is_group = False
            else:
                conversation_kind = _classify_conversation(wxid)
                conversation_name = contacts.get(wxid) or wxid
                is_group = conversation_kind == "group"

            try:
                cursor = conn.execute(sql)
                while True:
                    batch = cursor.fetchmany(2000)
                    if not batch:
                        break
                    for raw_type, raw_time, raw_message, raw_des in batch:
                        timestamp = coerce_epoch(raw_time)
                        if timestamp is None:
                            timestamp = parse_time_text(raw_time, timezone=timezone)
                        if timestamp is None:
                            skipped_bad_time += 1
                            continue

                        content = clean_text(raw_message)
                        type_number = coerce_int(raw_type)
                        kind = legacy_kind_for(raw_type, content)
                        if type_number is not None and type_number not in _KNOWN_TYPE_NUMBERS:
                            unknown_type_count += 1

                        des = coerce_int(raw_des)
                        if des is None:
                            is_self: bool | None = None
                            skipped_bad_direction += 1
                        else:
                            is_self = des == 0

                        if kind == "system":
                            text = "撤回消息" if ("撤回" in content or "recalled a message" in content.lower()) else content.strip()
                            sender = "系统"
                            is_self = None
                        elif is_self is True:
                            sender = "我"
                            text = content.strip() if kind == "text" else summarize_non_text(kind, content)
                        elif is_self is False and is_group:
                            sender_key, body = _parse_group_sender(content)
                            if sender_key is None:
                                sender = "未知"
                                body = content
                            else:
                                sender = contacts.get(sender_key, sender_key) or sender_key
                            text = body.strip() if kind == "text" else summarize_non_text(kind, body)
                        elif is_self is False:
                            sender = conversation_name
                            text = content.strip() if kind == "text" else summarize_non_text(kind, content)
                        else:
                            sender = "未知"
                            text = content.strip() if kind == "text" else summarize_non_text(kind, content)

                        messages.append(
                            Message(
                                timestamp=int(timestamp),
                                conversation_id=table,
                                conversation_name=conversation_name,
                                conversation_kind=conversation_kind,
                                is_self=is_self,
                                sender=sender or "未知",
                                kind=kind,
                                text=text or "",
                            )
                        )
            except sqlite3.Error as exc:
                skipped_tables.append(table)
                warnings.append(f"读取消息表 {table} 时出错：{exc}；已跳过该表。")
                continue
    except sqlite3.DatabaseError as exc:
        raise SourceError(
            f"读取 {mm_path.name} 失败：{exc}（文件可能不是有效的 SQLite 数据库）。",
            "下一步：请确认 MM.sqlite 是完整未加密的旧版 iOS 备份数据库；损坏的文件需要重新导出。",
        ) from exc
    finally:
        conn.close()

    if skipped_bad_time:
        warnings.append(f"跳过 {skipped_bad_time} 条时间无法解析的消息。")
    if skipped_bad_direction:
        warnings.append(f"有 {skipped_bad_direction} 条消息的 Des 收发标记无法解析，已按方向未知处理。")
    if unknown_type_count:
        warnings.append(
            f"有 {unknown_type_count} 条消息使用了未收录的数字类型，已按内容特征归类（多数为 other）。"
        )
    if skipped_tables:
        warnings.append(f"共跳过 {len(skipped_tables)} 个有问题的消息表。")

    if not messages:
        detail = ("；".join(warnings[:3]) + "。") if warnings else ""
        raise SourceError(
            f"未能从 {mm_path.name} 读取到任何可分析的消息。{detail}",
            "下一步：请运行 weanalyse inspect 查看数据提示，或确认导出的 MM.sqlite 是否完整。",
            warnings=warnings,
        )

    contact_note = "联系人库：已加载" if contacts else "联系人库：未找到"
    note = f"{total_tables} 个会话表 · {contact_note}"
    dataset = make_dataset(
        messages,
        format="legacy-ios",
        path=str(source_path if source_path is not None else path),
        label="iOS 旧版备份 · MM.sqlite",
        note=note,
        warnings=warnings,
    )
    return dataset
