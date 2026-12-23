"""WeChatDataAnalysis (WDA) chat JSON export adapter.

Accepted inputs
---------------
* one messages.json-style document;
* a directory containing one or more such JSON documents (subdirectories are
  scanned; WeChatDataAnalysis zips are materialised to a temp directory by
  sources.load_dataset);
* an aggregate document shaped like {"conversations": [{...}, ...]} where each
  conversation object carries its own "messages" list, or a document with
  conversations metadata plus a top-level "messages" list carrying
  conversationUsername per message.

Shape per conversation (contract section 2.2):
  {"schemaVersion": 1,
   "conversation": {"username": "...", "displayName": "...", "isGroup": true},
   "messages": [{"createTime": ..., "createTimeText": "...", "isSent": ...,
                  "senderDisplayName": "...", "senderUsername": "...",
                  "renderType": "text", "type": ..., "content": "...",
                  "title": "...", "emojiMd5": "..."}]}

Rules
-----
* renderType is the primary kind signal (text/image/voice/video/emoji/link/
  location/card/call/file/transfer/redpacket/quote/applet/system/chatHistory).
  Missing or unknown renderType falls back to the numeric type (iOS mapping),
  content sniffing and finally a Chinese title heuristic, then "other".
* isSent drives is_self; system messages always use is_self=None and sender
  "系统"; the account owner is always "我".  Other senders: senderDisplayName →
  senderUsername → (one-to-one) conversation displayName → "未知".
* createTime (epoch seconds, milliseconds tolerated) wins over createTimeText
  (naive local time) and timestamp.  Rows without a usable timestamp are
  skipped and counted in Dataset.warnings.
* conversation kind: isGroup → group; username @chatroom → group; username
  gh_ → official; otherwise friend.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from ..models import MESSAGE_KIND_LABELS, Dataset, Message, normalize_conversation_kind, normalize_message_kind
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

__all__ = ["load_wda_json", "looks_like_wda_doc"]

# renderType values documented by WeChatDataAnalysis exports (lower-cased).
_RENDER_KIND: dict[str, str] = {
    "text": "text",
    "image": "image",
    "voice": "voice",
    "video": "video",
    "emoji": "sticker",
    "sticker": "sticker",
    "link": "link",
    "location": "location",
    "card": "card",
    "call": "call",
    "file": "file",
    "transfer": "transfer",
    "redpacket": "redpacket",
    "red_packet": "redpacket",
    "quote": "quote",
    "applet": "applet",
    "miniprogram": "applet",
    "mini_program": "applet",
    "chathistory": "other",
    "chat_history": "other",
    "system": "system",
}

_JSON_READ_ERRORS = (OSError, UnicodeDecodeError, json.JSONDecodeError)


def looks_like_wda_doc(doc: Any) -> bool:
    """Cheap structural sniff used by detect_format and the loader."""
    if isinstance(doc, dict):
        if str(doc.get("format") or "").lower() in ("weanalyse-interchange", "weanalyse"):
            return False
        if isinstance(doc.get("messages"), list):
            return True
        if isinstance(doc.get("conversations"), list):
            return True
        return False
    if isinstance(doc, list) and doc:
        first = doc[0]
        if isinstance(first, dict) and (
            "messages" in first or "renderType" in first or "isSent" in first or "createTime" in first
        ):
            return True
    return False


def _read_json(path: Path) -> Any:
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030", errors="replace")
    return json.loads(text)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return clean_text(value).strip()


def _conversation_info(meta: dict[str, Any], fallback: str, messages: list[Any]) -> dict[str, Any]:
    """Return id/name/kind/is_group for one WDA conversation block."""
    username = _as_text(meta.get("username") or meta.get("conversationUsername"))
    display = _as_text(meta.get("displayName") or meta.get("conversationName") or meta.get("name"))

    is_group_raw = meta.get("isGroup")
    if is_group_raw is None and messages and isinstance(messages[0], dict):
        is_group_raw = messages[0].get("isGroup")
    is_group_flag = to_bool_flag(is_group_raw) is True

    explicit_kind = meta.get("conversationKind") or meta.get("kind")
    explicit = normalize_conversation_kind(explicit_kind) if explicit_kind is not None else "unknown"

    if is_group_flag or "@chatroom" in username:
        kind = "group"
    elif username.startswith("gh_"):
        kind = "official"
    elif explicit != "unknown":
        kind = explicit
    else:
        # Contract default: a WDA conversation that is not a group / official
        # account is a one-to-one friend chat (even when only a displayName
        # or the file stem is available).
        kind = "friend"

    conversation_id = username or display or fallback or "unknown"
    conversation_name = display or username or fallback or "未命名会话"
    return {
        "id": conversation_id,
        "name": conversation_name,
        "kind": kind,
        "is_group": kind == "group",
    }


def _wda_kind(msg: dict[str, Any], content: str) -> str:
    """Map renderType, numeric type, content and title to a canonical kind."""
    render_type = msg.get("renderType")
    if render_type is not None:
        key = str(render_type).strip().lower()
        if key in _RENDER_KIND:
            return _RENDER_KIND[key]
        mapped = normalize_message_kind(render_type)
        if mapped != "other":
            return mapped

    type_value = msg.get("type")
    if type_value is not None:
        as_int = coerce_int(type_value)
        if as_int is not None:
            return legacy_kind_for(as_int, content)
        mapped = normalize_message_kind(type_value)
        if mapped != "other":
            return mapped

    sniffed = kind_from_content(content)
    if sniffed:
        return sniffed

    title = _as_text(msg.get("title"))
    if title:
        mapped = normalize_message_kind(title)
        if mapped != "other":
            return mapped
    return "other"


def _wda_text(msg: dict[str, Any], kind: str, content: str) -> str:
    """Pick a readable text content/summary for a WDA message."""
    text = content
    if not text:
        text = _as_text(msg.get("title"))
    if not text and kind == "voice":
        text = _as_text(msg.get("voiceTranscript"))
    if not text and kind == "link":
        text = _as_text(msg.get("url"))
    if not text and kind == "location":
        place = _as_text(msg.get("locationPoiname")) or _as_text(msg.get("locationLabel"))
        if place:
            text = f"位置：{place}"
    if not text:
        text = MESSAGE_KIND_LABELS.get(kind, "其他")
    return text


def _iter_blocks(doc: Any, stem: str) -> Iterator[tuple[dict[str, Any], list[Any], str]]:
    """Yield (conversation_meta, message_list, fallback_name) conversation blocks."""
    if isinstance(doc, dict):
        conversations = doc.get("conversations")
        if isinstance(conversations, list):
            meta_by_username: dict[str, dict[str, Any]] = {}
            yielded_any = False
            for index, item in enumerate(conversations):
                if not isinstance(item, dict):
                    continue
                messages = item.get("messages")
                if isinstance(messages, list):
                    meta = item.get("conversation") if isinstance(item.get("conversation"), dict) else item
                    yield meta, messages, f"{stem}#{index + 1}"
                    yielded_any = True
                else:
                    username = _as_text(item.get("username") or item.get("conversationUsername"))
                    if username:
                        meta_by_username[username] = item

            top_messages = doc.get("messages")
            if isinstance(top_messages, list):
                grouped: dict[str, list[Any]] = {}
                for message in top_messages:
                    if not isinstance(message, dict):
                        grouped.setdefault("", []).append(message)
                        continue
                    username = _as_text(
                        message.get("conversationUsername")
                        or message.get("conversationId")
                        or message.get("username")
                    )
                    grouped.setdefault(username, []).append(message)
                for index, (username, messages) in enumerate(grouped.items()):
                    meta = dict(meta_by_username.get(username) or {})
                    if username and not (meta.get("username") or meta.get("displayName")):
                        meta["username"] = username
                    yield meta, messages, f"{stem}#{index + 1}"
                    yielded_any = True
            if not yielded_any and isinstance(conversations, list) and not isinstance(top_messages, list):
                # Metadata-only aggregate without messages: let the caller warn.
                return
            return

        if isinstance(doc.get("messages"), list):
            meta = doc.get("conversation") if isinstance(doc.get("conversation"), dict) else doc
            yield meta, doc["messages"], stem
            return

    if isinstance(doc, list) and doc:
        if all(isinstance(item, dict) and isinstance(item.get("messages"), list) for item in doc):
            for index, item in enumerate(doc):
                meta = item.get("conversation") if isinstance(item.get("conversation"), dict) else item
                yield meta, item["messages"], f"{stem}#{index + 1}"
            return
        if all(isinstance(item, dict) for item in doc):
            yield {"displayName": stem}, doc, stem
            return

    raise ValueError("JSON 结构不是 WeChatDataAnalysis 的聊天导出")


def _parse_document(
    doc: Any, stem: str, *, timezone: str = "Asia/Shanghai"
) -> tuple[list[Message], dict[str, int]]:
    """Convert one parsed JSON document into messages plus skip counters."""
    counters = {"invalid_rows": 0, "bad_time": 0, "missing_is_sent": 0, "unnamed_blocks": 0}
    messages: list[Message] = []

    for meta, raw_messages, fallback in _iter_blocks(doc, stem):
        if not isinstance(meta, dict):
            meta = {}
        conv = _conversation_info(meta, fallback, raw_messages)
        for raw in raw_messages:
            if not isinstance(raw, dict):
                counters["invalid_rows"] += 1
                continue

            timestamp = parse_timestamp(raw.get("createTime"), timezone=timezone)
            if timestamp is None:
                timestamp = parse_timestamp(raw.get("createTimeText"), timezone=timezone)
            if timestamp is None:
                timestamp = parse_timestamp(raw.get("timestamp"), timezone=timezone)
            if timestamp is None:
                counters["bad_time"] += 1
                continue

            content = _as_text(raw.get("content") or raw.get("text"))
            kind = _wda_kind(raw, content)
            text = _wda_text(raw, kind, content)

            is_sent_raw = raw.get("isSent")
            if is_sent_raw is None:
                is_sent_raw = raw.get("is_sent")
            is_self = to_bool_flag(is_sent_raw) if is_sent_raw is not None else None

            sender_display = _as_text(raw.get("senderDisplayName"))
            sender_username = _as_text(raw.get("senderUsername"))

            if kind == "system":
                is_self = None
                sender = "系统"
            elif is_self is True:
                sender = "我"
            elif sender_display:
                sender = sender_display
            elif sender_username:
                sender = sender_username
            elif not conv["is_group"]:
                sender = conv["name"] or "未知"
            else:
                sender = "未知"

            if is_self is None and kind != "system":
                counters["missing_is_sent"] += 1

            messages.append(
                Message(
                    timestamp=int(timestamp),
                    conversation_id=conv["id"],
                    conversation_name=conv["name"],
                    conversation_kind=conv["kind"],
                    is_self=is_self,
                    sender=sender or "未知",
                    kind=kind,
                    text=text,
                )
            )
    return messages, counters


def load_wda_json(
    path: str | Path, *, source_path: str | None = None, timezone: str = "Asia/Shanghai"
) -> Dataset:
    """Load one or more WeChatDataAnalysis JSON documents into a Dataset."""
    root = Path(path)
    if root.is_dir():
        files = [item for item in root.rglob("*.json") if item.is_file() and "__MACOSX" not in item.parts]
        files = sorted(files, key=lambda item: str(item).lower())
    elif root.is_file():
        files = [root]
    else:
        raise SourceError(
            f"找不到 WeChatDataAnalysis JSON 数据源：{path}。",
            "下一步：请检查路径是否存在，或把单文件 / 目录 / zip 的正确路径传进来。",
        )
    if not files:
        raise SourceError(
            f"目录 {root} 中没有找到 WeChatDataAnalysis 的 JSON 文件。",
            "下一步：请选择包含 messages.json 的目录，或直接传入 messages.json 文件。",
        )

    warnings: list[str] = []
    all_messages: list[Message] = []
    totals: dict[str, int] = {"invalid_rows": 0, "bad_time": 0, "missing_is_sent": 0, "unnamed_blocks": 0}
    parsed_files = 0
    skipped_files = 0

    for json_path in files:
        try:
            doc = _read_json(json_path)
        except _JSON_READ_ERRORS as exc:
            skipped_files += 1
            warnings.append(f"跳过无法解析的 JSON 文件 {json_path.name}：{exc}。")
            continue
        if not looks_like_wda_doc(doc):
            skipped_files += 1
            warnings.append(f"跳过不含有 messages/conversations 的 JSON 文件：{json_path.name}。")
            continue
        try:
            messages, counters = _parse_document(doc, json_path.stem, timezone=timezone)
        except ValueError as exc:
            skipped_files += 1
            warnings.append(f"跳过结构无法识别的 JSON 文件 {json_path.name}：{exc}。")
            continue
        parsed_files += 1
        all_messages.extend(messages)
        for key, value in counters.items():
            totals[key] += value

    if not all_messages:
        detail = ("；".join(warnings[:3]) + "。") if warnings else ""
        raise SourceError(
            f"未能从 WeChatDataAnalysis JSON 中读取到任何消息。{detail}",
            "下一步：请确认 JSON 来自 WeChatDataAnalysis 聊天导出（含 conversation 与 messages 字段），或改用其他导出格式。",
            warnings=warnings,
        )

    if totals["invalid_rows"]:
        warnings.append(f"跳过 {totals['invalid_rows']} 条不是对象的消息记录。")
    if totals["bad_time"]:
        warnings.append(f"跳过 {totals['bad_time']} 条时间无法解析的消息（createTime / createTimeText 均无效）。")
    if totals["missing_is_sent"]:
        warnings.append(f"有 {totals['missing_is_sent']} 条消息缺少 isSent，无法判断收发方向。")

    conversations = {message.conversation_id for message in all_messages}
    note = f"{parsed_files} 个 JSON 文件 · {len(conversations)} 个会话"
    if skipped_files:
        note += f" · 跳过 {skipped_files} 个文件"
    return make_dataset(
        all_messages,
        format="wda-json",
        path=str(source_path if source_path is not None else path),
        label="WeChatDataAnalysis JSON",
        note=note,
        warnings=warnings,
    )
