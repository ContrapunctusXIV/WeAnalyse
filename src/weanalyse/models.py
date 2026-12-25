"""Core data model shared by sources, analytics and the report renderer.

A *Dataset* is a flat, normalized list of messages.  Source adapters are the only
place that knows about WeChat-specific schemas; analytics and the report only see
this model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__all__ = [
    "MediaRef",
    "Message",
    "SourceInfo",
    "Dataset",
    "MESSAGE_KINDS",
    "MESSAGE_KIND_LABELS",
    "CONVERSATION_KINDS",
    "CONVERSATION_KIND_LABELS",
    "HIGHLIGHT_TONES",
    "normalize_message_kind",
    "normalize_conversation_kind",
    "parse_date",
    "get_zoneinfo",
    "filter_dataset",
    "dataset_date_range",
]

MESSAGE_KIND_LABELS: dict[str, str] = {
    "text": "文字",
    "image": "图片",
    "voice": "语音",
    "video": "视频",
    "sticker": "表情",
    "link": "链接",
    "location": "位置",
    "card": "名片",
    "call": "通话",
    "file": "文件",
    "transfer": "转账",
    "redpacket": "红包",
    "quote": "引用",
    "applet": "小程序",
    "system": "系统",
    "other": "其他",
}
MESSAGE_KINDS: tuple[str, ...] = tuple(MESSAGE_KIND_LABELS)

CONVERSATION_KIND_LABELS: dict[str, str] = {
    "friend": "好友",
    "group": "群聊",
    "official": "公众号",
    "unknown": "未知",
}
CONVERSATION_KINDS: tuple[str, ...] = tuple(CONVERSATION_KIND_LABELS)

# Tones accepted by the report template for highlight cards.
HIGHLIGHT_TONES: tuple[str, ...] = ("coral", "jade", "gold", "ink", "sky")

_MESSAGE_KIND_ALIASES: dict[str, str] = {
    "text": "text", "txt": "text", "文字": "text", "文本": "text", "文本消息": "text",
    "image": "image", "img": "image", "picture": "image", "photo": "image", "图片": "image", "图片消息": "image",
    "voice": "voice", "audio": "voice", "语音": "voice", "语音消息": "voice",
    "video": "video", "视频": "video", "视频消息": "video",
    "sticker": "sticker", "emoji": "sticker", "emoticon": "sticker", "表情": "sticker", "表情包": "sticker",
    "link": "link", "share": "link", "链接": "link", "分享链接": "link", "链接消息": "link",
    "location": "location", "position": "location", "位置": "location", "位置分享": "location",
    "card": "card", "business_card": "card", "名片": "card", "个人/公众号名片": "card",
    "call": "call", "voip": "call", "通话": "call", "音视频通话": "call",
    "file": "file", "文件": "file", "文件消息": "file",
    "transfer": "transfer", "转账": "transfer",
    "redpacket": "redpacket", "red_packet": "redpacket", "红包": "redpacket",
    "quote": "quote", "quote_message": "quote", "引用": "quote", "引用消息": "quote",
    "applet": "applet", "mini_program": "applet", "miniprogram": "applet", "小程序": "applet",
    "system": "system", "sys": "system", "系统": "system", "系统消息": "system",
    "other": "other", "unknown": "other", "未知": "other", "未知类型": "other",
}

_CONVERSATION_KIND_ALIASES: dict[str, str] = {
    "friend": "friend", "single": "friend", "private": "friend", "dm": "friend", "好友": "friend", "私聊": "friend",
    "group": "group", "chatroom": "group", "群聊": "group", "群": "group",
    "official": "official", "official_account": "official", "gh": "official", "公众号": "official",
    "unknown": "unknown", "未知": "unknown",
}


def normalize_message_kind(value: object) -> str:
    """Map a source-specific message kind/label to a canonical message kind."""
    key = str(value or "").strip().lower()
    if not key:
        return "other"
    if key in MESSAGE_KINDS:
        return key
    if key in _MESSAGE_KIND_ALIASES:
        return _MESSAGE_KIND_ALIASES[key]
    for alias, canonical in _MESSAGE_KIND_ALIASES.items():
        if alias and alias in key:
            return canonical
    return "other"


def normalize_conversation_kind(value: object) -> str:
    """Map a source-specific conversation kind/label to a canonical kind."""
    key = str(value or "").strip().lower()
    if not key:
        return "unknown"
    if key in CONVERSATION_KINDS:
        return key
    if key in _CONVERSATION_KIND_ALIASES:
        return _CONVERSATION_KIND_ALIASES[key]
    for alias, canonical in _CONVERSATION_KIND_ALIASES.items():
        if alias and alias in key:
            return canonical
    return "unknown"


@dataclass(frozen=True, slots=True)
class MediaRef:
    """Opaque source-specific locator for one private media object."""

    provider: str
    source_root: str
    account: str
    conversation_id: str
    local_id: int
    local_type: int
    shard: str
    server_id: int = 0


@dataclass(slots=True)
class Message:
    """One normalized message row.

    Attributes:
        timestamp: Unix epoch seconds (an absolute instant; bucket by timezone for display).
        conversation_id: Stable within one source; never shown to end users.
        conversation_name: Display name (contact remark, group name, official account name).
        conversation_kind: One of CONVERSATION_KINDS.
        is_self: True if sent by the account owner, False if received, None if unknown
            (system messages always use None).
        sender: Display name; "我" for the account owner and "系统" for system messages.
        kind: One of MESSAGE_KINDS.
        text: Plain text content for text messages; a short summary/raw payload otherwise.
        media: Optional private media locator; never required to read the message body.
    """

    timestamp: int
    conversation_id: str
    conversation_name: str
    conversation_kind: str
    is_self: bool | None
    sender: str
    kind: str
    text: str
    media: MediaRef | None = None


@dataclass(slots=True)
class SourceInfo:
    """Where a dataset came from (shown in the report and by weanalyse inspect)."""

    format: str
    path: str
    label: str
    note: str = ""


@dataclass
class Dataset:
    """A normalized, chronologically sorted collection of messages."""

    messages: list[Message]
    source: SourceInfo
    warnings: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.messages)

    def __bool__(self) -> bool:
        return bool(self.messages)

    def sort(self) -> "Dataset":
        """Sort messages in place by timestamp and return self (for chaining)."""
        self.messages.sort(key=lambda m: (m.timestamp, m.conversation_id))
        return self

    def copy(self) -> "Dataset":
        return Dataset(list(self.messages), self.source, list(self.warnings))


def get_zoneinfo(timezone: str) -> ZoneInfo:
    """Return a ZoneInfo, raising a helpful ValueError for unknown names."""
    try:
        return ZoneInfo(str(timezone))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"未知时区 {timezone!r}。请使用 IANA 时区名，例如 Asia/Shanghai。"
        ) from exc


def parse_date(value: str | date | datetime) -> date:
    """Parse a YYYY-MM-DD (or YYYY/MM/DD) date; raise ValueError otherwise."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"无法解析日期 {value!r}，请使用 YYYY-MM-DD 格式（例如 2025-01-01）。")


def filter_dataset(
    dataset: Dataset,
    *,
    start: str | date | datetime | None = None,
    end: str | date | datetime | None = None,
    timezone: str = "Asia/Shanghai",
) -> Dataset:
    """Return a new Dataset restricted to the inclusive local-date range.

    start / end may be strings in YYYY-MM-DD form or date objects.
    The comparison is done against local calendar days in timezone.
    """
    if start is None and end is None:
        return dataset.copy()
    tz = get_zoneinfo(timezone)
    start_d = parse_date(start) if start is not None else None
    end_d = parse_date(end) if end is not None else None
    if start_d is not None and end_d is not None and start_d > end_d:
        raise ValueError(f"开始日期 {start_d.isoformat()} 不能晚于结束日期 {end_d.isoformat()}。")

    lo = int(datetime.combine(start_d, time.min, tzinfo=tz).timestamp()) if start_d is not None else None
    hi = int(datetime.combine(end_d, time.max, tzinfo=tz).timestamp()) if end_d is not None else None

    kept = [
        m for m in dataset.messages
        if (lo is None or m.timestamp >= lo) and (hi is None or m.timestamp <= hi)
    ]
    return Dataset(kept, dataset.source, list(dataset.warnings))


def dataset_date_range(dataset: Dataset, timezone: str = "Asia/Shanghai") -> tuple[date, date] | None:
    """Return the (first, last) local calendar dates present in the dataset."""
    if not dataset.messages:
        return None
    tz = get_zoneinfo(timezone)
    lo = min(m.timestamp for m in dataset.messages)
    hi = max(m.timestamp for m in dataset.messages)
    return (
        datetime.fromtimestamp(lo, tz).date(),
        datetime.fromtimestamp(hi, tz).date(),
    )
