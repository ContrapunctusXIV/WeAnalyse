"""Synthetic, fully mocked tests for the private media resolver."""
from __future__ import annotations

import concurrent.futures
import dataclasses
import json
import subprocess
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

from weanalyse import media
from weanalyse.media import MediaResolver, MediaResource, MediaUnavailable
from weanalyse.models import MediaRef

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"image" + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic-png"
GIF = b"GIF89a" + b"synthetic-gif"
WEBP = b"RIFF" + (16).to_bytes(4, "little") + b"WEBP" + b"synthetic-webp"
WAV = b"RIFF" + (20).to_bytes(4, "little") + b"WAVEfmt " + b"synthetic-wav"
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42" + b"synthetic-mp4"
SILK = b"#!SILK_V3" + b"not-a-wav"
WXGF = b"wxgf" + b"not-a-browser-image"


def make_ref(root: Path, **changes: object) -> MediaRef:
    values: dict[str, object] = {
        "provider": "wechat4",
        "source_root": str(root),
        "account": "wxid_private_account",
        "conversation_id": "wxid_private_chat",
        "local_id": 41,
        "local_type": 3,
        "shard": "message__message_2.db",
        "server_id": 7,
    }
    values.update(changes)
    return MediaRef(**values)  # type: ignore[arg-type]


def write_output(save_dir: str, name: str, data: bytes) -> Path:
    path = Path(save_dir) / name
    path.write_bytes(data)
    return path


class FakeBackend:
    """In-memory WeChatDB/MediaDownloader doubles; no real chat data is touched."""

    def __init__(self) -> None:
        self.data = {"image": JPEG, "voice": WAV, "video": MP4}
        self.handler = None
        self.row_hook = None
        self.account_override = None
        self.db_init: list[dict[str, object]] = []
        self.downloader_init: list[dict[str, object]] = []
        self.rows: list[tuple[object, ...]] = []
        self.downloads: list[tuple[str, str, int, dict[str, object]]] = []
        self.databases: list[object] = []
        self.downloaders: list[object] = []

    def classes(self) -> tuple[type, type]:
        state = self

        class DB:
            def __init__(self, *, db_dir: str, account: str) -> None:
                self.db_dir = db_dir
                self.account = state.account_override or account
                self.account_dir = str(Path(db_dir) / account)
                self.closed = False
                state.db_init.append({"db_dir": db_dir, "account": account})
                state.databases.append(self)

            def get_message_row(self, user: str, local_id: int, *, local_type: int, shard: str) -> dict[str, object]:
                state.rows.append((user, local_id, local_type, shard))
                row: dict[str, object] = {
                    "local_id": local_id, "local_type": local_type, "shard": shard, "server_id": 7,
                }
                if state.row_hook is not None:
                    row = state.row_hook(row)
                return row

            def close(self) -> None:
                self.closed = True

        class Downloader:
            def __init__(self, db: DB, *, image_key_scan_timeout: float) -> None:
                self.db = db
                self.closed = False
                state.downloader_init.append({"image_key_scan_timeout": image_key_scan_timeout})
                state.downloaders.append(self)

            def result(self, kind: str, user: str, local_id: int, options: dict[str, object]):
                state.downloads.append((kind, user, local_id, dict(options)))
                if state.handler is not None:
                    return state.handler(kind, self, user, local_id, options)
                extension = {"image": "jpg", "voice": "wav", "video": "mp4"}[kind]
                return write_output(str(options["save_dir"]), f"output.{extension}", state.data[kind])

            def download_image(self, user: str, local_id: int, **options: object):
                return self.result("image", user, local_id, options)

            def download_voice(self, user: str, local_id: int, **options: object):
                return self.result("voice", user, local_id, options)

            def download_video(self, user: str, local_id: int, **options: object):
                return self.result("video", user, local_id, options)

            def close(self) -> None:
                self.closed = True

        return DB, Downloader


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    state = FakeBackend()
    monkeypatch.setattr(media, "_load_backend", state.classes)
    return state


@pytest.fixture
def source_root(tmp_path: Path) -> Path:
    root = tmp_path / "source-root"
    (root / "wxid_private_account").mkdir(parents=True)
    return root


def test_public_value_interfaces() -> None:
    assert [item.name for item in dataclasses.fields(MediaResource)] == ["path", "mime", "size"]
    resource = MediaResource(Path("controlled"), "image/png", 12)
    assert (resource.path, resource.mime, resource.size) == (Path("controlled"), "image/png", 12)
    error = MediaUnavailable("unsupported", "安全提示")
    assert isinstance(error, ValueError)
    assert error.code == "unsupported"
    assert error.safe_message == "安全提示"
    assert str(error) == "安全提示"


@pytest.mark.parametrize(
    ("data", "mime"),
    [(JPEG, "image/jpeg"), (PNG, "image/png"), (GIF, "image/gif"), (WEBP, "image/webp")],
)
def test_image_magic_lazy_download_and_cache(
    tmp_path: Path, source_root: Path, backend: FakeBackend, data: bytes, mime: str,
) -> None:
    backend.data["image"] = data
    resolver = MediaResolver(tmp_path / "cache")
    assert backend.db_init == []
    ref = make_ref(source_root)

    first = resolver.resolve(ref, "image")
    second = resolver.resolve(ref, "image")

    assert first == second
    assert first.mime == mime
    assert first.size == len(data)
    assert first.path.read_bytes() == data
    assert first.path.name == "resource.bin"
    assert first.path.parent.parent == (tmp_path / "cache").resolve()
    assert len(first.path.parent.name) == 64
    int(first.path.parent.name, 16)
    assert len(backend.downloads) == 1
    assert len(backend.db_init) == 1
    kind, user, local_id, options = backend.downloads[0]
    assert (kind, user, local_id) == ("image", ref.conversation_id, ref.local_id)
    assert options["tier"] == "best"
    assert options["shard"] == ref.shard
    assert Path(str(options["save_dir"])).parent == first.path.parent
    assert backend.downloader_init[0]["image_key_scan_timeout"] > 0
    resolver.close()
    resolver.close()
    assert backend.databases[0].closed is True
    assert backend.downloaders[0].closed is True
    with pytest.raises(MediaUnavailable, match="已关闭"):
        resolver.resolve(ref, "image")


def test_reference_namespace_separates_same_id_in_different_shards(
    tmp_path: Path, source_root: Path, backend: FakeBackend,
) -> None:
    resolver = MediaResolver(tmp_path / "cache")
    one = make_ref(source_root, shard="message__message_1.db")
    two = make_ref(source_root, shard="message__message_2.db")

    first = resolver.resolve(one, "image")
    second = resolver.resolve(two, "image")

    assert first.path.parent != second.path.parent
    assert len(backend.downloads) == 2
    assert [call[3]["shard"] for call in backend.downloads] == [one.shard, two.shard]


@pytest.mark.parametrize("data", [b"<svg xmlns=\"http://www.w3.org/2000/svg\"/>", b"<!DOCTYPE html>", WXGF])
def test_forbidden_image_formats_are_never_returned(
    tmp_path: Path, source_root: Path, backend: FakeBackend, data: bytes,
) -> None:
    backend.data["image"] = data
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    assert caught.value.code == "unsupported"
    assert not list((tmp_path / "cache").glob("*/resource.bin"))


def test_image_output_limit(tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch) -> None:
    backend.data["image"] = JPEG + b"x" * 100
    monkeypatch.setitem(media._KIND_LIMITS, "image", len(JPEG))
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    assert caught.value.code == "unsupported"
    assert "大小" in caught.value.safe_message


def test_voice_requires_actual_wav_and_uses_decode_options(
    tmp_path: Path, source_root: Path, backend: FakeBackend,
) -> None:
    ref = make_ref(source_root, local_type=34)
    resource = MediaResolver(tmp_path / "cache").resolve(ref, "voice")
    assert resource.mime == "audio/wav"
    assert resource.path.read_bytes() == WAV
    options = backend.downloads[0][3]
    assert options["to_wav"] is True
    assert options["shard"] == ref.shard


@pytest.mark.parametrize("data", [SILK, b"\x02#!SILK_V3" + b"raw", MP4])
def test_voice_never_falls_back_to_raw_or_other_format(
    tmp_path: Path, source_root: Path, backend: FakeBackend, data: bytes,
) -> None:
    backend.data["voice"] = data
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=34), "voice")
    assert caught.value.code == "unsupported"
    assert "WAV" in caught.value.safe_message
    assert not list((tmp_path / "cache").glob("*/resource.bin"))


def video_tools(
    monkeypatch: pytest.MonkeyPatch,
    codecs: list[str],
    *,
    ffmpeg: bool = True,
    pixel_formats: list[str] | None = None,
):
    calls: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(
        media.shutil,
        "which",
        lambda name: f"/mock/{name}" if name == "ffprobe" or name == "ffmpeg" and ffmpeg else None,
    )
    monkeypatch.setattr(media, "_ffmpeg", lambda: "/mock/ffmpeg" if ffmpeg else "")

    def run(arguments: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append((list(arguments), dict(options)))
        if Path(arguments[0]).name == "ffprobe":
            index = min(sum(Path(call[0][0]).name == "ffprobe" for call in calls) - 1, len(codecs) - 1)
            codec = codecs[index]
            pixel_format = pixel_formats[index] if pixel_formats is not None else "yuv420p"
            payload = {"streams": [{"codec_type": "video", "codec_name": codec, "pix_fmt": pixel_format}]}
            return subprocess.CompletedProcess(arguments, 0, json.dumps(payload).encode(), b"")
        Path(arguments[-1]).write_bytes(MP4)
        return subprocess.CompletedProcess(arguments, 0, b"", b"")

    monkeypatch.setattr(media.subprocess, "run", run)
    return calls


def test_compatible_video_is_probed_and_returned_without_transcode(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = video_tools(monkeypatch, ["h264"])
    ref = make_ref(source_root, local_type=43)
    resource = MediaResolver(tmp_path / "cache").resolve(ref, "video")
    assert resource.mime == "video/mp4"
    assert resource.path.read_bytes() == MP4
    assert len(calls) == 1
    assert calls[0][1]["timeout"] == media._PROBE_TIMEOUT_SECONDS
    options = backend.downloads[0][3]
    assert options["shard"] == ref.shard
    assert "to_wav" not in options and "tier" not in options


def test_incompatible_video_is_transcoded_with_timeout_and_output_cap(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = video_tools(monkeypatch, ["hevc", "h264"])
    resource = MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert resource.mime == "video/mp4"
    assert [Path(call[0][0]).name for call in calls] == ["ffprobe", "ffmpeg", "ffprobe"]
    ffmpeg_arguments, ffmpeg_options = calls[1]
    assert ffmpeg_options["timeout"] == media._TRANSCODE_TIMEOUT_SECONDS
    assert ffmpeg_arguments[ffmpeg_arguments.index("-c:v") + 1] == "libx264"
    assert ffmpeg_arguments[ffmpeg_arguments.index("-pix_fmt") + 1] == "yuv420p"
    assert int(ffmpeg_arguments[ffmpeg_arguments.index("-fs") + 1]) == media._KIND_LIMITS["video"] + 1


def test_video_without_ffprobe_or_ffmpeg_safely_degrades(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda _name: None)
    monkeypatch.setattr(media, "_ffmpeg", lambda: "")
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert caught.value.code == "unavailable"
    assert "视频验证工具" in caught.value.safe_message


def test_ffmpeg_locator_prefers_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda name: "/mock/path-ffmpeg" if name == "ffmpeg" else None)

    def forbidden_import(_name: str):
        raise AssertionError("imageio_ffmpeg must not be loaded when PATH has FFmpeg")

    monkeypatch.setattr(media.importlib, "import_module", forbidden_import)
    assert media._ffmpeg() == "/mock/path-ffmpeg"


def test_ffmpeg_locator_falls_back_to_imageio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda _name: None)
    module = SimpleNamespace(get_ffmpeg_exe=lambda: "/mock/imageio-ffmpeg")
    monkeypatch.setattr(media.importlib, "import_module", lambda name: module if name == "imageio_ffmpeg" else None)
    assert media._ffmpeg() == "/mock/imageio-ffmpeg"


def ffmpeg_metadata(codec: str, pixel_format: str = "yuv420p") -> bytes:
    return (
        "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'synthetic.mp4':\n"
        f"  Stream #0:0[0x1](und): Video: {codec} (High) (avc1 / 0x31637661), "
        f"{pixel_format}(progressive), 16x16, 1 fps (default)\n"
        "  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp (default)\n"
        "Stream mapping:\n"
        "  Stream #0:0 -> #0:0 (h264 -> wrapped_avframe)\n"
        "Output #0, null, to 'pipe:':\n"
        "  Stream #0:0: Video: wrapped_avframe, yuv420p, 16x16\n"
    ).encode()


def test_missing_ffprobe_uses_readonly_near_zero_ffmpeg_probe(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda _name: None)
    monkeypatch.setattr(media, "_ffmpeg", lambda: "/mock/bundled-ffmpeg")
    calls: list[tuple[list[str], dict[str, object]]] = []

    def run(arguments: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append((list(arguments), dict(options)))
        return subprocess.CompletedProcess(arguments, 0, b"", ffmpeg_metadata("h264"))

    monkeypatch.setattr(media.subprocess, "run", run)
    resource = MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert resource.mime == "video/mp4"
    assert len(calls) == 1
    arguments, options = calls[0]
    assert arguments[0] == "/mock/bundled-ffmpeg"
    assert arguments[arguments.index("-t") + 1] == "0.001"
    assert arguments[-4:] == ["0.001", "-f", "null", "-"]
    assert options["timeout"] == media._PROBE_TIMEOUT_SECONDS
    assert options["stdin"] == subprocess.DEVNULL


def test_ffmpeg_fallback_transcodes_and_rechecks_with_same_executable(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda _name: None)
    monkeypatch.setattr(media, "_ffmpeg", lambda: "/mock/bundled-ffmpeg")
    calls: list[list[str]] = []

    def run(arguments: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(list(arguments))
        if "null" in arguments:
            codec = "hevc" if sum("null" in call for call in calls) == 1 else "h264"
            return subprocess.CompletedProcess(arguments, 0, b"", ffmpeg_metadata(codec))
        Path(arguments[-1]).write_bytes(MP4)
        return subprocess.CompletedProcess(arguments, 0, b"", b"")

    monkeypatch.setattr(media.subprocess, "run", run)
    resource = MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert resource.mime == "video/mp4"
    assert len(calls) == 3
    assert all(call[0] == "/mock/bundled-ffmpeg" for call in calls)
    assert "libx264" in calls[1]


def test_ffmpeg_fallback_metadata_failure_safely_degrades(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda _name: None)
    monkeypatch.setattr(media, "_ffmpeg", lambda: "/mock/bundled-ffmpeg")
    completed = subprocess.CompletedProcess(["ffmpeg"], 1, b"", b"invalid synthetic input")
    monkeypatch.setattr(media.subprocess, "run", lambda *_args, **_options: completed)
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert caught.value.code == "unsupported"


def test_real_imageio_ffmpeg_fallback_with_synthetic_h264(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    imageio_ffmpeg = pytest.importorskip("imageio_ffmpeg")
    try:
        executable = imageio_ffmpeg.get_ffmpeg_exe()
    except (OSError, RuntimeError):
        pytest.skip("imageio-ffmpeg has no bundled executable")
    sample = tmp_path / "synthetic-h264.mp4"
    generated = subprocess.run(
        [
            executable, "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=size=16x16:rate=1", "-frames:v", "1", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(sample),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if generated.returncode != 0:
        pytest.skip("bundled FFmpeg has no usable H.264 encoder")
    backend.data["video"] = sample.read_bytes()
    monkeypatch.setattr(media.shutil, "which", lambda _name: None)

    resource = MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")

    assert resource.mime == "video/mp4"
    assert resource.size == sample.stat().st_size
    assert resource.path.read_bytes() == sample.read_bytes()


def test_incompatible_video_without_ffmpeg_safely_degrades(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    video_tools(monkeypatch, ["hevc"], ffmpeg=False)
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert caught.value.code == "unsupported"
    assert "转码工具" in caught.value.safe_message


def test_h264_ten_bit_video_is_transcoded_for_browser_pixel_format(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = video_tools(monkeypatch, ["h264", "h264"], pixel_formats=["yuv420p10le", "yuv420p"])
    resource = MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert resource.mime == "video/mp4"
    assert [Path(call[0][0]).name for call in calls] == ["ffprobe", "ffmpeg", "ffprobe"]


def test_video_probe_timeout_is_public_timeout(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda name: f"/mock/{name}")

    def timeout(arguments: list[str], **_options: object):
        raise subprocess.TimeoutExpired(arguments, 1)

    monkeypatch.setattr(media.subprocess, "run", timeout)
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert caught.value.code == "timeout"


def test_transcode_output_over_limit_is_rejected(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = video_tools(monkeypatch, ["hevc", "h264"])
    monkeypatch.setitem(media._KIND_LIMITS, "video", len(MP4))

    # Keep the source legal while making the synthetic transcoded file too large.
    backend.data["video"] = MP4[: len(MP4)]
    original_run = media.subprocess.run

    def run(arguments: list[str], **options: object):
        if Path(arguments[0]).name == "ffmpeg":
            calls.append((list(arguments), dict(options)))
            Path(arguments[-1]).write_bytes(MP4 + b"x")
            return subprocess.CompletedProcess(arguments, 0, b"", b"")
        return original_run(arguments, **options)

    monkeypatch.setattr(media.subprocess, "run", run)
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=43), "video")
    assert caught.value.code == "unsupported"
    assert len(calls) == 2


@pytest.mark.parametrize("local_type", [47, 11000])
def test_sticker_uses_bounded_resolver_and_validates_image(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch, local_type: int,
) -> None:
    calls = []

    def resolve(db, downloader, ref, work):
        calls.append((db, ref.local_type, work))
        return write_output(str(work), "sticker.png", PNG)

    monkeypatch.setattr("weanalyse.media_sticker.resolve_sticker", resolve)
    resource = MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, local_type=local_type), "sticker")
    assert resource.mime == "image/png" and resource.path.is_file()
    assert len(calls) == 1 and calls[0][1] == local_type


@pytest.mark.parametrize(
    "changes",
    [
        {"provider": "other"}, {"source_root": ""}, {"account": "../escape"},
        {"conversation_id": "bad/user"}, {"local_id": 0}, {"local_id": True}, {"local_id": "41"},
        {"local_type": 34}, {"shard": "../other.db"}, {"shard": ""}, {"server_id": -1},
    ],
)
def test_invalid_references_fail_before_backend_initialization(
    tmp_path: Path, source_root: Path, monkeypatch: pytest.MonkeyPatch, changes: dict[str, object],
) -> None:
    def forbidden():
        raise AssertionError("backend must not be initialized")

    monkeypatch.setattr(media, "_load_backend", forbidden)
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, **changes), "image")
    assert caught.value.code == "invalid_ref"


def test_kind_mismatch_and_unknown_kind_are_rejected(tmp_path: Path, source_root: Path) -> None:
    resolver = MediaResolver(tmp_path / "cache")
    with pytest.raises(MediaUnavailable) as caught:
        resolver.resolve(make_ref(source_root), "voice")
    assert caught.value.code == "invalid_ref"
    with pytest.raises(MediaUnavailable) as caught:
        resolver.resolve(make_ref(source_root), "file")
    assert caught.value.code == "unsupported"


def test_relative_source_root_is_canonicalized_before_validation(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    resource = MediaResolver(tmp_path / "cache").resolve(make_ref(source_root, source_root=source_root.name), "image")
    assert resource.mime == "image/jpeg"
    assert Path(str(backend.db_init[0]["db_dir"])) == source_root.resolve()


def test_backend_account_switch_is_rejected(tmp_path: Path, source_root: Path, backend: FakeBackend) -> None:
    backend.account_override = "wxid_unexpected"
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    assert caught.value.code == "invalid_ref"
    assert backend.downloads == []


@pytest.mark.parametrize(
    ("field", "value"),
    [("local_id", 42), ("local_type", 34), ("shard", "message__other.db"), ("server_id", 8)],
)
def test_mismatched_database_row_is_rejected(
    tmp_path: Path, source_root: Path, backend: FakeBackend, field: str, value: object,
) -> None:
    def change(row: dict[str, object]) -> dict[str, object]:
        row[field] = value
        return row

    backend.row_hook = change
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    assert caught.value.code == "invalid_ref"
    assert backend.downloads == []


def test_downloaded_file_outside_controlled_work_dir_is_rejected(
    tmp_path: Path, source_root: Path, backend: FakeBackend,
) -> None:
    outside = tmp_path / "outside-private-name.jpg"
    outside.write_bytes(JPEG)
    backend.handler = lambda *_args: outside
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    assert caught.value.code == "unsafe_path"
    public = str(caught.value) + caught.value.safe_message + "".join(traceback.format_exception(caught.value))
    assert str(outside) not in public
    assert "outside-private-name" not in public


def test_non_regular_downloaded_path_is_rejected(tmp_path: Path, source_root: Path, backend: FakeBackend) -> None:
    directory = tmp_path / "not-a-file"
    directory.mkdir()
    backend.handler = lambda *_args: directory
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    assert caught.value.code in {"unsafe_path", "not_found"}


def test_reparse_point_output_is_rejected(
    tmp_path: Path, source_root: Path, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch,
) -> None:
    output: list[Path] = []

    def handler(_kind: str, _downloader: object, _user: str, _local_id: int, options: dict[str, object]) -> Path:
        path = write_output(str(options["save_dir"]), "reparse.jpg", JPEG)
        if media.os.name != "nt":
            target = source_root / "reparse-target.jpg"
            target.write_bytes(JPEG)
            path.unlink()
            path.symlink_to(target)
        output.append(path)
        return path

    backend.handler = handler
    if media.os.name == "nt":
        real_lstat = media.os.lstat

        def fake_lstat(path: object):
            value = real_lstat(path)
            if output and Path(path) == output[0]:  # type: ignore[arg-type]
                return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=media._REPARSE_POINT)
            return value

        monkeypatch.setattr(media.os, "lstat", fake_lstat)
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    assert caught.value.code == "unsafe_path"


def test_backend_exception_is_sanitized_even_in_traceback(
    tmp_path: Path, source_root: Path, backend: FakeBackend,
) -> None:
    secrets = f"{source_root} wxid_private_account wxid_private_chat 41 message__message_2.db"

    def fail(*_args: object):
        raise RuntimeError(secrets)

    backend.handler = fail
    with pytest.raises(MediaUnavailable) as caught:
        MediaResolver(tmp_path / "cache").resolve(make_ref(source_root), "image")
    rendered = "".join(traceback.format_exception(caught.value))
    assert caught.value.safe_message == "媒体读取失败；未返回任何本地文件。"
    assert str(caught.value) == caught.value.safe_message
    assert "wxid_private" not in rendered
    assert str(source_root) not in rendered
    assert "message__message_2.db" not in rendered


def test_global_concurrency_is_limited_to_two(tmp_path: Path, backend: FakeBackend) -> None:
    roots: list[Path] = []
    for account in ("wxid_private_account", "wxid_other_account"):
        root = tmp_path / f"source-{account}"
        (root / account).mkdir(parents=True)
        roots.append(root)
    lock = threading.Lock()
    active = 0
    maximum = 0

    def handler(kind: str, _downloader: object, _user: str, _local_id: int, options: dict[str, object]) -> Path:
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        try:
            time.sleep(0.08)
            return write_output(str(options["save_dir"]), "image.jpg", JPEG)
        finally:
            with lock:
                active -= 1

    backend.handler = handler
    resolver = MediaResolver(tmp_path / "cache")
    refs = [
        make_ref(roots[index % 2], account="wxid_private_account" if index % 2 == 0 else "wxid_other_account", local_id=index + 1)
        for index in range(6)
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        resources = list(pool.map(lambda ref: resolver.resolve(ref, "image"), refs))
    assert len(resources) == 6
    assert maximum == 2
    resolver.close()
