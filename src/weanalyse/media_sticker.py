"""Bounded, read-only resolution of cached WeChat sticker images.

This module deliberately uses only ``get_message_row`` and ``decrypt_image``
from wechatauto.  In particular, it never invokes the upstream GUI download
helpers or their unbounded attachment-tree scans.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .media import MediaUnavailable
from .models import MediaRef

__all__ = ["resolve_sticker"]

_MIB = 1024 * 1024
_MAX_IMAGE_BYTES = 20 * _MIB
_MAX_METADATA_BYTES = 2 * _MIB
_MAX_CANDIDATES = 12
_MAX_SCAN_ENTRIES = 4096
_MAX_SCAN_DIRECTORIES = 256
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_STICKER_TYPES = {47, 11000, 73014455032, 231928244984, 30064782072, 64424520440, 68719487736}
_MD5_BYTES = re.compile(rb"[0-9a-fA-F]{32}")
_MD5_TEXT = re.compile(r"[0-9a-fA-F]{32}")
_MD5_ATTRIBUTE_NAMES = ("md5", "androidmd5", "externmd5", "s60v3md5", "s60v5md5")
_MONTH_DIRECTORY = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])\Z")
_MEDIA_DIRECTORIES = {"img": "Img", "emoji": "Emoji"}
_TIER_SUFFIXES = ("_h.dat", ".dat", "_t.dat")  # original, middle, thumbnail


@dataclass(frozen=True, slots=True)
class _Request:
    user: str
    local_id: int
    local_type: int
    shard: str
    server_id: int
    account_dir: Path
    work: Path


def _unavailable(code: str, message: str) -> MediaUnavailable:
    return MediaUnavailable(code, message)


def _is_reparse(value: os.stat_result) -> bool:
    return stat.S_ISLNK(value.st_mode) or bool(getattr(value, "st_file_attributes", 0) & _REPARSE_POINT)


def _component(value: object) -> str:
    text = str(value or "")
    if (
        not text
        or len(text) > 255
        or text in {".", ".."}
        or text != text.strip()
        or text.endswith((".", " "))
        or any(char in text for char in "/\\:")
        or any(ord(char) < 32 or ord(char) == 127 for char in text)
    ):
        raise _unavailable("invalid_ref", "表情引用包含无效的账号、会话或分片标识。")
    return text


def _integer(value: object, *, positive: bool) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _unavailable("invalid_ref", "表情引用包含无效的消息编号。")
    if value < (1 if positive else 0) or value >= 2**63:
        raise _unavailable("invalid_ref", "表情引用的消息编号超出支持范围。")
    return value


def _real_directory(path: Path, *, code: str, message: str) -> Path:
    try:
        value = os.lstat(path)
        if _is_reparse(value) or not stat.S_ISDIR(value.st_mode):
            raise _unavailable("unsafe_path", message)
        resolved = path.resolve(strict=True)
        resolved_value = os.lstat(resolved)
        if _is_reparse(resolved_value) or not stat.S_ISDIR(resolved_value.st_mode):
            raise _unavailable("unsafe_path", message)
        return resolved
    except MediaUnavailable:
        raise
    except (OSError, RuntimeError, TypeError, ValueError):
        raise _unavailable(code, message) from None


def _request(db: Any, ref: MediaRef, work: Path) -> _Request:
    if str(getattr(ref, "provider", "")) != "wechat4":
        raise _unavailable("invalid_ref", "表情引用的提供方不受支持。")
    account = _component(getattr(ref, "account", ""))
    user = _component(getattr(ref, "conversation_id", ""))
    shard = _component(getattr(ref, "shard", ""))
    local_id = _integer(getattr(ref, "local_id", None), positive=True)
    local_type = _integer(getattr(ref, "local_type", None), positive=True)
    server_id = _integer(getattr(ref, "server_id", 0), positive=False)
    if local_type not in _STICKER_TYPES:
        raise _unavailable("invalid_ref", "消息类型与表情引用不一致。")

    raw_root = getattr(ref, "source_root", "")
    raw_account_dir = getattr(db, "account_dir", "")
    if not isinstance(raw_root, (str, os.PathLike)) or not str(raw_root).strip():
        raise _unavailable("invalid_ref", "表情引用缺少有效的数据库根目录。")
    if not isinstance(raw_account_dir, (str, os.PathLike)) or not str(raw_account_dir).strip():
        raise _unavailable("invalid_ref", "媒体读取组件缺少有效的账号目录。")
    try:
        root = _real_directory(Path(raw_root).expanduser(), code="invalid_ref", message="表情数据库根目录无效。")
        expected_account = _real_directory(root / account, code="invalid_ref", message="表情账号目录无效。")
        actual_account = _real_directory(
            Path(raw_account_dir).expanduser(), code="invalid_ref", message="媒体组件的账号目录无效。",
        )
        work_root = _real_directory(Path(work).expanduser(), code="unsafe_path", message="表情工作目录无效。")
    except TypeError:
        raise _unavailable("invalid_ref", "表情引用或工作目录无效。") from None
    if actual_account != expected_account or actual_account.parent != root:
        raise _unavailable("invalid_ref", "媒体组件的数据库位置与表情引用不一致。")
    actual_account_name = getattr(db, "account", account)
    if str(actual_account_name or "") != account:
        raise _unavailable("invalid_ref", "媒体组件切换到了非声明账号，已拒绝访问。")
    return _Request(user, local_id, local_type, shard, server_id, actual_account, work_root)


def _message_row(db: Any, request: _Request) -> Mapping[str, Any]:
    row = db.get_message_row(
        request.user, request.local_id, local_type=request.local_type, shard=request.shard,
    )
    if not isinstance(row, Mapping):
        raise _unavailable("not_found", "找不到与引用完全匹配的本地表情消息。")
    try:
        matches = (
            int(row.get("local_id")) == request.local_id
            and int(row.get("local_type")) == request.local_type
            and str(row.get("shard") or "") == request.shard
            and int(row.get("server_id") or 0) == request.server_id
        )
    except (TypeError, ValueError, OverflowError):
        raise _unavailable("invalid_ref", "本地表情消息标识无效。") from None
    if not matches:
        raise _unavailable("invalid_ref", "本地表情消息与引用不一致，已拒绝访问。")
    return row


def _sticker_md5(db: Any, row: Mapping[str, Any]) -> str:
    """Match upstream ``MediaDownloader._img_md5`` ordering, plus text rows."""
    for key in ("packed_info", "content", "compress_content"):
        blob = row.get(key)
        if isinstance(blob, bytes) and len(blob) <= _MAX_METADATA_BYTES:
            match = _MD5_BYTES.search(blob)
            if match is not None:
                return match.group(0).decode("ascii").lower()
            if key in {"content", "compress_content"}:
                try:
                    blob = db._friendly_content(blob, "表情")
                except Exception:
                    blob = None
        elif isinstance(blob, str) and len(blob) <= _MAX_METADATA_BYTES:
            for name in _MD5_ATTRIBUTE_NAMES:
                match = re.search(
                    rf"(?<![A-Za-z0-9_]){name}\s*=\s*(?:\"([0-9a-fA-F]{{32}})\"|'([0-9a-fA-F]{{32}})')",
                    blob,
                    re.IGNORECASE,
                )
                if match is not None:
                    return (match.group(1) or match.group(2)).lower()
        if isinstance(blob, bytes) and len(blob) <= _MAX_METADATA_BYTES:
            match = _MD5_BYTES.search(blob)
            if match is not None:
                return match.group(0).decode("ascii").lower()
        elif isinstance(blob, str) and len(blob) <= _MAX_METADATA_BYTES:
            for name in _MD5_ATTRIBUTE_NAMES:
                match = re.search(
                    rf"(?<![A-Za-z0-9_]){name}\s*=\s*(?:\"([0-9a-fA-F]{{32}})\"|'([0-9a-fA-F]{{32}})')",
                    blob,
                    re.IGNORECASE,
                )
                if match is not None:
                    return (match.group(1) or match.group(2)).lower()
    raise _unavailable("unsupported", "表情元数据中没有可用的 32 位本地文件指纹。")


def _attachment_root(request: _Request) -> Path:
    chat_md5 = hashlib.md5(request.user.encode("utf-8")).hexdigest()
    current = request.account_dir
    for part in ("msg", "attach", chat_md5):
        current = current / part
        try:
            value = os.lstat(current)
        except FileNotFoundError:
            raise _unavailable("not_found", "本地表情尚未落地或缓存已清理。") from None
        except OSError:
            raise _unavailable("unavailable", "本地表情缓存目录不可读取。") from None
        if _is_reparse(value) or not stat.S_ISDIR(value.st_mode):
            raise _unavailable("unsafe_path", "表情缓存目录不是受控的普通目录。")
    return current


def _candidates(root: Path, md5: str) -> list[tuple[Path, os.stat_result]]:
    """Find exact tier names without enumerating large attachment directories."""
    wanted = {md5 + suffix: tier for tier, suffix in enumerate(_TIER_SUFFIXES)}
    found: list[tuple[int, Path, os.stat_result]] = []
    directories = [root]
    months = 0
    try:
        with os.scandir(root) as entries:
            for scanned_entries, entry in enumerate(entries, start=1):
                if scanned_entries > _MAX_SCAN_ENTRIES:
                    raise _unavailable("unsupported", "表情缓存目录超过安全检索上限。")
                path = Path(entry.path)
                try:
                    value = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _is_reparse(value) or not stat.S_ISDIR(value.st_mode):
                    continue
                if entry.name.casefold() in _MEDIA_DIRECTORIES:
                    directories.append(path)
                    continue
                if not _MONTH_DIRECTORY.fullmatch(entry.name):
                    continue
                months += 1
                if months > _MAX_SCAN_DIRECTORIES:
                    raise _unavailable("unsupported", "表情缓存月份目录超过安全检索上限。")
                for child in _MEDIA_DIRECTORIES.values():
                    candidate_dir = path / child
                    try:
                        child_value = os.lstat(candidate_dir)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        raise _unavailable("unavailable", "本地表情缓存目录不可读取。") from None
                    if _is_reparse(child_value) or not stat.S_ISDIR(child_value.st_mode):
                        raise _unavailable("unsafe_path", "表情缓存目录不是受控的普通目录。")
                    directories.append(candidate_dir)
    except MediaUnavailable:
        raise
    except OSError:
        raise _unavailable("unavailable", "本地表情缓存目录不可读取。") from None

    for directory in directories:
        for name, tier in wanted.items():
            path = directory / name
            try:
                value = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError:
                raise _unavailable("unavailable", "本地表情缓存文件不可读取。") from None
            if _is_reparse(value) or not stat.S_ISREG(value.st_mode):
                raise _unavailable("unsafe_path", "表情缓存路径不是受控的普通文件。")
            found.append((tier, path, value))
            if len(found) > _MAX_CANDIDATES:
                raise _unavailable("unsupported", "本地表情候选文件超过安全上限。")

    found.sort(key=lambda item: (item[0], os.path.normcase(str(item[1]))))
    return [(path, value) for _tier, path, value in found]


def _image_extension(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _decrypt(downloader: Any, candidates: list[tuple[Path, os.stat_result]]) -> tuple[bytes, str]:
    decrypt_failed = False
    unsupported = False
    oversized = False
    for path, before in candidates:
        if before.st_size <= 0:
            continue
        if before.st_size > _MAX_IMAGE_BYTES:
            oversized = True
            continue
        try:
            data = downloader.decrypt_image(str(path))
        except Exception:
            decrypt_failed = True
            continue
        try:
            after = os.lstat(path)
        except OSError:
            raise _unavailable("unsafe_path", "表情缓存文件在读取后无法复核。") from None
        if (
            _is_reparse(after)
            or not stat.S_ISREG(after.st_mode)
            or (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino)
            or after.st_size != before.st_size
            or after.st_mtime_ns != before.st_mtime_ns
        ):
            raise _unavailable("unsafe_path", "表情缓存文件在读取时发生了变化。")
        if not isinstance(data, bytes):
            unsupported = True
            continue
        if len(data) > _MAX_IMAGE_BYTES:
            oversized = True
            continue
        extension = _image_extension(data)
        if extension is None:
            # This includes wxgf/WXGF; never return the private container itself.
            unsupported = True
            continue
        return data, extension
    if unsupported:
        raise _unavailable("unsupported", "表情解密结果为 WXGF 或未知格式，已拒绝返回。")
    if oversized:
        raise _unavailable("unsupported", "表情文件超过允许的大小限制。")
    if decrypt_failed:
        raise _unavailable("unavailable", "本地表情无法解密；未返回任何原始缓存文件。")
    raise _unavailable("not_found", "本地表情尚未落地、为空或缓存已清理。")


def _write(work: Path, data: bytes, extension: str) -> Path:
    try:
        descriptor, name = tempfile.mkstemp(prefix="sticker-", suffix=extension, dir=work)
    except OSError:
        raise _unavailable("unavailable", "无法在受控工作目录写入表情。") from None
    path = Path(name)
    complete = False
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            opened = os.fstat(stream.fileno())
        after = os.lstat(path)
        if (
            not stat.S_ISREG(opened.st_mode)
            or not stat.S_ISREG(after.st_mode)
            or _is_reparse(after)
            or (after.st_dev, after.st_ino) != (opened.st_dev, opened.st_ino)
            or after.st_size != len(data)
        ):
            raise _unavailable("unsafe_path", "解密表情未能安全写入工作目录。")
        if path.parent != work or path.resolve(strict=True).parent != work:
            raise _unavailable("unsafe_path", "解密表情不在受控工作目录内。")
        complete = True
        return path
    except MediaUnavailable:
        raise
    except OSError:
        raise _unavailable("unavailable", "无法在受控工作目录写入表情。") from None
    finally:
        if not complete:
            try:
                path.unlink()
            except OSError:
                pass


def resolve_sticker(db: Any, downloader: Any, ref: MediaRef, work: Path) -> Path:
    """Return a decrypted JPEG/PNG/GIF/WebP contained in *work*.

    Only the exact message row and bounded local cache candidates are read.
    Public errors never include database values, source paths or backend text.
    """
    try:
        request = _request(db, ref, work)
        row = _message_row(db, request)
        md5 = _sticker_md5(db, row)
        root = _attachment_root(request)
        candidates = _candidates(root, md5)
        data, extension = _decrypt(downloader, candidates)
        return _write(request.work, data, extension)
    except MediaUnavailable as exc:
        raise MediaUnavailable(exc.code, exc.safe_message) from None
    except Exception:
        raise _unavailable("unavailable", "表情读取失败；未返回任何本地文件。") from None
