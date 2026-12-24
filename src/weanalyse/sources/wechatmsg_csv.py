"""WeChatMsg / MemoTrace CSV export adapter.

Inputs: one CSV file, a directory of *.csv (one conversation per file), or a
zip containing them (materialised by sources.load_dataset).

Column compatibility (case-insensitive, BOM / whitespace / - and _ tolerant)
----------------------------------------------------------------------------
* New Chinese export columns: 消息ID, 类型, 发送人, 时间, 内容, 备注, 昵称, 更多信息
* Old English export columns: localId, TalkerId, Type, SubType, IsSender,
  CreateTime, Status, StrContent, StrTime, Remark, NickName, Sender
  (aliases: StrTalker, Date, Timestamp, is_sender, ...)

Direction inference (best-effort, always announced in Dataset.warnings)
----------------------------------------------------------------------
1. IsSender (1/0, true/false, 是/否) wins when present and parseable.
2. Sender "我" is always me.
3. Without IsSender: a sender name that occurs across several single-chat
   files and never equals a file name / remark / nickname is taken as the
   account owner (the most frequent such name wins) and a warning explains
   the basis.
4. Sender equal to the conversation name (file stem / remark / nickname) is
   the other party.
5. Anything still ambiguous stays is_self=None with a warning telling the
   user to keep an IsSender column or use WDA JSON.

Conversation kind inference
---------------------------
TalkerId containing @chatroom -> group; gh_ prefix -> official; other
TalkerId -> friend.  Without TalkerId (new Chinese columns) the file name is
the conversation name; two or more distinct non-self senders -> group,
otherwise friend; no usable sender information -> unknown.  These heuristics
are best-effort and announced in warnings.

Time handling: StrTime / 时间 text (YYYY-MM-DD HH:MM:SS, YYYY/MM/DD ...) is
preferred, then CreateTime / Timestamp epoch (s / ms / us).  Naive text times
use the requested analysis timezone, not the computer's local timezone.
"""
from __future__ import annotations

import codecs
import csv
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time
from itertools import chain
from pathlib import Path
from typing import Iterable, Sequence

from ..models import Dataset, Message, get_zoneinfo, normalize_message_kind, parse_date
from ._common import (
    SourceError,
    clean_text,
    coerce_int,
    kind_from_content,
    legacy_kind_for,
    make_dataset,
    parse_timestamp,
    to_bool_flag,
)

__all__ = ["load_wechatmsg_csv", "looks_like_wechatmsg_header", "read_csv_header"]

_CSV_HEADER_READ_LIMIT = 64 * 1024

# Canonical field -> header aliases (compared after _norm_header).
_ALIASES: dict[str, tuple[str, ...]] = {
    "id": ("消息id", "localid", "id", "msgid", "消息编号"),
    "type": ("类型", "type", "消息类型", "msgtype"),
    "subtype": ("subtype", "子类型"),
    "sender": ("发送人", "sender", "发送者", "发送人昵称", "发送人名称", "sendername", "from"),
    "is_sender": ("issender", "isself", "issend", "是否发送", "是否本人", "是否自己", "issent"),
    "time_text": ("时间", "strtime", "date", "datetime", "发送时间", "消息时间", "sendtime"),
    "time_epoch": ("createtime", "timestamp", "time", "epoch"),
    "content": ("内容", "strcontent", "content", "message", "msg", "消息内容", "text"),
    "remark": ("备注", "remark", "备注名"),
    "nickname": ("昵称", "nickname", "nick"),
    "more": ("更多信息", "moreinfo", "more", "extra", "附加信息"),
    "talker": ("talkerid", "strtalker", "talker", "会话id", "聊天对象", "username", "联系人id"),
    "sender_id": ("senderid", "发送人id", "fromusername"),
    "status": ("状态", "status"),
}


def _norm_header(value: object) -> str:
    text = str(value or "").replace("\ufeff", "").strip().lower()
    return re.sub(r"[\s_\-]+", "", text)


_FIELD_BY_ALIAS: dict[str, str] = {}
for _field_name, _aliases in _ALIASES.items():
    for _alias in _aliases:
        _FIELD_BY_ALIAS[_norm_header(_alias)] = _field_name

_USERNAME_RE = re.compile(r"^(?:wxid_[0-9a-zA-Z_\-]+|gh_[0-9a-zA-Z_\-]+|\d+@chatroom|[0-9a-fA-F]{32}|\d+)$")


def _build_col_map(header: Sequence[str]) -> dict[str, int]:
    col_map: dict[str, int] = {}
    for index, name in enumerate(header):
        field_name = _FIELD_BY_ALIAS.get(_norm_header(name))
        if field_name is not None and field_name not in col_map:
            col_map[field_name] = index
    return col_map


def looks_like_wechatmsg_header(header: Sequence[str]) -> bool:
    """True when a CSV header looks like a WeChatMsg / MemoTrace export."""
    fields = {_FIELD_BY_ALIAS.get(_norm_header(name)) for name in header}
    fields.discard(None)
    if "conversation_id" in fields:
        return False
    return "content" in fields and bool(fields & {"sender", "type", "time_text", "time_epoch", "talker"})


def _decode_csv_prefix(raw: bytes) -> str:
    """Decode a bounded prefix without rejecting a split trailing character."""
    for encoding in ("utf-8-sig", "gb18030"):
        decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
        try:
            return decoder.decode(raw, final=False)
        except UnicodeDecodeError:
            pass
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    return decoder.decode(raw, final=False)


def _sniff_delimiter(first_line: str) -> str:
    counts = {delimiter: first_line.count(delimiter) for delimiter in (",", "\t", ";")}
    best = max(counts, key=lambda delimiter: counts[delimiter])
    return best if counts[best] > 0 else ","


def read_csv_header(path: Path) -> list[str]:
    """Read only the header row of a CSV (used by detect_format)."""
    try:
        with Path(path).open("rb") as handle:
            raw = handle.readline(_CSV_HEADER_READ_LIMIT)
    except OSError:
        return []
    text = _decode_csv_prefix(raw)
    lines = text.splitlines()
    if not lines:
        return []
    first_line = lines[0]
    delimiter = _sniff_delimiter(first_line)
    try:
        return next(csv.reader([first_line], delimiter=delimiter))
    except (csv.Error, StopIteration):
        return []


def _resolve_csv_window(
    start: str | date | None,
    end: str | date | None,
    timezone: str,
) -> tuple[int | None, int | None]:
    """Convert inclusive local calendar dates to epoch-second bounds."""
    if start is None and end is None:
        return None, None
    tz = get_zoneinfo(timezone)
    start_day = parse_date(start) if start is not None else None
    end_day = parse_date(end) if end is not None else None
    if start_day is not None and end_day is not None and start_day > end_day:
        raise ValueError(f"开始日期 {start_day.isoformat()} 不能晚于结束日期 {end_day.isoformat()}。")
    lo = int(datetime.combine(start_day, time.min, tzinfo=tz).timestamp()) if start_day is not None else None
    hi = int(datetime.combine(end_day, time.max, tzinfo=tz).timestamp()) if end_day is not None else None
    return lo, hi


def _read_csv_table_encoded(
    path: Path,
    encoding: str,
    *,
    errors: str = "strict",
    window: tuple[int | None, int | None],
    timezone: str,
) -> tuple[list[str], list[list[str]]]:
    with path.open("r", encoding=encoding, errors=errors, newline="") as handle:
        first_line = handle.readline()
        if not first_line:
            return [], []
        delimiter = _sniff_delimiter(first_line)
        reader = csv.reader(chain((first_line,), handle), delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            return [], []

        col_map = _build_col_map(header)
        lo, hi = window
        rows: list[list[str]] = []
        for row in reader:
            if not row or not any(str(cell).strip() for cell in row):
                continue
            if lo is not None or hi is not None:
                timestamp = _row_timestamp(row, col_map, timezone)
                if timestamp is None:
                    rows.append(row)  # Let conversion count/report the bad-time row.
                    continue
                if lo is not None and timestamp < lo:
                    continue
                if hi is not None and timestamp > hi:
                    continue
            rows.append(row)
        return header, rows


def _read_csv_table(
    path: Path,
    *,
    start: str | date | None = None,
    end: str | date | None = None,
    timezone: str = "Asia/Shanghai",
) -> tuple[list[str], list[list[str]]]:
    window = _resolve_csv_window(start, end, timezone)
    try:
        return _read_csv_table_encoded(path, "utf-8-sig", window=window, timezone=timezone)
    except UnicodeDecodeError:
        try:
            return _read_csv_table_encoded(path, "gb18030", window=window, timezone=timezone)
        except UnicodeDecodeError:
            return _read_csv_table_encoded(
                path, "utf-8", errors="replace", window=window, timezone=timezone
            )


def _cell(row: Sequence[str], index: int | None) -> str:
    if index is None or index < 0 or index >= len(row):
        return ""
    value = row[index]
    return "" if value is None else str(value)


def _row_timestamp(row: Sequence[str], col_map: dict[str, int], timezone: str) -> int | None:
    timestamp = None
    time_text = _cell(row, col_map.get("time_text")).strip()
    if time_text:
        timestamp = parse_timestamp(time_text, timezone=timezone)
    if timestamp is None:
        epoch_text = _cell(row, col_map.get("time_epoch")).strip()
        if epoch_text:
            timestamp = parse_timestamp(epoch_text, timezone=timezone)
    return timestamp


@dataclass
class _CsvTable:
    path: Path
    stem: str
    header: list[str]
    col_map: dict[str, int]
    rows: list[list[str]]
    talker_id: str = ""
    has_is_sender: bool = False
    kind_hint: str = ""
    name_keys: set[str] = field(default_factory=set)
    conversation_name: str = ""
    conversation_id: str = ""
    kind: str = "unknown"

    def get(self, row: Sequence[str], field_name: str) -> str:
        return _cell(row, self.col_map.get(field_name))


def _most_common(values: Iterable[str]) -> str:
    counter = Counter(value for value in values if value)
    if not counter:
        return ""
    return counter.most_common(1)[0][0]


def _load_table(
    path: Path,
    *,
    start: str | date | None = None,
    end: str | date | None = None,
    timezone: str = "Asia/Shanghai",
) -> _CsvTable | None:
    header, rows = _read_csv_table(path, start=start, end=end, timezone=timezone)
    if not header:
        return None
    col_map = _build_col_map(header)
    if not col_map:
        return None
    return _CsvTable(path=path, stem=path.stem.strip(), header=header, col_map=col_map, rows=rows)


def _name_keys(table: _CsvTable) -> set[str]:
    keys: set[str] = set()
    if table.stem:
        keys.add(table.stem)
    for row in table.rows:
        for field_name in ("remark", "nickname"):
            value = table.get(row, field_name).strip()
            if value:
                keys.add(value)
    return keys


def _fill_talker_and_hint(table: _CsvTable) -> None:
    talkers = [table.get(row, "talker").strip() for row in table.rows]
    table.talker_id = _most_common(talkers)
    talker = table.talker_id
    if talker:
        if "@chatroom" in talker:
            table.kind_hint = "group"
        elif talker.startswith("gh_"):
            table.kind_hint = "official"
        else:
            table.kind_hint = "friend"
    elif "群" in table.stem or "@chatroom" in table.stem:
        table.kind_hint = "group"
    elif table.stem.startswith("gh_"):
        table.kind_hint = "official"
    else:
        table.kind_hint = ""


def _infer_self_name(tables: list[_CsvTable]) -> tuple[str | None, int, int]:
    """Find the most likely account-owner sender name across single-chat files.

    Returns (name, message_count, number_of_files).  Only files without an
    IsSender column and without group signals participate.
    """
    counter: Counter[str] = Counter()
    files_seen: dict[str, set[int]] = defaultdict(set)
    for index, table in enumerate(tables):
        if table.has_is_sender or not table.col_map.get("sender"):
            continue
        if table.kind_hint == "group":
            continue
        senders = [table.get(row, "sender").strip() for row in table.rows]
        distinct_other = {sender for sender in senders if sender and sender != "我"} - table.name_keys
        if len(distinct_other) > 2:
            # Looks like a multi-speaker group; its senders are not "me" evidence.
            continue
        for sender in senders:
            if not sender or sender == "我" or sender in table.name_keys:
                continue
            counter[sender] += 1
            files_seen[sender].add(index)
    candidates = [
        (count, len(files_seen[name]), name)
        for name, count in counter.items()
        if len(files_seen[name]) >= 2
    ]
    if not candidates:
        return None, 0, 0
    count, file_count, name = max(candidates, key=lambda item: (item[0], item[1], item[2]))
    return name, count, file_count


def _conversation_name_for(table: _CsvTable) -> str:
    stem = table.stem or table.talker_id or "未命名会话"
    if _USERNAME_RE.match(stem):
        # File was named by wxid: use the most common remark / nickname instead.
        names = [table.get(row, "remark").strip() for row in table.rows]
        names += [table.get(row, "nickname").strip() for row in table.rows]
        best = _most_common(names)
        if best:
            return best
    return stem


def _split_aggregate_talkers(table: _CsvTable) -> list[_CsvTable]:
    """Split one multi-conversation MemoTrace export without mixing blank IDs."""
    if "talker" not in table.col_map:
        return [table]
    grouped: dict[str, list[list[str]]] = {}
    for row in table.rows:
        talker = table.get(row, "talker").strip()
        grouped.setdefault(talker, []).append(row)
    if len(grouped) <= 1:
        return [table]
    result = []
    for talker, rows in grouped.items():
        # A real TalkerId also makes _conversation_name_for prefer this chat's
        # Remark/NickName over the generic aggregate filename (messages.csv).
        if talker:
            stem = talker
        else:
            resolved = table.path.resolve()
            identity = str(resolved)
            for parent in resolved.parents:
                if parent.name == "extracted" and parent.parent.name.startswith("weanalyse_src_"):
                    identity = resolved.relative_to(parent).as_posix()
                    break
            digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
            stem = f"{table.stem}-missing-talker-{digest}"
        result.append(_CsvTable(
            path=table.path, stem=stem, header=table.header,
            col_map=table.col_map, rows=rows,
        ))
    return result


def _csv_kind(type_raw: str, subtype_raw: str, content: str) -> str:
    """Map a WeChatMsg Type column (numeric iOS type or Chinese label) to a kind."""
    text = str(type_raw or "").strip()
    if not text:
        sniffed = kind_from_content(content)
        return sniffed or "other"
    numeric = coerce_int(text)
    if numeric is not None:
        subtype = coerce_int(subtype_raw) if str(subtype_raw or "").strip() else None
        return legacy_kind_for(numeric, content, subtype)
    # "语音通话" / "视频通话" must be a call, not voice/video (the shared alias
    # table would otherwise hit the 语音 substring first).
    if "通话" in text:
        return "call"
    mapped = normalize_message_kind(text)
    if mapped != "other":
        return mapped
    sniffed = kind_from_content(content)
    if sniffed:
        return sniffed
    # A few fuzzy Chinese labels the shared alias table may not know.
    fuzzy = (
        ("撤回", "system"), ("系统", "system"), ("引用", "quote"), ("转账", "transfer"),
        ("红包", "redpacket"), ("小程序", "applet"), ("名片", "card"), ("位置", "location"),
        ("链接", "link"), ("文件", "file"), ("通话", "call"), ("语音", "voice"),
        ("视频", "video"), ("图片", "image"), ("表情", "sticker"),
    )
    for needle, kind in fuzzy:
        if needle in text:
            return kind
    return "other"


def load_wechatmsg_csv(
    path: str | Path,
    *,
    source_path: str | None = None,
    start: str | date | None = None,
    end: str | date | None = None,
    timezone: str = "Asia/Shanghai",
) -> Dataset:
    """Load CSV exports, materialising only the inclusive local-day window."""
    root = Path(path)
    if root.is_dir():
        files = sorted(
            [item for item in root.rglob("*.csv") if item.is_file() and "__MACOSX" not in item.parts],
            key=lambda item: str(item).lower(),
        )
        if not files:
            files = sorted(
                [item for item in root.rglob("*.CSV") if item.is_file() and "__MACOSX" not in item.parts],
                key=lambda item: str(item).lower(),
            )
    elif root.is_file():
        files = [root]
    else:
        raise SourceError(
            f"找不到 WeChatMsg CSV 数据源：{path}。",
            "下一步：请检查路径是否存在，并指向单个 .csv 文件或其所在目录。",
        )
    if not files:
        raise SourceError(
            f"目录 {root} 中没有找到 WeChatMsg 的 CSV 文件。",
            "下一步：请选择包含 *.csv 的导出目录，或直接传入单个 CSV 文件。",
        )

    warnings: list[str] = []
    tables: list[_CsvTable] = []
    skipped_files = 0
    loaded_files = 0
    for csv_path in files:
        try:
            table = _load_table(csv_path, start=start, end=end, timezone=timezone)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            skipped_files += 1
            warnings.append(f"跳过无法读取的 CSV 文件 {csv_path.name}：{exc}。")
            continue
        if table is None or not looks_like_wechatmsg_header(table.header):
            skipped_files += 1
            warnings.append(f"跳过缺少 WeChatMsg 列（发送人 / 类型 / 时间 / 内容）的 CSV 文件：{csv_path.name}。")
            continue
        loaded_files += 1
        tables.extend(_split_aggregate_talkers(table))

    if not tables:
        detail = ("；".join(warnings[:3]) + "。") if warnings else ""
        raise SourceError(
            f"未能从 CSV 中读取到 WeChatMsg / MemoTrace 的消息。{detail}",
            "下一步：请确认 CSV 至少包含 类型、发送人、时间、内容 这些列，或用 weanalyse inspect 查看列名。",
            warnings=warnings,
        )

    for table in tables:
        _fill_talker_and_hint(table)
        table.name_keys = _name_keys(table)
        flags = [table.get(row, "is_sender").strip() for row in table.rows]
        table.has_is_sender = any(to_bool_flag(flag) is not None for flag in flags if flag)

    inferred_self_name, inferred_count, inferred_files = _infer_self_name(tables)

    inferred_kind_counts: Counter[str] = Counter()
    for table in tables:
        if not table.kind_hint:
            senders = {table.get(row, "sender").strip() for row in table.rows}
            other = {sender for sender in senders if sender and sender != "我" and sender != inferred_self_name}
            if len(other) >= 2:
                table.kind = "group"
            elif senders:
                table.kind = "friend"
            else:
                table.kind = "unknown"
            table.kind_hint = table.kind
            inferred_kind_counts[table.kind] += 1
        else:
            table.kind = table.kind_hint
        table.conversation_name = _conversation_name_for(table)
        table.conversation_id = table.talker_id or table.stem or table.conversation_name
        if not table.conversation_id:
            table.conversation_id = table.conversation_name

    messages: list[Message] = []
    skipped_bad_time = 0
    unknown_direction = 0
    bad_flag_rows = 0
    unknown_direction_files: set[str] = set()

    for table in tables:
        for row in table.rows:
            timestamp = _row_timestamp(row, table.col_map, timezone)
            if timestamp is None:
                skipped_bad_time += 1
                continue

            content = clean_text(table.get(row, "content")).strip()
            type_raw = table.get(row, "type").strip()
            subtype_raw = table.get(row, "subtype").strip()
            kind = _csv_kind(type_raw, subtype_raw, content)
            raw_sender = clean_text(table.get(row, "sender")).strip()

            is_self: bool | None = None
            if kind != "system":
                raw_flag = table.get(row, "is_sender").strip()
                flag = to_bool_flag(raw_flag) if raw_flag else None
                if flag is not None:
                    is_self = flag
                elif raw_flag:
                    bad_flag_rows += 1
                    is_self = None
                if flag is None:
                    if raw_sender == "我":
                        is_self = True
                    elif inferred_self_name and raw_sender == inferred_self_name:
                        is_self = True
                    elif raw_sender and raw_sender in table.name_keys:
                        is_self = False
                    elif table.kind == "group" and inferred_self_name:
                        is_self = False
                    elif raw_flag:
                        # Invalid flag: don't invent a direction.
                        is_self = None
                    else:
                        is_self = None
                    if is_self is None and not raw_flag:
                        unknown_direction += 1
                        unknown_direction_files.add(table.path.name)

            if kind == "system":
                sender = "系统"
                is_self = None
            elif is_self is True:
                sender = "我"
            elif raw_sender and raw_sender != "我":
                sender = raw_sender
            elif is_self is False:
                sender = table.conversation_name or "未知"
            else:
                sender = "未知"

            messages.append(
                Message(
                    timestamp=int(timestamp),
                    conversation_id=table.conversation_id,
                    conversation_name=table.conversation_name,
                    conversation_kind=table.kind,
                    is_self=is_self,
                    sender=sender or "未知",
                    kind=kind,
                    text=content,
                )
            )

    if skipped_files:
        warnings.append(f"跳过 {skipped_files} 个不可用的 CSV 文件。")
    if skipped_bad_time:
        warnings.append(f"跳过 {skipped_bad_time} 条时间无法解析的消息（时间 / CreateTime / StrTime 均无效）。")
    if bad_flag_rows:
        warnings.append(f"有 {bad_flag_rows} 条消息的 IsSender 值无法解析，已改用发送人推断。")
    if inferred_self_name:
        warnings.append(
            f"未找到 IsSender 列：根据发送人跨 {inferred_files} 个单聊文件出现 {inferred_count} 次的频次，"
            f"推断「{inferred_self_name}」为「我」（best-effort）。"
        )
    if inferred_kind_counts:
        bits = " / ".join(f"{kind} {count}" for kind, count in sorted(inferred_kind_counts.items()))
        warnings.append(
            "未找到 TalkerId：根据文件名与发送人分布推断会话类型（"
            + bits
            + "，best-effort）；如需精确分类请保留 TalkerId 列。"
        )
    if unknown_direction:
        files_text = "、".join(sorted(unknown_direction_files)[:5])
        if len(unknown_direction_files) > 5:
            files_text += " 等"
        warnings.append(
            f"无法判断收发方向：请在导出中保留 IsSender 列或使用 WDA JSON（{unknown_direction} 条消息，"
            f"涉及 {files_text}）。"
        )

    if not messages:
        detail = ("；".join(warnings[:3]) + "。") if warnings else ""
        raise SourceError(
            f"未能从 WeChatMsg CSV 中读取到任何可分析的消息。{detail}",
            "下一步：请确认 CSV 内容不为空、时间格式正确，或先运行 weanalyse inspect 查看数据提示。",
            warnings=warnings,
        )

    conversations = {message.conversation_id for message in messages}
    note = f"{loaded_files} 个 CSV 文件 · {len(conversations)} 个会话"
    return make_dataset(
        messages,
        format="wechatmsg-csv",
        path=str(source_path if source_path is not None else path),
        label="WeChatMsg / MemoTrace CSV",
        note=note,
        warnings=warnings,
    )
