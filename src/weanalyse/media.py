"""Safe, lazy access to private WeChat media for the local reader.

The resolver is synchronous by design: the reader calls it through
``asyncio.to_thread``.  Downloaded bytes are never returned directly from a
WeChat directory; they are inspected in a per-reference cache namespace.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:
    from .models import MediaRef

__all__ = ["MediaResource", "MediaUnavailable", "MediaResolver"]

_MIB = 1024 * 1024
_KIND_LIMITS = {"image": 20 * _MIB, "sticker": 20 * _MIB, "voice": 50 * _MIB, "video": 256 * _MIB}
_KIND_TYPES = {
    "image": {3},
    "voice": {34},
    "video": {43},
    "sticker": {47, 11000, 73014455032, 231928244984, 30064782072, 64424520440, 68719487736},
}
_IMAGE_MIMES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
_PROBE_TIMEOUT_SECONDS = 15.0
_TRANSCODE_TIMEOUT_SECONDS = 120.0
_IMAGE_KEY_SCAN_TIMEOUT_SECONDS = 20.0
_PROCESS_OUTPUT_LIMIT = 1024 * 1024
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


@dataclass(frozen=True, slots=True)
class MediaResource:
    path: Path
    mime: str
    size: int


class MediaUnavailable(ValueError):
    """A media failure whose public text contains no source identifiers."""

    def __init__(self, code: str, safe_message: str) -> None:
        self.code = str(code)
        self.safe_message = str(safe_message)
        super().__init__(self.safe_message)


@dataclass(frozen=True, slots=True)
class _Reference:
    source_root: Path
    account: str
    conversation_id: str
    local_id: int
    local_type: int
    shard: str
    server_id: int
    kind: str
    provider: str = "wechat4"


@dataclass(slots=True)
class _Client:
    db: Any
    downloader: Any
    root: Path
    account: str
    lock: threading.Lock = field(default_factory=threading.Lock)


def _unavailable(code: str, message: str) -> MediaUnavailable:
    return MediaUnavailable(code, message)


def _is_reparse(value: os.stat_result) -> bool:
    return stat.S_ISLNK(value.st_mode) or bool(getattr(value, "st_file_attributes", 0) & _REPARSE_POINT)


def _directory(path: Path, *, code: str = "unsafe_path") -> None:
    try:
        value = os.lstat(path)
    except OSError as exc:
        raise _unavailable(code, "媒体目录不存在或不可读取。") from exc
    if _is_reparse(value) or not stat.S_ISDIR(value.st_mode):
        raise _unavailable(code, "媒体目录不是受控的普通目录。")


def _safe_component(value: object) -> str:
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
        raise _unavailable("invalid_ref", "媒体引用包含无效的账号、会话或分片标识。")
    return text


def _integer(value: object, *, positive: bool) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _unavailable("invalid_ref", "媒体引用包含无效的消息编号。")
    if value < (1 if positive else 0) or value >= 2**63:
        raise _unavailable("invalid_ref", "媒体引用的消息编号超出支持范围。")
    return value


def _validate_reference(ref: MediaRef, kind: str) -> _Reference:
    if not isinstance(kind, str) or kind not in _KIND_TYPES:
        raise _unavailable("unsupported", "不支持读取该类型的媒体。")
    if str(getattr(ref, "provider", "")) != "wechat4":
        raise _unavailable("invalid_ref", "媒体引用的提供方不受支持。")

    account = _safe_component(getattr(ref, "account", ""))
    user = _safe_component(getattr(ref, "conversation_id", ""))
    shard = _safe_component(getattr(ref, "shard", ""))
    local_id = _integer(getattr(ref, "local_id", None), positive=True)
    local_type = _integer(getattr(ref, "local_type", None), positive=True)
    server_id = _integer(getattr(ref, "server_id", 0), positive=False)
    if local_type not in _KIND_TYPES[kind]:
        raise _unavailable("invalid_ref", "媒体类型与消息引用不一致。")

    raw_root = getattr(ref, "source_root", "")
    if not isinstance(raw_root, (str, os.PathLike)) or not str(raw_root).strip():
        raise _unavailable("invalid_ref", "媒体引用缺少有效的数据库根目录。")
    try:
        source = Path(raw_root).expanduser()
        _directory(source, code="invalid_ref")
        root = source.resolve(strict=True)
        _directory(root, code="invalid_ref")
        account_dir = root / account
        _directory(account_dir, code="invalid_ref")
        resolved_account = account_dir.resolve(strict=True)
        if resolved_account.parent != root:
            raise _unavailable("invalid_ref", "媒体账号目录不在声明的数据库根目录内。")
    except MediaUnavailable:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise _unavailable("invalid_ref", "媒体数据库根目录无效或不可读取。") from exc

    return _Reference(root, account, user, local_id, local_type, shard, server_id, kind)


def _sniff(header: bytes) -> str | None:
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(header) >= 12 and header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "image/webp"
    if len(header) >= 12 and header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "audio/wav"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return "video/mp4"
    return None


def _expected_mime(kind: str, mime: str) -> bool:
    return (
        kind in {"image", "sticker"} and mime in _IMAGE_MIMES
        or kind == "voice" and mime == "audio/wav"
        or kind == "video" and mime == "video/mp4"
    )


def _relative_to(path: Path, root: Path) -> Path:
    try:
        return path.relative_to(root)
    except ValueError as exc:
        raise _unavailable("unsafe_path", "媒体文件不在受控缓存目录内。") from exc


def _inspect_file(path: Path, root: Path, kind: str) -> MediaResource:
    """Validate path components, regular-file identity, size and magic bytes."""
    if not path.is_absolute():
        raise _unavailable("unsafe_path", "媒体组件返回了不安全的相对路径。")
    _directory(root)
    relative = _relative_to(path, root)
    current = root
    try:
        for part in relative.parts[:-1]:
            current = current / part
            _directory(current)
        value = os.lstat(path)
    except MediaUnavailable:
        raise
    except OSError as exc:
        raise _unavailable("not_found", "媒体文件不存在或不可读取。") from exc
    if _is_reparse(value) or not stat.S_ISREG(value.st_mode):
        raise _unavailable("unsafe_path", "媒体文件不是受控的普通文件。")
    try:
        resolved = path.resolve(strict=True)
        _relative_to(resolved, root)
    except (OSError, RuntimeError) as exc:
        raise _unavailable("unsafe_path", "媒体文件路径无法安全解析。") from exc

    limit = _KIND_LIMITS[kind]
    if value.st_size <= 0:
        raise _unavailable("not_found", "本地媒体文件为空。")
    if value.st_size > limit:
        raise _unavailable("unsupported", "媒体文件超过允许的大小限制。")
    try:
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (value.st_dev, value.st_ino):
                raise _unavailable("unsafe_path", "媒体文件在读取时发生了路径替换。")
            header = stream.read(32)
        after = os.lstat(path)
    except MediaUnavailable:
        raise
    except OSError as exc:
        raise _unavailable("not_found", "媒体文件不存在或不可读取。") from exc
    if (
        _is_reparse(after)
        or (after.st_dev, after.st_ino) != (value.st_dev, value.st_ino)
        or after.st_size != value.st_size
        or after.st_mtime_ns != value.st_mtime_ns
    ):
        raise _unavailable("unsafe_path", "媒体文件在读取时发生了变化。")

    mime = _sniff(header)
    if mime is None or not _expected_mime(kind, mime):
        if kind == "voice":
            raise _unavailable("unsupported", "语音未能安全解码为 WAV，已拒绝返回原始音频。")
        raise _unavailable("unsupported", "媒体格式不受支持，已拒绝返回。")
    return MediaResource(path=path, mime=mime, size=value.st_size)


def _load_backend() -> tuple[Any, Any]:
    try:
        module = importlib.import_module("wechatauto")
        return module.WeChatDB, module.MediaDownloader
    except (ImportError, AttributeError) as exc:
        raise _unavailable("unavailable", "本机微信媒体读取组件不可用。") from exc


def _run_process(arguments: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise _unavailable("timeout", "媒体验证或解码超时，请稍后重试。") from exc
    except OSError as exc:
        raise _unavailable("unavailable", "本机媒体验证或解码工具无法启动。") from exc


def _ffprobe() -> str:
    return shutil.which("ffprobe") or ""


def _ffmpeg() -> str:
    """Find FFmpeg on PATH, then in the optional imageio-ffmpeg distribution."""
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        module = importlib.import_module("imageio_ffmpeg")
        executable = os.fspath(module.get_ffmpeg_exe())
    except (ImportError, AttributeError, OSError, RuntimeError, TypeError):
        return ""
    return executable if isinstance(executable, str) else ""


def _parse_ffprobe_streams(payload: bytes) -> list[dict[str, object]]:
    try:
        decoded = json.loads(payload.decode("utf-8"))
        streams = decoded["streams"]
        if not isinstance(streams, list):
            raise ValueError
        return [dict(item) for item in streams if isinstance(item, dict)]
    except (UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise _unavailable("unsupported", "视频元数据格式无效。") from exc


_FFMPEG_STREAM = re.compile(
    r"^\s*Stream #\d+:\d+.*?:\s*(Video|Audio):\s*([A-Za-z0-9_]+)(.*)$",
    re.IGNORECASE,
)


def _parse_ffmpeg_streams(output: bytes) -> list[dict[str, object]]:
    """Parse only the input section; null-output streams are not source codecs."""
    try:
        text = output.decode("utf-8", "replace")
    except (AttributeError, TypeError) as exc:
        raise _unavailable("unsupported", "视频元数据格式无效。") from exc
    streams: list[dict[str, object]] = []
    in_input = False
    try:
        for line in text.splitlines():
            if re.match(r"^\s*Input #\d+", line):
                in_input = True
                continue
            if not in_input:
                continue
            if re.match(r"^\s*(?:Stream mapping|Output #)", line):
                break
            if ": Video:" not in line and ": Audio:" not in line:
                continue
            match = _FFMPEG_STREAM.match(line)
            if match is None:
                raise ValueError
            kind = match.group(1).lower()
            item: dict[str, object] = {"codec_type": kind, "codec_name": match.group(2).lower()}
            if kind == "video":
                # The first comma-separated field after the codec/profile is the
                # pixel format (for example `yuv420p(progressive)`).
                fields = match.group(3).split(",")
                if len(fields) < 2:
                    raise ValueError
                item["pix_fmt"] = fields[1].strip().split("(", 1)[0].strip().lower()
            streams.append(item)
    except ValueError as exc:
        raise _unavailable("unsupported", "视频元数据格式无效。") from exc
    if not streams:
        raise _unavailable("unsupported", "视频元数据中没有可验证的音视频流。")
    return streams


def _video_streams(path: Path) -> list[dict[str, object]]:
    ffprobe = _ffprobe()
    if ffprobe:
        completed = _run_process(
            [
                ffprobe, "-v", "error", "-show_entries", "stream=codec_type,codec_name,pix_fmt",
                "-of", "json", str(path),
            ],
            _PROBE_TIMEOUT_SECONDS,
        )
        if (
            completed.returncode != 0
            or len(completed.stdout) > _PROCESS_OUTPUT_LIMIT
            or len(completed.stderr) > _PROCESS_OUTPUT_LIMIT
        ):
            raise _unavailable("unsupported", "视频元数据无法安全验证。")
        return _parse_ffprobe_streams(completed.stdout)

    ffmpeg = _ffmpeg()
    if not ffmpeg:
        raise _unavailable("unavailable", "本机缺少视频验证工具，无法安全提供视频。")
    completed = _run_process(
        [
            ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-i", str(path),
            "-map", "0:v:0?", "-map", "0:a:0?", "-t", "0.001", "-f", "null", "-",
        ],
        _PROBE_TIMEOUT_SECONDS,
    )
    if (
        completed.returncode != 0
        or len(completed.stdout) > _PROCESS_OUTPUT_LIMIT
        or len(completed.stderr) > _PROCESS_OUTPUT_LIMIT
    ):
        raise _unavailable("unsupported", "视频元数据无法通过 FFmpeg 安全验证。")
    return _parse_ffmpeg_streams(completed.stderr)


def _video_compatible(path: Path) -> bool:
    streams = _video_streams(path)
    videos = [item for item in streams if isinstance(item, dict) and item.get("codec_type") == "video"]
    audio = [item for item in streams if isinstance(item, dict) and item.get("codec_type") == "audio"]
    return (
        bool(videos)
        and all(
            item.get("codec_name") == "h264" and item.get("pix_fmt") in {"yuv420p", "yuvj420p"}
            for item in videos
        )
        and all(item.get("codec_name") == "aac" for item in audio)
    )


def _transcode_video(source: Path, destination: Path) -> None:
    executable = _ffmpeg()
    if not executable:
        raise _unavailable("unsupported", "视频编码不兼容，且本机缺少安全转码工具。")
    completed = _run_process(
        [
            executable, "-nostdin", "-n", "-v", "error", "-i", str(source),
            "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart", "-fs", str(_KIND_LIMITS["video"] + 1), "-f", "mp4",
            str(destination),
        ],
        _TRANSCODE_TIMEOUT_SECONDS,
    )
    if completed.returncode != 0 or len(completed.stdout) > _PROCESS_OUTPUT_LIMIT or len(completed.stderr) > _PROCESS_OUTPUT_LIMIT:
        raise _unavailable("unsupported", "视频转码失败，无法提供浏览器兼容版本。")


class MediaResolver:
    """Resolve private media references into inspected, cache-contained files."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)
        self._slots = threading.BoundedSemaphore(2)
        self._condition = threading.Condition()
        self._clients_lock = threading.Lock()
        self._clients: dict[tuple[str, str], _Client] = {}
        self._active = 0
        self._closed = False

    def _enter(self) -> None:
        with self._condition:
            if self._closed:
                raise _unavailable("unavailable", "媒体解析器已关闭。")
            self._active += 1

    def _leave(self) -> None:
        with self._condition:
            self._active -= 1
            if self._active == 0:
                self._condition.notify_all()

    def _cache_root(self) -> Path:
        try:
            candidate = self.cache_dir.expanduser()
            candidate.mkdir(parents=True, exist_ok=True)
            _directory(candidate, code="unavailable")
            root = candidate.resolve(strict=True)
            _directory(root, code="unavailable")
            return root
        except MediaUnavailable:
            raise
        except (OSError, RuntimeError) as exc:
            raise _unavailable("unavailable", "媒体缓存目录不可用。") from exc

    @staticmethod
    def _namespace(ref: _Reference) -> str:
        identity = [
            "wechat4", str(ref.source_root), ref.account, ref.conversation_id, ref.local_id,
            ref.local_type, ref.shard, ref.server_id, ref.kind,
        ]
        encoded = json.dumps(identity, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        return hashlib.sha256(encoded).hexdigest()

    def _client(self, ref: _Reference) -> _Client:
        key = (os.path.normcase(str(ref.source_root)), ref.account)
        with self._clients_lock:
            existing = self._clients.get(key)
            if existing is not None:
                return existing
            database_class, downloader_class = _load_backend()
            db = database_class(db_dir=str(ref.source_root), account=ref.account)
            try:
                downloader = downloader_class(db, image_key_scan_timeout=_IMAGE_KEY_SCAN_TIMEOUT_SECONDS)
            except Exception:
                close = getattr(db, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
                raise
            client = _Client(db=db, downloader=downloader, root=ref.source_root, account=ref.account)
            self._clients[key] = client
            return client

    @staticmethod
    def _validate_client(client: _Client, ref: _Reference) -> None:
        if client.root != ref.source_root or client.account != ref.account or str(getattr(client.db, "account", "")) != ref.account:
            raise _unavailable("invalid_ref", "媒体读取组件切换到了非声明账号，已拒绝访问。")
        try:
            actual_root = Path(getattr(client.db, "db_dir")).resolve(strict=True)
            actual_account = Path(getattr(client.db, "account_dir")).resolve(strict=True)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            raise _unavailable("invalid_ref", "媒体读取组件的数据库位置无效。") from exc
        if actual_root != ref.source_root or actual_account != ref.source_root / ref.account:
            raise _unavailable("invalid_ref", "媒体读取组件的数据库位置与引用不一致。")
        _directory(actual_root, code="invalid_ref")
        _directory(actual_account, code="invalid_ref")

    @staticmethod
    def _validate_row(db: Any, ref: _Reference) -> None:
        row = db.get_message_row(
            ref.conversation_id, ref.local_id, local_type=ref.local_type, shard=ref.shard,
        )
        if not isinstance(row, Mapping):
            raise _unavailable("not_found", "找不到与引用完全匹配的本地媒体消息。")
        try:
            matches = (
                int(row.get("local_id")) == ref.local_id
                and int(row.get("local_type")) == ref.local_type
                and str(row.get("shard") or "") == ref.shard
                and int(row.get("server_id") or 0) == ref.server_id
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise _unavailable("invalid_ref", "本地媒体消息标识无效。") from exc
        if not matches:
            raise _unavailable("invalid_ref", "本地媒体消息与引用不一致，已拒绝访问。")

    def _cached(self, path: Path, cache_root: Path, kind: str) -> MediaResource | None:
        try:
            os.lstat(path)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise _unavailable("unavailable", "媒体缓存无法读取。") from exc
        resource = _inspect_file(path, cache_root, kind)
        if kind == "video" and not _video_compatible(path):
            raise _unavailable("unsupported", "缓存视频未通过浏览器兼容性验证。")
        return resource

    @staticmethod
    def _commit(source: MediaResource, destination: Path, cache_root: Path, kind: str) -> MediaResource:
        try:
            os.replace(source.path, destination)
        except OSError as exc:
            raise _unavailable("unavailable", "媒体缓存写入失败。") from exc
        return _inspect_file(destination, cache_root, kind)

    def _download(self, client: _Client, ref: _Reference, work: Path) -> str | os.PathLike[str] | None:
        downloader = client.downloader
        if ref.kind == "image":
            return downloader.download_image(
                ref.conversation_id, ref.local_id, save_dir=str(work), tier="best", shard=ref.shard,
            )
        if ref.kind == "voice":
            return downloader.download_voice(
                ref.conversation_id, ref.local_id, save_dir=str(work), to_wav=True, shard=ref.shard,
            )
        if ref.kind == "video":
            return downloader.download_video(
                ref.conversation_id, ref.local_id, save_dir=str(work), shard=ref.shard,
            )
        from .media_sticker import resolve_sticker

        return resolve_sticker(client.db, downloader, ref, work)

    def _resolve(self, ref: MediaRef, kind: str) -> MediaResource:
        reference = _validate_reference(ref, kind)
        cache_root = self._cache_root()
        namespace = cache_root / self._namespace(reference)
        try:
            namespace.mkdir(mode=0o700, exist_ok=True)
            _directory(namespace, code="unavailable")
        except MediaUnavailable:
            raise
        except OSError as exc:
            raise _unavailable("unavailable", "媒体缓存命名空间不可用。") from exc
        destination = namespace / "resource.bin"
        cached = self._cached(destination, cache_root, reference.kind)
        if cached is not None:
            return cached

        client = self._client(reference)
        with client.lock:
            cached = self._cached(destination, cache_root, reference.kind)
            if cached is not None:
                return cached
            self._validate_client(client, reference)
            self._validate_row(client.db, reference)
            try:
                work = Path(tempfile.mkdtemp(prefix=".work-", dir=namespace))
                _directory(work)
            except OSError as exc:
                raise _unavailable("unavailable", "无法建立受控的媒体工作目录。") from exc
            try:
                output = self._download(client, reference, work)
                if not output:
                    raise _unavailable("not_found", "本地媒体尚未落地、已清理或无法解码。")
                try:
                    candidate_path = Path(output)
                except TypeError as exc:
                    raise _unavailable("unsafe_path", "媒体组件返回了无效路径。") from exc
                candidate = _inspect_file(candidate_path, work, reference.kind)
                if reference.kind in {"image", "sticker", "voice"}:
                    return self._commit(candidate, destination, cache_root, reference.kind)
                if _video_compatible(candidate.path):
                    return self._commit(candidate, destination, cache_root, reference.kind)
                converted = work / "converted.mp4"
                _transcode_video(candidate.path, converted)
                converted_resource = _inspect_file(converted, work, "video")
                if not _video_compatible(converted):
                    raise _unavailable("unsupported", "转码后的视频仍未通过浏览器兼容性验证。")
                return self._commit(converted_resource, destination, cache_root, "video")
            finally:
                try:
                    _directory(work)
                    shutil.rmtree(work)
                except (OSError, MediaUnavailable):
                    pass

    def resolve(self, ref: MediaRef, kind: str) -> MediaResource:
        """Resolve one reference synchronously, with at most two active workers."""
        self._enter()
        try:
            with self._slots:
                try:
                    return self._resolve(ref, kind)
                except MediaUnavailable as exc:
                    # Discard chained backend errors: their text can contain private paths,
                    # account names or raw message ids.  Only the safe public error escapes.
                    raise MediaUnavailable(exc.code, exc.safe_message) from None
                except Exception:
                    raise _unavailable("unavailable", "媒体读取失败；未返回任何本地文件。") from None
        finally:
            self._leave()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            while self._active:
                self._condition.wait()
        with self._clients_lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            for owner in (client.downloader, client.db):
                close = getattr(owner, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
