"""WeAnalyse Interchange Format (WIF) — the stable, re-readable export format.

write_interchange(dataset, out_dir) writes:

* manifest.json      — format/version/exported_at/generator/count/source
* conversations.csv  — conversation_id,conversation_name,conversation_kind
* messages.csv       — timestamp,conversation_id,is_self,sender,kind,text

All CSV files are UTF-8 with BOM (utf-8-sig) and use the csv module so commas,
quotes and embedded newlines round-trip correctly.  is_self is 1 / 0 / empty.

load_interchange reads a WIF directory, a zip of it (materialised by
sources.load_dataset), a single manifest.json, or an inline single CSV that
carries conversation_name / conversation_kind columns (plus conversations.csv
if present).
"""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from .. import __version__
from ..models import (
    CONVERSATION_KINDS,
    Dataset,
    Message,
    normalize_conversation_kind,
    normalize_message_kind,
)
from ._common import SourceError, make_dataset, parse_timestamp, to_bool_flag

__all__ = [
    "write_interchange",
    "load_interchange",
    "looks_like_wif_header",
    "WIF_VERSION",
]

WIF_VERSION = 1
WIF_FORMAT = "weanalyse-interchange"

_CONVERSATION_COLUMNS = ["conversation_id", "conversation_name", "conversation_kind"]
_MESSAGE_COLUMNS = ["timestamp", "conversation_id", "is_self", "sender", "kind", "text"]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _as_bool_flag(value: bool | None) -> str:
    if value is True:
        return "1"
    if value is False:
        return "0"
    return ""


def write_interchange(dataset: Dataset, out_dir: str | Path) -> Path:
    """Write *dataset* as a WeAnalyse Interchange Format directory.

    Returns the output directory Path.  Parent directories are created.
    """
    out = Path(out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)

    # Conversation table in first-appearance order, keeping the canonical
    # fields from the Dataset contract.
    conversations: dict[str, tuple[str, str]] = {}
    for message in dataset.messages:
        if message.conversation_id not in conversations:
            conversations[message.conversation_id] = (
                message.conversation_name or message.conversation_id,
                message.conversation_kind if message.conversation_kind in CONVERSATION_KINDS else "unknown",
            )

    manifest = {
        "format": WIF_FORMAT,
        "version": WIF_VERSION,
        "exported_at": _now_iso(),
        "generator": f"weanalyse {__version__}",
        "count": len(dataset.messages),
        "conversations": len(conversations),
        "source": {
            "format": dataset.source.format,
            "path": dataset.source.path,
            "label": dataset.source.label,
            "note": dataset.source.note,
        },
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with open(out / "conversations.csv", "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(_CONVERSATION_COLUMNS)
        for conversation_id, (name, kind) in conversations.items():
            writer.writerow([conversation_id, name, kind])

    with open(out / "messages.csv", "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(_MESSAGE_COLUMNS)
        for message in dataset.messages:
            writer.writerow(
                [
                    int(message.timestamp),
                    message.conversation_id,
                    _as_bool_flag(message.is_self),
                    message.sender,
                    message.kind,
                    message.text,
                ]
            )

    return out


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _norm_header(value: object) -> str:
    return str(value or "").replace("\ufeff", "").strip().lower()


def looks_like_wif_header(header: Sequence[str]) -> bool:
    """True for messages.csv / inline WIF CSV headers."""
    names = {_norm_header(value) for value in header}
    return "timestamp" in names and "conversation_id" in names


def _read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            try:
                header = next(reader)
            except StopIteration:
                return [], []
            rows = [row for row in reader if row and any(str(cell).strip() for cell in row)]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise SourceError(
            f"无法读取 WIF CSV 文件 {path}：{exc}。",
            "下一步：请确认该文件是 UTF-8 编码的 WeAnalyse 交换格式；可重新用 weanalyse export 生成。",
        ) from exc
    return [_norm_header(cell) for cell in header], rows


def _row_dict(header: list[str], row: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for index, name in enumerate(header):
        if index < len(row) and name and name not in result:
            result[name] = row[index]
    return result


def _find_named(root: Path, name: str) -> Path | None:
    direct = root / name
    if direct.is_file():
        return direct
    candidates = [item for item in root.rglob(name) if item.is_file() and "__MACOSX" not in item.parts]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (len(item.parts), str(item).lower()))
    return candidates[0]


def _resolve_wif_input(path: Path) -> tuple[Path | None, Path | None, Path | None]:
    """Return (messages.csv path, conversations.csv path, manifest.json path)."""
    if path.is_file():
        name = path.name.lower()
        if name == "manifest.json":
            root = path.parent
        elif path.suffix.lower() == ".csv":
            return path, None, None
        elif path.suffix.lower() == ".json":
            root = path.parent
        else:
            raise SourceError(
                f"{path} 不是 WIF 的 messages.csv / manifest.json。",
                "下一步：请传入 WIF 目录、messages.csv（可带 conversation_name 列）或 manifest.json。",
            )
    else:
        root = path

    messages = _find_named(root, "messages.csv")
    conversations = _find_named(root, "conversations.csv")
    manifest = _find_named(root, "manifest.json")
    if messages is None:
        # Fall back to any single inline WIF CSV inside the directory.
        csv_files = sorted(
            [item for item in root.rglob("*.csv") if item.is_file() and "__MACOSX" not in item.parts],
            key=lambda item: str(item).lower(),
        )
        for candidate in csv_files:
            if candidate.name.lower() == "conversations.csv":
                continue
            header, _ = _read_csv(candidate)
            if looks_like_wif_header(header):
                messages = candidate
                break
    if messages is None:
        raise SourceError(
            f"WIF 目录 {root} 中缺少 messages.csv。",
            "下一步：请确认目录包含 manifest.json、conversations.csv、messages.csv（可运行 weanalyse export 重新生成）。",
        )
    return messages, conversations, manifest


def load_interchange(
    path: str | Path, *, source_path: str | None = None, timezone: str = "Asia/Shanghai"
) -> Dataset:
    """Load a WeAnalyse Interchange Format directory, CSV or manifest."""
    root = Path(path)
    if not root.exists():
        raise SourceError(
            f"找不到 WIF 数据源：{path}。",
            "下一步：请检查路径是否存在，或重新运行 weanalyse export 生成交换格式。",
        )

    messages_path, conversations_path, manifest_path = _resolve_wif_input(root)

    warnings: list[str] = []
    manifest: dict[str, Any] = {}
    if manifest_path is not None:
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                manifest = loaded
            else:
                warnings.append("manifest.json 不是对象，已忽略。")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            warnings.append(f"manifest.json 无法解析（{exc}），已忽略并继续读取 CSV。")
        if manifest and str(manifest.get("format", "")).lower() != WIF_FORMAT:
            warnings.append(f"manifest.json 的 format 不是 {WIF_FORMAT}，已按 WIF 继续读取。")

    # conversations.csv -> id -> (name, kind)
    conv_map: dict[str, tuple[str, str]] = {}
    if conversations_path is not None:
        header, rows = _read_csv(conversations_path)
        if "conversation_id" not in header:
            warnings.append("conversations.csv 缺少 conversation_id 列，已忽略该文件。")
        else:
            for row in rows:
                data = _row_dict(header, row)
                conversation_id = data.get("conversation_id", "").strip()
                if not conversation_id:
                    continue
                name = data.get("conversation_name", "").strip()
                kind = normalize_conversation_kind(data.get("conversation_kind", ""))
                conv_map[conversation_id] = (name, kind)

    header, rows = _read_csv(messages_path)
    if "timestamp" not in header or "conversation_id" not in header:
        raise SourceError(
            f"{messages_path.name} 缺少 WIF 必需的 timestamp / conversation_id 列（当前列：{', '.join(header[:12])}）。",
            "下一步：请确认这是 weanalyse export 生成的 messages.csv；单个 WeChatMsg CSV 请直接作为数据源传入。",
        )

    inline_names: dict[str, str] = {}
    inline_kinds: dict[str, str] = {}
    messages: list[Message] = []
    bad_time = 0
    bad_flag = 0
    other_kinds = 0

    for row in rows:
        data = _row_dict(header, row)
        timestamp = parse_timestamp(data.get("timestamp", ""), timezone=timezone)
        if timestamp is None:
            bad_time += 1
            continue

        conversation_id = data.get("conversation_id", "").strip()
        inline_name = data.get("conversation_name", "").strip()
        inline_kind_raw = data.get("conversation_kind", "").strip()
        if not conversation_id:
            conversation_id = inline_name or "unknown"
        if inline_name and conversation_id not in inline_names:
            inline_names[conversation_id] = inline_name
        if inline_kind_raw and conversation_id not in inline_kinds:
            inline_kinds[conversation_id] = normalize_conversation_kind(inline_kind_raw)

        is_self_raw = data.get("is_self", "").strip()
        is_self: bool | None = None
        if is_self_raw:
            is_self = to_bool_flag(is_self_raw)
            if is_self is None:
                bad_flag += 1

        kind_raw = data.get("kind", "").strip()
        kind = normalize_message_kind(kind_raw) if kind_raw else "other"
        if kind_raw and kind == "other" and kind_raw.strip().lower() != "other":
            other_kinds += 1

        sender = data.get("sender", "").strip()
        if not sender:
            if is_self is True:
                sender = "我"
            elif kind == "system":
                sender = "系统"
            else:
                sender = "未知"

        text = data.get("text", "")
        messages.append(
            Message(
                timestamp=int(timestamp),
                conversation_id=conversation_id,
                conversation_name="",  # resolved below
                conversation_kind="unknown",
                is_self=is_self,
                sender=sender,
                kind=kind,
                text=text,
            )
        )

    if not messages:
        detail = "；".join(warnings[:2]) if warnings else ""
        raise SourceError(
            f"WIF 的 messages.csv 中没有可解析的消息（{messages_path.name}）。{detail}",
            "下一步：请确认 messages.csv 的 timestamp 列是 Unix 秒，或重新用 weanalyse export 生成。",
            warnings=warnings,
        )

    # Resolve conversation name / kind, preferring conversations.csv then inline columns.
    for message in messages:
        name = ""
        kind = "unknown"
        if message.conversation_id in conv_map:
            name, kind = conv_map[message.conversation_id]
        if not name:
            name = inline_names.get(message.conversation_id, "")
        if kind == "unknown":
            kind = inline_kinds.get(message.conversation_id, "unknown")
        message.conversation_name = name or message.conversation_id or "未命名会话"
        message.conversation_kind = kind if kind in CONVERSATION_KINDS else "unknown"

    if bad_time:
        warnings.append(f"跳过 {bad_time} 条 timestamp 无法解析的消息。")
    if bad_flag:
        warnings.append(f"有 {bad_flag} 条消息的 is_self 值无法解析，已按方向未知处理。")
    if other_kinds:
        warnings.append(f"有 {other_kinds} 条消息的 kind 不在规范集合中，已归为 other。")

    expected_count = manifest.get("count")
    if isinstance(expected_count, int) and expected_count != len(messages):
        warnings.append(
            f"manifest.json 记录 count={expected_count}，但 messages.csv 实际有 {len(messages)} 条（可能被手工编辑过）。"
        )

    note_parts: list[str] = []
    if manifest_path is not None:
        note_parts.append("manifest.json")
    if messages_path.name.lower() == "messages.csv" and conv_map:
        note_parts.append("conversations.csv")
    if inline_names or inline_kinds:
        note_parts.append("内联会话列")
    note = " · ".join(note_parts) if note_parts else "inline CSV"

    return make_dataset(
        messages,
        format="weanalyse",
        path=str(source_path if source_path is not None else path),
        label="WeAnalyse 交换格式（WIF）",
        note=note,
        warnings=warnings,
    )
