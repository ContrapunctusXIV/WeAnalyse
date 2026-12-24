"""WeAnalyse 2.0 data-source adapters.

Public API (docs/CONTRACT.md section 2):

    SourceError, SUPPORTED_FORMATS, FORMAT_LABELS,
    detect_format(path), load_dataset(path, format="auto"),
    write_interchange(dataset, out_dir)

Four adapters live beside this module:

* legacy-ios      — old iOS MM.sqlite + WCDB_Contact.sqlite backups
* wda-json        — WeChatDataAnalysis chat JSON export (file / directory / zip)
* wechatmsg-csv   — WeChatMsg / MemoTrace CSV export (old & new column sets)
* weanalyse       — WeAnalyse Interchange Format (WIF), directory / CSV / zip

load_dataset accepts a file, a directory or a .zip archive.  Zip archives are
unpacked into a temporary directory (only data files are copied; media is
skipped) and the appropriate adapter is then run on the extracted tree.
Every adapter returns messages sorted by timestamp; empty or unreadable inputs
raise SourceError with a Chinese reason and a concrete next step.
"""
from __future__ import annotations

import csv
import json
import sqlite3
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import quote

from ..models import Dataset
from . import interchange, legacy_ios, wda_json, wechat4, wechatmsg_csv
from ._common import SourceError, extract_zip, is_sqlite_file
from .interchange import write_interchange

__all__ = [
    "SourceError",
    "SUPPORTED_FORMATS",
    "FORMAT_LABELS",
    "detect_format",
    "load_dataset",
    "write_interchange",
]

SUPPORTED_FORMATS: tuple[str, ...] = ("legacy-ios", "wda-json", "wechatmsg-csv", "weanalyse", "wechat4")

FORMAT_LABELS: dict[str, str] = {
    "legacy-ios": "iOS 旧版备份 · MM.sqlite",
    "wda-json": "WeChatDataAnalysis · JSON",
    "wechatmsg-csv": "WeChatMsg / MemoTrace · CSV",
    "weanalyse": "WeAnalyse 交换格式 · WIF",
    "wechat4": wechat4.WECHAT4_LABEL,
}


# ---------------------------------------------------------------------------
# Format detection
# ---------------------------------------------------------------------------


def _header_from_bytes(data: bytes) -> list[str]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030", errors="replace")
    lines = text.splitlines()
    if not lines:
        return []
    first = lines[0]
    delimiter = max((",", "\t", ";"), key=first.count)
    try:
        return next(csv.reader([first], delimiter=delimiter))
    except (csv.Error, StopIteration):
        return [part.strip() for part in first.split(",")]


def _json_doc(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _detect_json(path: Path) -> str:
    doc = _json_doc(path)
    if isinstance(doc, dict) and "weanalyse" in str(doc.get("format", "")).lower():
        return "weanalyse"
    if doc is not None and wda_json.looks_like_wda_doc(doc):
        return "wda-json"
    return "unknown"


def _detect_csv(path: Path) -> str:
    header = wechatmsg_csv.read_csv_header(path)
    if not header:
        return "unknown"
    if interchange.looks_like_wif_header(header):
        return "weanalyse"
    if wechatmsg_csv.looks_like_wechatmsg_header(header):
        return "wechatmsg-csv"
    return "unknown"


def _detect_sqlite(path: Path) -> str:
    if not is_sqlite_file(path):
        return "unknown"
    try:
        uri = "file:" + quote(path.resolve().as_posix(), safe="/:") + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return "unknown"
    try:
        names = [str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    except sqlite3.Error:
        return "unknown"
    finally:
        conn.close()
    if any(name.startswith("Chat_") or name.lower() == "friend" for name in names):
        return "legacy-ios"
    return "unknown"


def _detect_dir(root: Path) -> str:
    # WeChat 4.x local db directories: check first without walking the whole
    # (potentially huge) xwechat_files tree.
    try:
        if wechat4.looks_like_wechat4_path(root):
            return "wechat4"
    except Exception:  # noqa: BLE001 - detection must never raise
        pass

    all_files = [item for item in root.rglob("*") if item.is_file() and "__MACOSX" not in item.parts]
    basenames = {item.name.lower() for item in all_files}

    for manifest in [item for item in all_files if item.name.lower() == "manifest.json"]:
        doc = _json_doc(manifest)
        if isinstance(doc, dict) and "weanalyse" in str(doc.get("format", "")).lower():
            return "weanalyse"
    if "messages.csv" in basenames and "conversations.csv" in basenames:
        return "weanalyse"
    if "mm.sqlite" in basenames:
        return "legacy-ios"

    sqlite_files = [item for item in all_files if item.suffix.lower() in (".sqlite", ".sqlite3", ".db")]
    for item in sqlite_files[:5]:
        if _detect_sqlite(item) == "legacy-ios":
            return "legacy-ios"

    json_files = sorted(
        [item for item in all_files if item.suffix.lower() == ".json"], key=lambda item: str(item).lower()
    )
    for item in json_files[:20]:
        kind = _detect_json(item)
        if kind != "unknown":
            return kind

    csv_files = sorted(
        [item for item in all_files if item.suffix.lower() in (".csv", ".tsv")], key=lambda item: str(item).lower()
    )
    for item in csv_files[:20]:
        kind = _detect_csv(item)
        if kind != "unknown":
            return kind
    return "unknown"


def _detect_zip(path: Path) -> str:
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return "unknown"
    try:
        names = [name.replace("\\", "/") for name in archive.namelist() if not name.endswith("/")]
        basenames = {name.rsplit("/", 1)[-1].lower() for name in names}

        if "manifest.json" in basenames:
            for name in names:
                if name.rsplit("/", 1)[-1].lower() != "manifest.json":
                    continue
                try:
                    doc = json.loads(archive.read(name).decode("utf-8-sig"))
                except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(doc, dict) and "weanalyse" in str(doc.get("format", "")).lower():
                    return "weanalyse"
        if "messages.csv" in basenames and "conversations.csv" in basenames:
            return "weanalyse"
        if "mm.sqlite" in basenames:
            return "legacy-ios"
        if any(basename.endswith((".sqlite", ".sqlite3", ".db")) for basename in basenames):
            return "legacy-ios"

        for name in names:
            if not name.lower().endswith(".json"):
                continue
            try:
                doc = json.loads(archive.read(name).decode("utf-8-sig"))
            except (KeyError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
                continue
            if isinstance(doc, dict) and "weanalyse" in str(doc.get("format", "")).lower():
                return "weanalyse"
            if wda_json.looks_like_wda_doc(doc):
                return "wda-json"

        for name in names:
            if not name.lower().endswith((".csv", ".tsv")):
                continue
            try:
                with archive.open(name) as handle:
                    header = _header_from_bytes(handle.read(65536))
            except (KeyError, OSError, zipfile.BadZipFile, RuntimeError):
                continue
            if interchange.looks_like_wif_header(header):
                return "weanalyse"
            if wechatmsg_csv.looks_like_wechatmsg_header(header):
                return "wechatmsg-csv"
        return "unknown"
    finally:
        archive.close()


def _detect_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".zip" or zipfile.is_zipfile(path):
        return _detect_zip(path)
    if suffix in (".sqlite", ".sqlite3", ".db") or is_sqlite_file(path):
        return _detect_sqlite(path)
    if suffix == ".json":
        return _detect_json(path)
    if suffix in (".csv", ".tsv"):
        return _detect_csv(path)
    return "unknown"


def detect_format(path: str | Path) -> str:
    """Best-effort detection of a WeAnalyse source format.

    Returns one of SUPPORTED_FORMATS or "unknown".  Never raises for a missing
    path (returns "unknown"); load_dataset turns unknown into a helpful error.
    """
    try:
        candidate = Path(path).expanduser()
        if not candidate.exists():
            return "unknown"
        if candidate.is_dir():
            return _detect_dir(candidate)
        if candidate.is_file():
            return _detect_file(candidate)
    except (OSError, ValueError, TypeError):
        return "unknown"
    return "unknown"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _dispatch(
    fmt: str,
    local_path: Path,
    source_path: str,
    timezone: str,
    *,
    start: str | date | None = None,
    end: str | date | None = None,
) -> Dataset:
    if fmt == "legacy-ios":
        return legacy_ios.load_legacy_ios(local_path, source_path=source_path, timezone=timezone)
    if fmt == "wda-json":
        return wda_json.load_wda_json(local_path, source_path=source_path, timezone=timezone)
    if fmt == "wechatmsg-csv":
        return wechatmsg_csv.load_wechatmsg_csv(
            local_path, source_path=source_path, start=start, end=end, timezone=timezone
        )
    if fmt == "weanalyse":
        return interchange.load_interchange(local_path, source_path=source_path, timezone=timezone)
    raise SourceError(
        f"不支持的数据源格式：{fmt!r}。",
        f"下一步：format 可选 auto / {' / '.join(SUPPORTED_FORMATS)}。",
    )


def load_dataset(
    path: str | Path,
    *,
    format: str = "auto",
    start: str | date | None = None,
    end: str | date | None = None,
    timezone: str = "Asia/Shanghai",
) -> Dataset:
    """Load any supported WeChat export into a normalized Dataset.

    start / end are inclusive local calendar dates (YYYY-MM-DD) in timezone.
    The wechat4 adapter pushes the filter into SQL, and wechatmsg-csv applies it
    while streaming rows so large exports only materialise the requested window.
    Other adapters ignore start / end at read time; callers still apply
    models.filter_dataset afterwards.  All adapters use timezone for naive text
    timestamps.

    Raises SourceError (never a bare sqlite3 / KeyError / JSONDecodeError) with
    a Chinese reason and a next-step hint for missing files, unsupported
    formats, corrupt archives and empty data.
    """
    raw_path = str(path)
    candidate = Path(path).expanduser()
    try:
        exists = candidate.exists()
    except OSError:
        exists = False
    if not exists:
        raise SourceError(
            f"找不到数据源：{raw_path}。",
            "下一步：请检查路径拼写与位置（Windows 路径含空格时请加引号），或先运行 weanalyse inspect 查看。",
        )

    requested = "auto" if format is None else str(format).strip().lower()
    if requested in ("", "auto"):
        fmt = detect_format(candidate)
        if fmt == "unknown":
            raise SourceError(
                f"无法自动识别数据源格式：{raw_path}。",
                "下一步：支持 legacy iOS（MM.sqlite / 目录）、WeChatDataAnalysis JSON、WeChatMsg CSV、"
                "WeAnalyse 交换格式（WIF）、本机微信 4.x 数据库目录（wechat4）与含它们的 .zip；"
                "也可用 --format 显式指定格式。",
            )
    elif requested in SUPPORTED_FORMATS:
        fmt = requested
    else:
        raise SourceError(
            f"不支持的数据源格式：{format!r}。",
            f"下一步：format 可选 auto / {' / '.join(SUPPORTED_FORMATS)}。",
        )

    if candidate.is_file() and candidate.suffix.lower() == ".zip" and not zipfile.is_zipfile(candidate):
        raise SourceError(
            f"zip 压缩包无法读取：{raw_path}（可能已损坏或不是 zip）。",
            "下一步：请重新下载 / 重新导出压缩包，或解压后把目录传给 WeAnalyse。",
        )

    try:
        if fmt == "wechat4":
            # SQL-layer date window: the wechat4 adapter only reads rows whose
            # create_time falls inside the requested local-day range.
            dataset = wechat4.load_wechat4(
                candidate, start=start, end=end, timezone=timezone, source_path=raw_path
            )
        elif candidate.is_file() and zipfile.is_zipfile(candidate):
            with tempfile.TemporaryDirectory(prefix="weanalyse_src_") as tmp:
                extracted = Path(tmp) / "extracted"
                extracted.mkdir()
                extract_zip(candidate, extracted)
                dataset = _dispatch(fmt, extracted, raw_path, timezone, start=start, end=end)
        else:
            dataset = _dispatch(fmt, candidate, raw_path, timezone, start=start, end=end)
    except SourceError:
        raise
    except sqlite3.Error as exc:
        raise SourceError(
            f"读取 SQLite 数据源失败：{exc}。",
            "下一步：请确认数据库文件未损坏、未被其他程序占用，并先用 weanalyse inspect 查看数据提示。",
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SourceError(
            f"数据源文件无法解码（{type(exc).__name__}: {exc}）。",
            "下一步：请确认文件是 UTF-8 的完整导出；损坏的文件请重新导出。",
        ) from exc
    except Exception as exc:  # noqa: BLE001 - adapter boundary: never leak a bare stack trace
        raise SourceError(
            f"读取数据源时出错（{type(exc).__name__}: {exc}）。",
            "下一步：请确认数据源是受支持的导出格式；可运行 weanalyse inspect 查看，或加 --debug 查看调用栈。",
        ) from exc

    if not dataset.messages:
        raise SourceError(
            f"数据源中没有可分析的消息：{raw_path}。",
            "下一步：请确认导出文件不为空，或换用另一个导出格式（WeChatDataAnalysis JSON / WeChatMsg CSV / WIF）。",
        )

    dataset.messages.sort(key=lambda message: message.timestamp)
    dataset.source.path = raw_path
    dataset.source.format = fmt
    return dataset
