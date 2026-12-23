"""Conversation inventory, marketing hints and dataset selection helpers.

The marketing classifier is deliberately conservative and advisory: it never
removes messages.  All public results are JSON-serialisable and selection
always returns a new :class:`~weanalyse.models.Dataset`.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime

from .models import (
    CONVERSATION_KINDS,
    MESSAGE_KIND_LABELS,
    MESSAGE_KINDS,
    Dataset,
    Message,
    get_zoneinfo,
)

__all__ = [
    "SelectionConfig",
    "apply_selection",
    "list_conversations",
    "selection_summary",
    "validate_selection",
]

_DIRECTIONS = ("sent", "received", "unknown")
_CONFIG_FIELDS = (
    "include_conversation_ids",
    "exclude_conversation_ids",
    "conversation_kinds",
    "message_kinds",
    "directions",
)

# Explicitly commercial names are strong signals on their own.  Generic words
# such as "福利" only contribute a small score and need corroborating evidence.
_STRONG_NAME_RE = re.compile(
    r"广告|营销|微商|代购|优惠券|秒杀|团购|拼团|捡漏|薅羊毛|内购|返利|返现|清仓|促销|特卖|电商"
    r"|\b(?:ads?|marketing|coupons?|promo|discount)\b",
    re.IGNORECASE,
)
_SOFT_NAME_RE = re.compile(r"福利|好物|折扣|购物|优惠|推广|赚钱|兼职|创业|招商|代理")
_MARKETING_TEXT_RE = re.compile(
    r"优惠券|限时(?:优惠|折扣|特价)|立即(?:抢购|购买|下单)|点击(?:购买|下单)|购买链接|下单链接"
    r"|低价(?:出售|秒杀)|全网最低价|特价|秒杀|拼团|团购|促销|清仓|返现|返利|免费领"
    r"|[0零]元购|内部价|代购|微商|刷单|兼职日结|扫码(?:下单|购买|领取)|客服微信"
    r"|招商加盟|代理加盟|爆款|抢购|到手价|满减|折扣价|折上折|分享赚|邀请返利|推广赚"
    r"|\b(?:buy now|limited offer|coupon|promo code|discount)\b",
    re.IGNORECASE,
)


def _string_list(value: object, field_name: str) -> list[str]:
    """Validate a JSON-style string list and return a normalised copy."""
    if not isinstance(value, list):
        raise ValueError(f"筛选配置字段 {field_name} 必须是列表。")
    result = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"筛选配置字段 {field_name} 的每一项都必须是非空字符串。")
        result.append(item.strip())
    return result


def _validate_choices(values: list[str], allowed: tuple[str, ...], field_name: str) -> None:
    unknown = sorted(set(values) - set(allowed))
    if unknown:
        raise ValueError(
            f"筛选配置字段 {field_name} 包含未知值：{', '.join(unknown)}。"
            f"可选值：{', '.join(allowed)}。"
        )


@dataclass(slots=True)
class SelectionConfig:
    """JSON-friendly selection settings; empty include lists mean no restriction.

    ``exclude_conversation_ids`` always wins when an ID occurs in both lists.
    Use :meth:`from_dict` for untrusted JSON objects and :meth:`to_dict` before
    serialisation.  Construction and application both validate all fields.
    """

    include_conversation_ids: list[str] = field(default_factory=list)
    exclude_conversation_ids: list[str] = field(default_factory=list)
    conversation_kinds: list[str] = field(default_factory=list)
    message_kinds: list[str] = field(default_factory=list)
    directions: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.include_conversation_ids = _string_list(self.include_conversation_ids, "include_conversation_ids")
        self.exclude_conversation_ids = _string_list(self.exclude_conversation_ids, "exclude_conversation_ids")
        self.conversation_kinds = _string_list(self.conversation_kinds, "conversation_kinds")
        self.message_kinds = _string_list(self.message_kinds, "message_kinds")
        self.directions = _string_list(self.directions, "directions")
        _validate_choices(self.conversation_kinds, CONVERSATION_KINDS, "conversation_kinds")
        _validate_choices(self.message_kinds, MESSAGE_KINDS, "message_kinds")
        _validate_choices(self.directions, _DIRECTIONS, "directions")

    @classmethod
    def from_dict(cls, value: Mapping[str, object] | None = None) -> "SelectionConfig":
        """Build a validated config from a mapping, rejecting unknown keys."""
        if value is None:
            return cls()
        if not isinstance(value, Mapping):
            raise ValueError("筛选配置必须是对象，不能是列表、字符串或其他值。")
        unknown = sorted(str(key) for key in value if key not in _CONFIG_FIELDS)
        if unknown:
            raise ValueError(f"筛选配置包含未知字段：{', '.join(unknown)}。")
        return cls(**{key: value[key] for key in _CONFIG_FIELDS if key in value})

    def to_dict(self) -> dict[str, list[str]]:
        """Return independent lists suitable for ``json.dumps``."""
        return {key: list(getattr(self, key)) for key in _CONFIG_FIELDS}


def validate_selection(value: SelectionConfig | Mapping[str, object] | None = None) -> SelectionConfig:
    """Validate a mapping or config and return an independent config object."""
    if value is None:
        return SelectionConfig()
    if isinstance(value, SelectionConfig):
        # Revalidate in case a caller mutated a public list after construction.
        return SelectionConfig.from_dict(value.to_dict())
    return SelectionConfig.from_dict(value)


def _message_kind(message: Message) -> str:
    raw = message.kind.strip().lower() if isinstance(message.kind, str) else message.kind
    return raw if raw in MESSAGE_KINDS else "other"


def _conversation_kind(message: Message) -> str:
    raw = message.conversation_kind.strip().lower() if isinstance(message.conversation_kind, str) else message.conversation_kind
    return raw if raw in CONVERSATION_KINDS else "unknown"


def _direction(message: Message) -> str:
    if message.is_self is True:
        return "sent"
    if message.is_self is False:
        return "received"
    return "unknown"


def apply_selection(
    dataset: Dataset,
    config: SelectionConfig | Mapping[str, object] | None = None,
) -> Dataset:
    """Return a new dataset matching *config*, without mutating the input.

    Exclusions are applied before inclusions.  Message order and message objects
    are preserved; the containing list and warnings list are independent copies.
    """
    selected = validate_selection(config)
    included = set(selected.include_conversation_ids)
    excluded = set(selected.exclude_conversation_ids)
    conversation_kinds = set(selected.conversation_kinds)
    message_kinds = set(selected.message_kinds)
    directions = set(selected.directions)

    kept = []
    for message in dataset.messages:
        conversation_id = message.conversation_id
        if conversation_id in excluded:
            continue
        if included and conversation_id not in included:
            continue
        if conversation_kinds and _conversation_kind(message) not in conversation_kinds:
            continue
        if message_kinds and _message_kind(message) not in message_kinds:
            continue
        if directions and _direction(message) not in directions:
            continue
        kept.append(message)
    return Dataset(kept, dataset.source, list(dataset.warnings))


def selection_summary(
    dataset: Dataset,
    config: SelectionConfig | Mapping[str, object] | None = None,
) -> dict[str, int]:
    """Return original/retained message and conversation counts for a preview."""
    kept = apply_selection(dataset, config)
    original_conversations = {message.conversation_id for message in dataset.messages}
    kept_conversations = {message.conversation_id for message in kept.messages}
    return {
        "original_messages": len(dataset.messages),
        "kept_messages": len(kept.messages),
        "original_conversations": len(original_conversations),
        "kept_conversations": len(kept_conversations),
        "removed_messages": len(dataset.messages) - len(kept.messages),
        "removed_conversations": len(original_conversations) - len(kept_conversations),
    }


@dataclass
class _ConversationStats:
    conversation_id: str
    name: str
    kind: str
    messages: int = 0
    sent: int = 0
    received: int = 0
    system_messages: int = 0
    marketing_messages: int = 0
    link_messages: int = 0
    dates: set[date] = field(default_factory=set)
    speakers: set[str] = field(default_factory=set)
    kinds: Counter[str] = field(default_factory=Counter)


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def _marketing_assessment(stats: _ConversationStats) -> tuple[bool, int, list[str]]:
    """Score independent marketing signals; four points means "suspected".

    A strong name is sufficient.  Otherwise at least two signals are normally
    needed: link volume or silence alone can never cross the threshold.
    """
    score = 0
    reasons = []
    strong_name = _STRONG_NAME_RE.search(stats.name)
    soft_name = _SOFT_NAME_RE.search(stats.name)
    if strong_name:
        score += 6
        reasons.append(f"会话名称含明确广告/营销关键词“{strong_name.group(0)}”。")
    elif soft_name:
        score += 1
        reasons.append(f"会话名称含购物或推广相关词语“{soft_name.group(0)}”，需结合其他信号判断。")

    marketing_ratio = stats.marketing_messages / stats.messages if stats.messages else 0.0
    if stats.marketing_messages >= 2 and marketing_ratio >= 0.2:
        score += 2
        reasons.append(
            f"有 {stats.marketing_messages} 条消息含明确营销用语，占非系统消息的 {marketing_ratio:.0%}。"
        )
    if stats.marketing_messages >= 3 and marketing_ratio >= 0.4:
        score += 1
    if stats.marketing_messages >= 5 and marketing_ratio >= 0.7:
        score += 1

    link_ratio = stats.link_messages / stats.messages if stats.messages else 0.0
    if stats.link_messages >= 3 and link_ratio >= 0.5:
        score += 1
        reasons.append(f"链接/小程序消息占比较高（{link_ratio:.0%}）。")
    if stats.link_messages >= 5 and link_ratio >= 0.75:
        score += 1

    sent_ratio = stats.sent / stats.messages if stats.messages else 0.0
    if stats.messages >= 8 and sent_ratio <= 0.05:
        score += 1
        reasons.append(f"自己发言占比很低（{sent_ratio:.0%}），仅作为辅助信号。")

    return score >= 4, score, reasons


def list_conversations(dataset: Dataset, *, timezone: str = "Asia/Shanghai") -> list[dict]:
    """Summarise every conversation, including conversations with only system messages.

    ``messages`` and activity fields exclude system messages.  ``message_types``
    contains ``kind``/``label``/``count``/``share`` dictionaries.  Marketing
    fields are advisory and have no effect on :func:`apply_selection`.
    """
    tz = get_zoneinfo(timezone)
    conversations: dict[str, _ConversationStats] = {}
    for message in dataset.messages:
        conversation_id = message.conversation_id
        stats = conversations.get(conversation_id)
        if stats is None:
            raw_name = message.conversation_name
            name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else "未命名会话"
            stats = _ConversationStats(conversation_id, name, _conversation_kind(message))
            conversations[conversation_id] = stats

        kind = _message_kind(message)
        if kind == "system":
            stats.system_messages += 1
            continue

        stats.messages += 1
        direction = _direction(message)
        if direction == "sent":
            stats.sent += 1
        elif direction == "received":
            stats.received += 1
        stats.kinds[kind] += 1
        sender = message.sender.strip() if isinstance(message.sender, str) and message.sender.strip() else "未知"
        stats.speakers.add(sender)
        if kind in {"link", "applet"}:
            stats.link_messages += 1
        if isinstance(message.text, str) and _MARKETING_TEXT_RE.search(message.text):
            stats.marketing_messages += 1
        try:
            stats.dates.add(datetime.fromtimestamp(message.timestamp, tz).date())
        except (OverflowError, OSError, TypeError, ValueError):
            # Invalid timestamps do not erase otherwise useful inventory counts.
            pass

    kind_rank = {kind: index for index, kind in enumerate(MESSAGE_KINDS)}
    result = []
    ordered = sorted(conversations.values(), key=lambda item: (-item.messages, item.name, item.conversation_id))
    for stats in ordered:
        suspected, score, reasons = _marketing_assessment(stats)
        message_types = [
            {
                "kind": kind,
                "label": MESSAGE_KIND_LABELS[kind],
                "count": count,
                "share": _ratio(count, stats.messages),
            }
            for kind, count in sorted(
                stats.kinds.items(),
                key=lambda item: (-item[1], kind_rank.get(item[0], len(kind_rank))),
            )
        ]
        result.append({
            "id": stats.conversation_id,
            "name": stats.name,
            "kind": stats.kind,
            "messages": stats.messages,
            "sent": stats.sent,
            "received": stats.received,
            "system_messages": stats.system_messages,
            "first_active": min(stats.dates).isoformat() if stats.dates else None,
            "last_active": max(stats.dates).isoformat() if stats.dates else None,
            "active_days": len(stats.dates),
            "participants": len(stats.speakers),
            "message_types": message_types,
            "suspected_marketing": suspected,
            "marketing_score": score,
            "marketing_reasons": reasons,
        })
    return result
