r"""WeChat 4.x local database reader (optional; needs wechatauto-replica).

The user's Windows WeChat 4.x keeps an SQLCipher 4 database under
xwechat_files/<account>/db_storage.  This adapter reads it through the
third-party read-only component wechatauto-replica (import name wechatauto).
Nothing here implements decryption or touches process memory itself: WeChatDB
does that.  If the package is missing we raise SourceError with the optional
dependency install hint.

Accepted input paths (normalised by resolve_wechat4_path):

* the xwechat_files root (WeChatDB auto-selects the account);
* an account directory such as wxid_..._59c9 (has db_storage);
* the db_storage directory itself;
* xwechat_files\Backup\<wxid> — those are RMFH encrypted metadata only, so we
  fall back to the same-account db_storage directory and add a warning.

Reading strategy
----------------
We never call the expensive "load all messages" path.  After WeChatDB opens
(decrypts) the workdir copies, we enumerate each message shard's Msg_% tables
and query:

    SELECT local_id, local_type, server_id, real_sender_id, create_time,
           message_content, packed_info_data, sort_seq
      FROM "Msg_<md5>" WHERE create_time >= ? AND create_time <= ?

The shard TimeStamp table is used only as a cheap time hint to skip whole
shards that cannot overlap the requested window; a missing/garbled TimeStamp
simply means "scan this shard".  real_sender_id is resolved through that
shard's Name2Id map (db._name2id_map(conn)), sender usernames through
db._nickname_index(); sender_username == db.wxid means is_self.

If the private helpers vanish in a future wechatauto release, we degrade to
db.get_messages(user, limit, offset) pagination, filter in Python and add a
warning (that path is much slower).

Known limitations
-----------------
* Local type codes change between WeChat releases.  The mapping below covers
  WeChat 4.2.x and logs how many unmapped codes were seen; unmapped codes are
  content-sniffed and finally classified as "other".
* WeChat 4.x group text from other members usually starts with
  "<sender_username>:\n<body>"; the prefix is removed from text messages (and
  used as a sender fallback when Name2Id resolution fails).
* This module lazily imports wechatauto only inside load_wechat4; detect_format
  and path normalisation are pure filesystem logic and never need it.
"""
from __future__ import annotations

import importlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from datetime import time as dt_time
from pathlib import Path
from typing import Any, Mapping

from ..models import Dataset, MediaRef, Message, get_zoneinfo, normalize_message_kind, parse_date
from ._common import (
    SourceError,
    clean_text,
    coerce_epoch,
    coerce_int,
    kind_from_content,
    make_dataset,
    quote_identifier,
)

__all__ = [
    "WECHAT4_LABEL",
    "WECHAT4_TYPE_KINDS",
    "WeChat4Location",
    "resolve_wechat4_path",
    "looks_like_wechat4_path",
    "kind_from_wechat4_type",
    "kind_from_wechat4_display_name",
    "strip_group_sender_prefix",
    "normalize_wechat4_row",
    "load_wechat4",
]

WECHAT4_LABEL = "本机微信 4.x · 数据库直读"

# local_type -> canonical kind (CONTRACT section 2.6).  Values above 2**32 are
# appmsg subtypes packed as (subtype << 32) | 49.
WECHAT4_TYPE_KINDS: dict[int, str] = {
    1: "text",
    3: "image",
    34: "voice",
    43: "video",
    47: "sticker",
    11000: "sticker",
    48: "location",
    50: "call",
    10000: "system",
    42: "card",
    66: "card",
    49: "link",
    244813135921: "quote",          # 57 << 32 | 49
    21474836529: "link",             # 5 << 32 | 49
    292057776177: "link",            # 68 << 32 | 49
    12884901937: "link",             # 3 << 32 | 49
    4294967345: "link",              # 1 << 32 | 49
    326417514545: "link",            # 76 << 32 | 49
    17179869233: "link",             # 4 << 32 | 49
    141733920817: "applet",          # 33 << 32 | 49
    154618822705: "applet",          # 36 << 32 | 49
    25769803825: "file",             # 6 << 32 | 49
    8589934592049: "transfer",       # 2000 << 32 | 49
    8594229559345: "redpacket",       # 2001 << 32 | 49
    219043332145: "video",           # 51 << 32 | 49
    # Additional packed sticker codes observed in WeChat 4.2.1.11 exports.
    73014455032: "sticker",
    231928244984: "sticker",
    30064782072: "sticker",
    64424520440: "sticker",
    68719487736: "sticker",
    # Legacy system numbers occasionally seen in exported/shared 4.x dbs.
    10002: "system",
    1000: "system",
}

_DISPLAY_KIND: dict[str, str] = {
    "文本": "text",
    "图片": "image",
    "语音": "voice",
    "视频": "video",
    "动画表情": "sticker",
    "位置": "location",
    "音视频通话": "call",
    "系统消息": "system",
    "红包": "redpacket",
}

_PREFIX_RE = re.compile(r"^([^\s:：]{1,120})[:：]\s*(.*)$", re.DOTALL)
_NOT_PREFIX = frozenset({"http", "https", "ftp", "mailto", "file", "www"})


# ---------------------------------------------------------------------------
# Path normalisation (pure filesystem logic — no wechatauto import)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WeChat4Location:
    """Where WeChatDB should look, plus what kind of path the user supplied."""

    db_root: Path          # xwechat_files root (WeChatDB db_dir)
    account: str | None    # account directory name; None lets WeChatDB auto-pick
    input_kind: str        # root | account | db_storage | backup
    warning: str = ""


def _account_dirs(root: Path) -> list[Path]:
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    found: list[Path] = []
    for child in children:
        try:
            if child.is_dir() and (child / "db_storage").is_dir():
                found.append(child)
        except OSError:
            continue
    found.sort(key=lambda item: item.name.lower())
    return found


def _looks_like_db_storage(path: Path) -> bool:
    return (path / "message").is_dir() or (path / "contact").is_dir() or (path / "session").is_dir()


def resolve_wechat4_path(path: str | Path) -> WeChat4Location | None:
    """Map any accepted WeChat 4.x path form to a WeChatDB location.

    Returns None when the path is not a WeChat 4.x data directory.  Raises
    SourceError for a Backup path where no same-account db_storage exists.
    """
    try:
        candidate = Path(path).expanduser()
    except (TypeError, ValueError, OSError):
        return None
    try:
        if not candidate.is_dir():
            return None
    except OSError:
        return None

    name = candidate.name.lower()

    if name == "db_storage":
        if not _looks_like_db_storage(candidate):
            return None
        account_dir = candidate.parent
        return WeChat4Location(
            db_root=account_dir.parent, account=account_dir.name, input_kind="db_storage"
        )

    if (candidate / "db_storage").is_dir():
        return WeChat4Location(db_root=candidate.parent, account=candidate.name, input_kind="account")

    accounts = _account_dirs(candidate)
    if accounts:
        # Let WeChatDB auto-select the account (its _pick_account logic knows
        # which account has a usable key in the running WeChat process).
        return WeChat4Location(db_root=candidate, account=None, input_kind="root")

    if candidate.parent.name.lower() == "backup" and name.startswith("wxid_"):
        root = candidate.parent.parent
        matches = [account for account in _account_dirs(root) if account.name.lower().startswith(name)]
        if not matches:
            raise SourceError(
                f"Backup 目录 {candidate} 只有 RMFH 加密元数据，不能直接解析，且未找到同账号的 db_storage。",
                f"下一步：请在 {root} 下找到形如 {name}_xxxx 的账号目录（含 db_storage），"
                "把该账号目录或 xwechat_files 根目录传给 WeAnalyse。",
            )
        chosen = matches[0]
        extra = "（存在多个同前缀账号，已选择排序最前的账号）" if len(matches) > 1 else ""
        warning = (
            f"Backup 是 RMFH 加密元数据，不能直接解析；已改用同账号 db_storage：{chosen.name}{extra}。"
        )
        return WeChat4Location(db_root=root, account=chosen.name, input_kind="backup", warning=warning)

    return None


def looks_like_wechat4_path(path: str | Path) -> bool:
    """True when *path* (or its Backup-style form) belongs to a WeChat 4.x db."""
    try:
        return resolve_wechat4_path(path) is not None
    except SourceError:
        # A Backup path with no same-account db_storage still is a wechat4
        # path; let load_wechat4 surface the actionable error.
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Pure row normalisation helpers
# ---------------------------------------------------------------------------


def kind_from_wechat4_type(local_type: object, content: str = "") -> str:
    """Map a WeChat 4.x local_type code to a canonical kind (contract map)."""
    code = coerce_int(local_type)
    if code is not None and code in WECHAT4_TYPE_KINDS:
        return WECHAT4_TYPE_KINDS[code]
    sniffed = kind_from_content(content)
    return sniffed or "other"


def kind_from_wechat4_display_name(name: object, content: str = "") -> str:
    """Kind from the friendly type name (get_messages fallback has no code)."""
    key = str(name or "").strip()
    if key in _DISPLAY_KIND:
        return _DISPLAY_KIND[key]
    if key == "文件/链接/卡片":
        sniffed = kind_from_content(content)
        return sniffed or "link"
    mapped = normalize_message_kind(key)
    if mapped != "other":
        return mapped
    sniffed = kind_from_content(content)
    return sniffed or "other"


def strip_group_sender_prefix(content: str, expected: str | None = None) -> tuple[str | None, str]:
    """Split the 4.x group prefix ("<sender_username>:\n<body>") from text.

    Returns (sender_key_or_None, body).  A pure numeric prefix (e.g. "12:30
    ...") is only accepted when it equals the expected sender username
    resolved from Name2Id.
    """
    if not content:
        return None, content
    match = _PREFIX_RE.match(content.lstrip())
    if match is None:
        return None, content
    prefix = match.group(1).strip()
    if not prefix or prefix.startswith("<") or prefix.lower() in _NOT_PREFIX:
        return None, content
    if prefix.isdigit() and prefix != (expected or ""):
        return None, content
    return prefix, match.group(2)


def _media_ref(
    db: Any,
    exported: Mapping[str, Any],
    *,
    conversation_id: str,
    shard: object,
) -> MediaRef | None:
    """Build a locator only when every required source field is reliable."""
    local_type = coerce_int(exported.get("type_code"))
    if local_type is None:
        local_type = coerce_int(exported.get("local_type"))
    if local_type is None:
        return None
    if local_type not in {3, 34, 43} and WECHAT4_TYPE_KINDS.get(local_type) != "sticker":
        return None

    local_id = coerce_int(exported.get("local_id"))
    source_root = str(getattr(db, "db_dir", "") or "")
    account = str(getattr(db, "account", "") or "")
    shard_name = str(shard or "")
    if not all((source_root, account, conversation_id, shard_name)) or local_id is None or local_id <= 0:
        return None
    server_id = coerce_int(exported.get("server_id"))
    if server_id is not None and server_id < 0:
        return None
    return MediaRef(
        provider="wechat4",
        source_root=source_root,
        account=account,
        conversation_id=conversation_id,
        local_id=local_id,
        local_type=local_type,
        shard=shard_name,
        server_id=0 if server_id is None else server_id,
    )


def normalize_wechat4_row(
    row: Mapping[str, Any],
    *,
    conversation_id: str,
    conversation_name: str,
    conversation_kind: str,
    sender_username: str = "",
    nickname_index: Mapping[str, str] | None = None,
    self_username: str = "",
) -> Message:
    """Turn one WeChat 4 exported row into a normalized Message (pure function).

    row is the dict produced by WeChatDB._export_row (keys: type_code,
    content, create_time, sender_id, local_id, ...) or a get_messages dict
    (which has a type display name instead of type_code).  Raises ValueError
    when create_time is not a usable epoch.
    """
    timestamp = coerce_epoch(row.get("create_time"))
    if timestamp is None:
        raise ValueError("invalid create_time")

    content = clean_text(row.get("content") or "").strip()
    type_code = row.get("type_code")
    if type_code is None:
        kind = kind_from_wechat4_display_name(row.get("type"), content)
    else:
        kind = kind_from_wechat4_type(type_code, content)

    nicknames = nickname_index or {}
    is_group = conversation_kind == "group"
    prefix: str | None = None
    body = content
    if is_group:
        prefix, body = strip_group_sender_prefix(content, expected=str(sender_username or "") or None)

    if kind == "system":
        is_self: bool | None = None
        sender = "系统"
        text = content
    else:
        sender_username = str(sender_username or "").strip()
        own = str(self_username or "").strip()
        if own and (sender_username == own or (not sender_username and prefix == own)):
            is_self = True
            sender = "我"
        elif sender_username:
            is_self = False
            if is_group:
                sender = nicknames.get(sender_username) or sender_username
            else:
                sender = conversation_name or "未知"
        else:
            # Missing Name2Id resolution: do not guess direction.  The prefix
            # (when present) is still useful as a display/sender fallback.
            is_self = None
            if is_group:
                sender = nicknames.get(prefix or "") or prefix or "未知"
            else:
                sender = conversation_name or "未知"
        text = body.strip() if prefix is not None else content

    return Message(
        timestamp=int(timestamp),
        conversation_id=conversation_id,
        conversation_name=conversation_name or conversation_id or "未命名会话",
        conversation_kind=conversation_kind,
        is_self=is_self,
        sender=sender or "未知",
        kind=kind,
        text=text,
    )


# ---------------------------------------------------------------------------
# Lazy dependency / WeChatDB factory
# ---------------------------------------------------------------------------


def _open_wechatdb(db_root: Path, account: str | None) -> tuple[Any, Mapping[int, str]]:
    """Import wechatauto lazily, open WeChatDB and return (db, MSG_TYPE_NAMES).

    Kept as a module-level hook so tests can inject a fake DB without
    installing wechatauto.
    """
    try:
        module = importlib.import_module("wechatauto")
        db_module = importlib.import_module("wechatauto.db")
    except Exception as exc:  # ImportError, ModuleNotFoundError, broken install
        raise SourceError(
            "未安装 wechat4 直读可选依赖 wechatauto-replica，无法读取本机微信 4.x 数据库。",
            '下一步：请运行 pip install -e ".[wechat4]"（或 pip install "wechatauto-replica>=1.3.0.13"），'
            "然后重新运行；如果不需要直读本机数据库，仍可使用 JSON / CSV / legacy-iOS / WIF。",
        ) from exc

    kwargs: dict[str, Any] = {"db_dir": str(db_root)}
    if account:
        kwargs["account"] = account
    try:
        db = module.WeChatDB(**kwargs)
    except Exception as exc:  # key extraction / account selection problems
        raise SourceError(
            f"无法打开本机微信 4.x 数据库（{type(exc).__name__}: {exc}）。",
            "下一步：请确认微信已登录并保持窗口打开（WeChatDB 需要从运行中的微信读取数据库密钥），"
            "并确认传入的是正确的账号目录；可运行 weanalyse doctor 查看 wechat4 依赖状态。",
        ) from exc
    return db, getattr(db_module, "MSG_TYPE_NAMES", {}) or {}


# ---------------------------------------------------------------------------
# Time window
# ---------------------------------------------------------------------------


def _resolve_window(start: object, end: object, timezone: str) -> tuple[int | None, int | None]:
    """Convert inclusive local-date bounds into epoch seconds."""
    try:
        tz = get_zoneinfo(timezone)
    except ValueError as exc:
        raise SourceError(
            str(exc), "下一步：请使用 IANA 时区名，例如 Asia/Shanghai。"
        ) from exc
    try:
        start_day = parse_date(start) if start is not None else None
        end_day = parse_date(end) if end is not None else None
    except ValueError as exc:
        raise SourceError(
            f"日期筛选参数无效：{exc}",
            "下一步：请使用 YYYY-MM-DD 格式（例如 2026-01-01），并确保 --from 不晚于 --to。",
        ) from exc
    if start_day is not None and end_day is not None and start_day > end_day:
        raise SourceError(
            f"开始日期 {start_day.isoformat()} 不能晚于结束日期 {end_day.isoformat()}。",
            "下一步：请调整 --from / --to 参数。",
        )
    lo = int(datetime.combine(start_day, dt_time.min, tzinfo=tz).timestamp()) if start_day else None
    hi = int(datetime.combine(end_day, dt_time.max, tzinfo=tz).timestamp()) if end_day else None
    return lo, hi


# ---------------------------------------------------------------------------
# Workdir SQL reading (fast path)
# ---------------------------------------------------------------------------


def _select_shards(
    infos: list[tuple[str, sqlite3.Connection, int | None, list[str]]],
    lo: int | None,
    hi: int | None,
) -> list[tuple[str, sqlite3.Connection, int | None, list[str]]]:
    """Skip whole shards using TimeStamp as a time hint.

    WCDB message shards are chronological slices; in the observed WeChat 4.2
    layout TimeStamp <= MIN(create_time) of the shard and the previous shard's
    max is bounded by the next shard's TimeStamp.  We only use the hint to skip
    shards that cannot contain rows in the window; if TimeStamp is absent or
    unreadable we keep the shard and rely on the SQL WHERE filter.
    """
    # A missing TimeStamp breaks the chronological chain.  In that case the
    # previous shard's upper bound is unknown too: never borrow the next
    # *known* timestamp across a gap and accidentally skip an older shard.
    has_unknown_timestamp = any(info[2] is None for info in infos)
    timed = sorted([info for info in infos if info[2] is not None], key=lambda info: info[2])
    upper_by_rel: dict[str, int | None] = {}
    for index, info in enumerate(timed):
        upper_by_rel[info[0]] = timed[index + 1][2] if index + 1 < len(timed) else None

    selected: list[tuple[str, sqlite3.Connection, int | None, list[str]]] = []
    for info in infos:
        shard_ts = info[2]
        if shard_ts is not None:
            if hi is not None and shard_ts > hi:
                continue
            upper = None if has_unknown_timestamp else upper_by_rel.get(info[0])
            if lo is not None and upper is not None and upper < lo:
                continue
        selected.append(info)
    return selected


def _load_via_workdir(
    db: Any,
    msg_type_names: Mapping[int, str],
    *,
    lo: int | None,
    hi: int | None,
) -> tuple[list[Message], dict[str, Any]]:
    """Read only the requested create_time window straight from workdir sqlite."""
    md5_index = db._build_md5_index() or {}
    nickname_index = db._nickname_index() or {}
    self_username = str(getattr(db, "wxid", "") or "")
    rels = list(db._message_dbs() or [])
    stats: dict[str, Any] = {
        "unmapped_types": 0,
        "bad_time": 0,
        "unresolved_senders": 0,
        "duplicate_server_ids": 0,
        "tables": 0,
        "shards": 0,
        "warnings": [],
    }
    records: list[tuple[tuple[int, str, int], Message]] = []
    seen_server_ids: dict[tuple[str, int], int] = {}

    infos: list[tuple[str, sqlite3.Connection, int | None, list[str]]] = []
    connections: list[sqlite3.Connection] = []
    try:
        for rel in rels:
            conn = db._open(rel)
            connections.append(conn)
            try:
                conn.row_factory = sqlite3.Row
            except Exception:  # noqa: BLE001 - exotic connection wrappers
                pass
            shard_ts: int | None = None
            try:
                row = conn.execute("SELECT timestamp FROM TimeStamp LIMIT 1").fetchone()
                if row is not None and row[0] is not None:
                    candidate_ts = int(row[0])
                    # Only trust a plausible epoch; a zero/garbage TimeStamp is
                    # treated as "unknown" so the shard is never skipped.
                    if 1_000_000_000 <= candidate_ts <= 4_102_444_800:
                        shard_ts = candidate_ts
            except (sqlite3.Error, TypeError, ValueError):
                shard_ts = None
            tables = [
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
                )
            ]
            infos.append((rel, conn, shard_ts, tables))

        selected = _select_shards(infos, lo, hi)
        stats["shards"] = len(selected)
        local_warnings: list[str] = []

        for rel, conn, _shard_ts, tables in selected:
            try:
                sender_map = db._name2id_map(conn) or {}
            except (sqlite3.Error, AttributeError):
                sender_map = {}
            shard_name = str(db._shard_label(conn) or "")
            for table in tables:
                md5 = table[4:]
                username = str(md5_index.get(md5, "") or "")
                if username:
                    if "@chatroom" in username:
                        conv_kind = "group"
                    elif username.startswith("gh_"):
                        conv_kind = "official"
                    else:
                        conv_kind = "friend"
                    conversation_id = username
                    conversation_name = str(nickname_index.get(username) or username)
                else:
                    conv_kind = "unknown"
                    conversation_id = md5 or table
                    conversation_name = md5 or "未命名会话"

                where: list[str] = []
                params: list[int] = []
                if lo is not None:
                    where.append("create_time >= ?")
                    params.append(lo)
                if hi is not None:
                    where.append("create_time <= ?")
                    params.append(hi)
                sql = (
                    "SELECT local_id, local_type, server_id, real_sender_id, create_time, "
                    "message_content, packed_info_data, sort_seq FROM " + quote_identifier(table)
                )
                if where:
                    sql += " WHERE " + " AND ".join(where)

                try:
                    cursor = conn.execute(sql, params)
                except sqlite3.Error as exc:
                    local_warnings.append(f"读取消息表 {table} 失败：{exc}；已跳过。")
                    continue
                stats["tables"] += 1
                while True:
                    batch = cursor.fetchmany(2000)
                    if not batch:
                        break
                    for row in batch:
                        try:
                            exported = db._export_row(row, msg_type_names)
                        except Exception as exc:  # noqa: BLE001 - one bad row must not kill the load
                            local_warnings.append(
                                f"跳过无法导出的一行（{type(exc).__name__}: {exc}）。"
                            )
                            continue
                        code = coerce_int(exported.get("type_code"))
                        if code is not None and code not in WECHAT4_TYPE_KINDS:
                            stats["unmapped_types"] += 1
                        sender_username = ""
                        try:
                            sender_id = exported.get("sender_id")
                            if sender_id is not None:
                                sender_username = str(sender_map.get(int(sender_id), "") or "")
                        except (TypeError, ValueError):
                            sender_username = ""
                        try:
                            message = normalize_wechat4_row(
                                exported,
                                conversation_id=conversation_id,
                                conversation_name=conversation_name,
                                conversation_kind=conv_kind,
                                sender_username=sender_username,
                                nickname_index=nickname_index,
                                self_username=self_username,
                            )
                        except ValueError:
                            stats["bad_time"] += 1
                            continue
                        message.media = _media_ref(
                            db, exported, conversation_id=username, shard=shard_name
                        )
                        local_id = exported.get("local_id")
                        try:
                            lid = int(local_id)
                        except (TypeError, ValueError):
                            lid = 0
                        record = ((message.timestamp, shard_name, lid), message)
                        server_id = coerce_int(exported.get("server_id"))
                        if server_id is not None and server_id > 0:
                            # local_id is only unique inside one shard.  A
                            # positive server_id identifies the same synced
                            # message when overlapping shards contain it twice.
                            server_key = (conversation_id, server_id)
                            previous_index = seen_server_ids.get(server_key)
                            if previous_index is not None:
                                stats["duplicate_server_ids"] += 1
                                previous = records[previous_index][1]
                                if previous.is_self is None and previous.kind != "system" and message.is_self is not None:
                                    stats["unresolved_senders"] = max(0, stats["unresolved_senders"] - 1)
                                    records[previous_index] = record
                                continue
                            seen_server_ids[server_key] = len(records)
                        if message.is_self is None and message.kind != "system":
                            stats["unresolved_senders"] += 1
                        records.append(record)
        stats["warnings"] = local_warnings
    finally:
        for conn in connections:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    records.sort(key=lambda item: item[0])
    return [message for _key, message in records], stats


# ---------------------------------------------------------------------------
# Fallback: public get_messages pagination
# ---------------------------------------------------------------------------


def _load_via_get_messages(
    db: Any,
    msg_type_names: Mapping[int, str],
    *,
    lo: int | None,
    hi: int | None,
) -> tuple[list[Message], dict[str, Any]]:
    """Slow degraded path used only when the private SQL helpers disappear."""
    nickname_index = db._nickname_index() or {}
    self_username = str(getattr(db, "wxid", "") or "")
    chats = db.list_message_chats() or []
    stats: dict[str, Any] = {
        "unmapped_types": 0,
        "bad_time": 0,
        "unresolved_senders": 0,
        "duplicate_server_ids": 0,
        "tables": 0,
        "shards": 0,
        "warnings": [],
    }
    records: list[tuple[tuple[int, str, int], Message]] = []
    seen_server_ids: dict[tuple[str, int], int] = {}
    page = 500

    for chat in chats:
        chat_username = str(chat.get("username") or "").strip()
        username = chat_username or str(chat.get("md5") or "").strip()
        conversation_id = username or str(chat.get("md5") or "unknown")
        conversation_name = str(chat.get("name") or username or "未命名会话").strip()
        if "@chatroom" in username:
            conv_kind = "group"
        elif username.startswith("gh_"):
            conv_kind = "official"
        elif username:
            conv_kind = "friend"
        else:
            conv_kind = "unknown"
        offset = 0
        while True:
            batch = db.get_messages(username, page, offset)
            if not batch:
                break
            for raw in batch:
                timestamp = coerce_epoch(raw.get("create_time"))
                if timestamp is None:
                    stats["bad_time"] += 1
                    continue
                if lo is not None and timestamp < lo:
                    continue
                if hi is not None and timestamp > hi:
                    continue
                row = dict(raw)
                row.setdefault("type_code", None)
                try:
                    message = normalize_wechat4_row(
                        row,
                        conversation_id=username or str(chat.get("md5") or "unknown"),
                        conversation_name=conversation_name,
                        conversation_kind=conv_kind,
                        sender_username=str(raw.get("sender_username") or ""),
                        nickname_index=nickname_index,
                        self_username=self_username,
                    )
                except ValueError:
                    stats["bad_time"] += 1
                    continue
                message.media = _media_ref(
                    db, row, conversation_id=chat_username, shard=row.get("shard")
                )
                local_id = raw.get("local_id")
                try:
                    lid = int(local_id)
                except (TypeError, ValueError):
                    lid = 0
                record = ((message.timestamp, str(raw.get("shard") or ""), lid), message)
                server_id = coerce_int(row.get("server_id"))
                if server_id is not None and server_id > 0:
                    server_key = (conversation_id, server_id)
                    previous_index = seen_server_ids.get(server_key)
                    if previous_index is not None:
                        stats["duplicate_server_ids"] += 1
                        previous = records[previous_index][1]
                        if previous.is_self is None and previous.kind != "system" and message.is_self is not None:
                            stats["unresolved_senders"] = max(0, stats["unresolved_senders"] - 1)
                            records[previous_index] = record
                        continue
                    seen_server_ids[server_key] = len(records)
                if message.is_self is None and message.kind != "system":
                    stats["unresolved_senders"] += 1
                records.append(record)
            offset += len(batch)
            if len(batch) < page:
                break
            # sort_seq normally tracks create_time, but imported/migrated rows
            # are not guaranteed to be strictly ordered.  A single old row in
            # this page must not hide a later page that still contains the
            # requested window.
    records.sort(key=lambda item: item[0])
    return [message for _key, message in records], stats


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def load_wechat4(
    path: str | Path,
    *,
    start: object = None,
    end: object = None,
    timezone: str = "Asia/Shanghai",
    source_path: str | None = None,
) -> Dataset:
    """Load a local WeChat 4.x database (optionally a local-date window)."""
    location = resolve_wechat4_path(path)
    if location is None:
        raise SourceError(
            f"无法识别为微信 4.x 本机数据库目录：{path}。",
            "下一步：请传入 xwechat_files 根目录、账号目录（wxid_..._xxxx）、其 db_storage 目录，"
            "或 xwechat_files\\Backup\\<wxid> 路径。",
        )
    lo, hi = _resolve_window(start, end, timezone)
    warnings: list[str] = []
    if location.warning:
        warnings.append(location.warning)

    db, msg_type_names = _open_wechatdb(location.db_root, location.account)
    try:
        try:
            messages, stats = _load_via_workdir(db, msg_type_names, lo=lo, hi=hi)
        except SourceError:
            raise
        except Exception as exc:  # noqa: BLE001 - private API drift -> documented fallback
            warnings.append(
                f"wechatauto 私有 SQL 接口不可用（{type(exc).__name__}: {exc}），"
                "已降级为 get_messages 分页读取（较慢）。"
            )
            messages, stats = _load_via_get_messages(db, msg_type_names, lo=lo, hi=hi)
        account = str(getattr(db, "account", "") or location.account or "")
    finally:
        close = getattr(db, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass

    for warning in stats.get("warnings", []):
        warnings.append(str(warning))
    if stats.get("bad_time"):
        warnings.append(f"跳过 {stats['bad_time']} 条 create_time 无法解析的消息。")
    if stats.get("duplicate_server_ids"):
        warnings.append(
            f"跳过 {stats['duplicate_server_ids']} 条重复消息（同一会话的正 server_id 在分片或分页中重复出现）。"
        )
    if stats.get("unresolved_senders"):
        warnings.append(
            f"有 {stats['unresolved_senders']} 条消息无法解析发送者（Name2Id 未命中且无前缀），"
            "sender 已置为「未知」。"
        )
    if stats.get("unmapped_types"):
        warnings.append(
            f"有 {stats['unmapped_types']} 条消息的 local_type 未收录，已按内容特征归类或归为 other。"
        )

    if not messages:
        if lo is not None or hi is not None:
            raise SourceError(
                f"在所选日期范围内没有 wechat4 消息（{start} → {end}，时区 {timezone}）。",
                "下一步：请调整 --from / --to（可先运行 weanalyse inspect 查看数据日期范围），或去掉日期筛选。",
                warnings=warnings,
            )
        raise SourceError(
            "wechat4 数据库中没有读取到任何消息。",
            "下一步：请确认微信已登录、账号目录正确，或改用导出的 JSON / CSV / WIF 数据源。",
            warnings=warnings,
        )

    conversation_ids = {message.conversation_id for message in messages}
    warnings.append(
        f"数据来自本机微信 4.x 数据库直读：{len(conversation_ids)} 个会话、{len(messages)} 条消息"
        + (f"（{start} → {end}，{timezone}）" if (lo is not None or hi is not None) else "")
        + "。"
    )
    note = (
        f"本机微信 4.x 数据库直读 · {len(conversation_ids)} 个会话 · {len(messages)} 条消息"
        + (f" · {start} → {end}" if (lo is not None or hi is not None) else "")
        + (f" · 账号 {account}" if account else "")
    )
    return make_dataset(
        messages,
        format="wechat4",
        path=str(source_path if source_path is not None else path),
        label=WECHAT4_LABEL,
        note=note,
        warnings=warnings,
    )
