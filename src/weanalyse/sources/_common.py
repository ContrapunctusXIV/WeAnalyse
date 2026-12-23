"""Shared helpers for the WeAnalyse source adapters.

The module centralises the security- and timezone-sensitive pieces shared by
all four adapters: user-facing SourceError, read-only SQLite URI helpers,
zip safety checks, tolerant timestamp parsing and the legacy numeric message
type mapping.  It does not know about any concrete export layout.
"""
from __future__ import annotations

import html
import re
import shutil
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence
from urllib.parse import quote

from ..models import Dataset, Message, SourceInfo, get_zoneinfo

__all__ = [
    "SourceError",
    "connect_readonly_sqlite",
    "coerce_epoch",
    "coerce_int",
    "clean_text",
    "decode_text",
    "extract_zip",
    "is_sqlite_file",
    "iter_files",
    "legacy_kind_for",
    "appmsg_subtype",
    "kind_from_content",
    "parse_time_text",
    "parse_timestamp",
    "summarize_non_text",
    "to_bool_flag",
    "xml_attr",
    "xml_first_text",
]

# Epoch sanity window: 1970-01-01 .. 2100-01-01 UTC.  Anything outside is
# treated as an unparseable timestamp rather than silently exploding a date.
MAX_EPOCH = 4102444800

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class SourceError(Exception):
    """A user-facing data-source error: Chinese reason plus actionable next step.

    The CLI prints str(exc) verbatim, so the message contains both the cause and
    a 下一步 suggestion.  Adapters may attach aggregated parsing warnings via the
    optional warnings attribute (useful when the whole source turns out empty).
    """

    def __init__(self, message: str, hint: str = "", *, warnings: Sequence[str] | None = None) -> None:
        self.message = str(message).strip()
        self.hint = str(hint).strip()
        self.warnings: list[str] = list(warnings or [])
        text = self.message if not self.hint else f"{self.message} {self.hint}"
        super().__init__(text)


# ---------------------------------------------------------------------------
# Small value coercion helpers
# ---------------------------------------------------------------------------


def decode_text(value: object) -> str:
    """Decode a SQLite/CSV value that may be str, bytes, None or a number."""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")
    return str(value)


def clean_text(value: object) -> str:
    """Return a text value with NULs removed and newlines normalised."""
    text = decode_text(value).replace("\x00", "")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def coerce_int(value: object) -> int | None:
    """Best-effort integer coercion; returns None for empty / non-numeric input."""
    if value is None or isinstance(value, bool):
        return int(value) if isinstance(value, bool) else None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return int(value) if value.is_integer() else None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        try:
            number = float(text)
        except ValueError:
            return None
        if number != number or number in (float("inf"), float("-inf")):
            return None
        return int(number) if number.is_integer() else None


def coerce_epoch(value: object) -> int | None:
    """Coerce an epoch value expressed in seconds, milliseconds or microseconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    magnitude = abs(number)
    if magnitude > 1e17:       # nanoseconds
        number /= 1e9
    elif magnitude > 1e14:     # microseconds
        number /= 1e6
    elif magnitude > 1e11:     # milliseconds
        number /= 1e3
    seconds = int(number)
    if seconds < 0 or seconds > MAX_EPOCH:
        return None
    return seconds


_DATETIME_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
)


def parse_time_text(value: object, *, timezone: str = "Asia/Shanghai") -> int | None:
    """Parse a human timestamp to epoch seconds.

    Naive datetimes use the explicit analysis timezone instead of the computer's
    local timezone.  ISO strings carrying an offset keep that offset.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    tz = get_zoneinfo(timezone)
    for fmt in _DATETIME_FORMATS:
        try:
            return int(datetime.strptime(text, fmt).replace(tzinfo=tz).timestamp())
        except (ValueError, OverflowError, OSError):
            continue
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    try:
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return int(parsed.timestamp())
    except (OverflowError, OSError, ValueError):
        return None


def parse_timestamp(value: object, *, timezone: str = "Asia/Shanghai") -> int | None:
    """Parse an epoch (s/ms/us) or a date-time string into epoch seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return coerce_epoch(value)
    text = str(value).strip()
    if not text:
        return None
    epoch = coerce_epoch(text)
    if epoch is not None:
        return epoch
    return parse_time_text(text, timezone=timezone)


_TRUE_FLAGS = frozenset({"1", "true", "t", "yes", "y", "是", "我", "自己", "self", "sent", "send"})
_FALSE_FLAGS = frozenset({"0", "false", "f", "no", "n", "否", "对方", "received", "receive"})


def to_bool_flag(value: object) -> bool | None:
    """Interpret 1/0, true/false, 是/否 style flags; None when unclear."""
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    text = str(value).strip().lower()
    if text in _TRUE_FLAGS:
        return True
    if text in _FALSE_FLAGS:
        return False
    return None


# ---------------------------------------------------------------------------
# Legacy numeric message types (iOS / WeChatMsg CSV / WDA numeric type)
# ---------------------------------------------------------------------------

LEGACY_SYSTEM_TYPES = frozenset({10000, 10002, 1000})

LEGACY_TYPE_KINDS: dict[int, str] = {
    1: "text",
    3: "image",
    34: "voice",
    42: "card",
    43: "video",
    62: "video",
    47: "sticker",
    48: "location",
    49: "link",
    50: "call",
}

# <appmsg><type> is a subtype carried inside local type 49.  2000=转账,
# 2001=红包, 57=引用, 6=文件, 33/36=小程序.  Everything else stays a link.
APPMSG_SUBTYPE_KINDS: dict[int, str] = {
    2000: "transfer",
    2001: "redpacket",
    57: "quote",
    6: "file",
    33: "applet",
    36: "applet",
    19: "other",   # 合并转发的聊天记录 — 不在归一化类型里，归 other
    51: "other",   # 视频号等
}

_APPMSG_TYPE_RE = re.compile(r"<type>\s*(\d+)\s*</type>", re.IGNORECASE)


def appmsg_subtype(content: object) -> int | None:
    """Return the numeric <appmsg><type> subtype when content is appmsg XML."""
    text = decode_text(content)
    if "<appmsg" not in text.lower():
        return None
    match = _APPMSG_TYPE_RE.search(text)
    if match is None:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def kind_from_content(content: object) -> str | None:
    """Heuristic message kind for unknown numeric types (None when no match)."""
    text = decode_text(content) if not isinstance(content, str) else content
    lower = text.lower()
    if not lower.strip():
        return None
    if "<appmsg" in lower:
        subtype = appmsg_subtype(text)
        if subtype is not None and subtype in APPMSG_SUBTYPE_KINDS:
            return APPMSG_SUBTYPE_KINDS[subtype]
        return "link"
    if "<img" in lower:
        return "image"
    if "md5=" in lower or "<emoji" in lower or "<emoticon" in lower:
        return "sticker"
    if "<voip" in lower:
        return "call"
    if "<location" in lower:
        return "location"
    if "<videomsg" in lower or "<video" in lower:
        return "video"
    if "<voicemsg" in lower or "<voice" in lower:
        return "voice"
    if "<sysmsg" in lower:
        return "system"
    if "<card" in lower:
        return "card"
    if "<transfer" in lower:
        return "transfer"
    if "<redpacket" in lower or "<hongbao" in lower:
        return "redpacket"
    if "<quote" in lower:
        return "quote"
    if "<file" in lower:
        return "file"
    if "<miniprogram" in lower or "<applet" in lower:
        return "applet"
    return None


def legacy_kind_for(type_value: object, content: object = "", subtype: object = None) -> str:
    """Map a legacy numeric message type to a canonical kind.

    Known numbers follow the contract (1->text ... 49->link ...).  For type 49
    the <appmsg><type> subtype refines link into transfer/redpacket/quote/file/
    applet; anything unknown or unparseable falls back to link.  Unknown numbers
    use content features and finally other.
    """
    number = coerce_int(type_value)
    if number is not None and number in LEGACY_SYSTEM_TYPES:
        return "system"
    if number == 49:
        sub = coerce_int(subtype)
        if sub is None:
            sub = appmsg_subtype(content)
        return APPMSG_SUBTYPE_KINDS.get(sub, "link") if sub is not None else "link"
    if number in LEGACY_TYPE_KINDS:
        return LEGACY_TYPE_KINDS[number]
    guessed = kind_from_content(content)
    if guessed is not None:
        return guessed
    return "other"


# ---------------------------------------------------------------------------
# Tiny safe XML helpers (regex only — never evaluate untrusted XML)
# ---------------------------------------------------------------------------


def xml_first_text(content: str, tag: str) -> str:
    """Return the text of the first <tag>...</tag> in an XML-ish payload."""
    if not content:
        return ""
    pattern = rf"<{re.escape(tag)}(?:\s[^>]*)?>(.*?)</{re.escape(tag)}>"
    match = re.search(pattern, content, re.IGNORECASE | re.DOTALL)
    if match is None:
        return ""
    value = match.group(1).strip()
    if value.startswith("<![CDATA[") and value.endswith("]]>"):
        value = value[len("<![CDATA["):-len("]]>")]
    return html.unescape(value).strip()


def xml_attr(content: str, name: str) -> str:
    """Return a quoted XML attribute value (single or double quotes)."""
    if not content:
        return ""
    pattern = rf"""{re.escape(name)}\s*=\s*(?:"([^"]*)"|'([^']*)')"""
    match = re.search(pattern, content, re.IGNORECASE)
    if match is None:
        return ""
    return html.unescape(match.group(1) if match.group(1) is not None else match.group(2)).strip()


def shorten(text: str, limit: int = 120) -> str:
    """Collapse whitespace and clip a display string to limit characters."""
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


def summarize_non_text(kind: str, content: str) -> str:
    """Build a short, readable text summary for a non-text legacy message."""
    raw = clean_text(content).strip()
    if kind == "image":
        return "图片"
    if kind == "voice":
        length = xml_attr(raw, "voicelength") or xml_attr(raw, "length")
        return f"语音 {length} 秒" if length else "语音"
    if kind == "video":
        return "视频"
    if kind == "sticker":
        desc = xml_attr(raw, "desc") or xml_attr(raw, "summary") or xml_first_text(raw, "desc")
        if desc:
            return shorten(desc, 40)
        return "表情"
    if kind == "location":
        place = xml_attr(raw, "poiname") or xml_attr(raw, "label") or xml_first_text(raw, "poiname")
        return f"位置：{shorten(place, 40)}" if place else "位置"
    if kind == "call":
        return "通话"
    if kind == "card":
        name = xml_attr(raw, "nickname") or xml_first_text(raw, "nickname")
        return f"名片：{shorten(name, 40)}" if name else "名片"
    if kind == "link":
        title = xml_first_text(raw, "title")
        return shorten(title, 80) if title else "链接"
    if kind == "transfer":
        title = xml_first_text(raw, "title") or xml_attr(raw, "feedesc")
        return f"转账 {shorten(title, 40)}".strip() if title else "转账"
    if kind == "redpacket":
        title = xml_first_text(raw, "title") or xml_attr(raw, "sendertitle")
        return f"红包：{shorten(title, 40)}" if title else "红包"
    if kind == "quote":
        title = xml_first_text(raw, "title")
        if title:
            return f"引用：{shorten(title, 60)}"
        ref = xml_first_text(raw, "refermsg")
        return f"引用：{shorten(ref, 60)}" if ref else "引用消息"
    if kind == "file":
        title = xml_first_text(raw, "title")
        return f"文件：{shorten(title, 60)}" if title else "文件"
    if kind == "applet":
        title = xml_first_text(raw, "title")
        return f"小程序：{shorten(title, 60)}" if title else "小程序"
    if kind == "system":
        return raw
    if kind == "text":
        return raw
    return shorten(raw, 200) if raw else "其他消息"


# ---------------------------------------------------------------------------
# Zip / filesystem helpers
# ---------------------------------------------------------------------------

ZIP_ALLOWED_SUFFIXES = frozenset({".sqlite", ".sqlite3", ".db", ".json", ".csv", ".txt"})
_ZIP_MAX_MEMBER_BYTES = 512 * 1024 * 1024
_ZIP_MAX_TOTAL_BYTES = 1024 * 1024 * 1024


def is_sqlite_file(path: Path) -> bool:
    """True when *path* starts with the SQLite file header."""
    try:
        with open(path, "rb") as handle:
            return handle.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def extract_zip(zip_path: Path, dest: Path) -> int:
    """Safely extract only data files from a zip archive into *dest*.

    Media files inside WeChatDataAnalysis exports are skipped on purpose so a
    large export never has to be copied just to read messages.json.  Path
    traversal entries and __MACOSX junk are ignored.
    """
    zip_path = Path(zip_path)
    dest = Path(dest)
    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise SourceError(
            f"无法打开 zip 压缩包：{zip_path}（{exc}）。",
            "下一步：请确认文件是完整的 .zip（可尝试重新下载或重新导出）。",
        ) from exc

    extracted = 0
    total_size = 0
    try:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            parts = [part for part in name.split("/") if part not in ("", ".")]
            if not parts:
                continue
            if any(part == "__MACOSX" or part.startswith("._") for part in parts):
                continue
            if Path(parts[-1]).suffix.lower() not in ZIP_ALLOWED_SUFFIXES:
                continue
            if info.file_size > _ZIP_MAX_MEMBER_BYTES:
                raise SourceError(
                    f"zip 内的文件过大（{name}，{info.file_size / 1024 / 1024:.0f} MB）。",
                    "下一步：请解压后只把消息数据文件 / 目录传给 WeAnalyse。",
                )
            total_size += info.file_size
            if total_size > _ZIP_MAX_TOTAL_BYTES:
                raise SourceError(
                    "zip 内的数据文件总大小超过 1 GB，无法安全读取。",
                    "下一步：请解压后只选择消息数据文件（.json / .csv / .sqlite）再试。",
                )
            target = (dest / Path(*parts)).resolve()
            try:
                target.relative_to(dest.resolve())
            except ValueError:
                continue  # path traversal attempt -> silently skip
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(info) as source, open(target, "wb") as sink:
                    shutil.copyfileobj(source, sink)
            except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
                raise SourceError(
                    f"解压 zip 时读取 {name} 失败：{exc}。",
                    "下一步：请确认压缩包未加密、未损坏，或解压后用目录方式重试。",
                ) from exc
            extracted += 1
    finally:
        archive.close()

    if extracted == 0:
        raise SourceError(
            "zip 压缩包中没有可识别的数据文件（.sqlite / .json / .csv）。",
            "下一步：请确认 zip 内是聊天导出（例如 WeChatDataAnalysis 的 messages.json 或 WeChatMsg 的 CSV）。",
        )
    return extracted


def iter_files(root: Path, suffixes: Iterable[str]) -> list[Path]:
    """Return matching files below *root*, deterministically sorted.

    Hidden directories and macOS metadata (__MACOSX) are skipped.
    """
    root = Path(root)
    wanted = {suffix.lower() for suffix in suffixes}
    found: list[Path] = []
    try:
        for candidate in root.rglob("*"):
            if not candidate.is_file():
                continue
            if candidate.suffix.lower() not in wanted:
                continue
            try:
                relative_parts = candidate.relative_to(root).parts
            except ValueError:
                relative_parts = candidate.parts
            if any(part == "__MACOSX" or part.startswith(".") for part in relative_parts):
                continue
            found.append(candidate)
    except OSError:
        pass
    return sorted(found, key=lambda item: str(item).lower())


# ---------------------------------------------------------------------------
# Read-only SQLite helper
# ---------------------------------------------------------------------------


def connect_readonly_sqlite(path: Path) -> sqlite3.Connection:
    """Open *path* via a file:...?mode=ro URI so the database is never modified."""
    resolved = Path(path).resolve()
    uri = "file:" + quote(resolved.as_posix(), safe="/:") + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise SourceError(
            f"无法以只读方式打开 SQLite 数据库：{path}（{exc}）。",
            "下一步：请确认文件没有被其他程序占用、路径存在且是有效的 SQLite 文件。",
        ) from exc
    try:
        connection.execute("PRAGMA query_only = ON")
    except sqlite3.Error:
        pass
    return connection


def quote_identifier(name: str) -> str:
    """Quote a SQLite identifier after our caller has whitelisted it."""
    return '"' + str(name).replace('"', '""') + '"'


def make_dataset(
    messages: list[Message],
    *,
    format: str,
    path: str,
    label: str,
    note: str = "",
    warnings: Sequence[str] | None = None,
) -> Dataset:
    """Sort messages chronologically and attach source metadata."""
    # Stable sort on timestamp only: rows with the same second keep source order,
    # which also makes WIF write -> load round-trips order-preserving.
    messages.sort(key=lambda message: message.timestamp)
    source = SourceInfo(format=format, path=str(path), label=label, note=note)
    return Dataset(messages=messages, source=source, warnings=list(warnings or []))
