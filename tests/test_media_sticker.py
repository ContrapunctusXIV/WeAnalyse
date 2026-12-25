"""Synthetic tests for bounded local sticker resolution; no real chat data."""
from __future__ import annotations

import hashlib
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

from weanalyse import media_sticker
from weanalyse.media import MediaUnavailable
from weanalyse.media_sticker import resolve_sticker
from weanalyse.models import MediaRef

MD5 = "0123456789abcdef0123456789ABCDEF"
OTHER_MD5 = "fedcba9876543210fedcba9876543210"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"synthetic-jpeg" + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic-png"
GIF = b"GIF89a" + b"synthetic-gif"
WEBP = b"RIFF" + (16).to_bytes(4, "little") + b"WEBP" + b"synthetic-webp"
WXGF = b"wxgf" + b"private-container"


class FakeDB:
    def __init__(self, root: Path, ref: MediaRef) -> None:
        self.account = ref.account
        self.account_dir = root / ref.account
        self.row: dict[str, object] | None = {
            "local_id": ref.local_id,
            "local_type": ref.local_type,
            "server_id": ref.server_id,
            "shard": ref.shard,
            "packed_info": b"binary-prefix\x00" + MD5.encode("ascii") + b"\x00suffix",
            "content": "<msg><emoji md5=\"not-used\" /></msg>",
        }
        self.calls: list[tuple[object, ...]] = []
        self.error: Exception | None = None
        self.friendly = ""

    def get_message_row(self, user: str, local_id: int, *, local_type: int, shard: str):
        self.calls.append((user, local_id, local_type, shard))
        if self.error is not None:
            raise self.error
        return self.row

    def _friendly_content(self, _value: bytes, _label: str) -> str:
        return self.friendly


class FakeDownloader:
    def __init__(self) -> None:
        self.results: dict[str, object] = {}
        self.calls: list[Path] = []

    def decrypt_image(self, dat_path: str) -> bytes:
        path = Path(dat_path)
        self.calls.append(path)
        result = self.results.get(path.name, PNG)
        if isinstance(result, Exception):
            raise result
        if callable(result):
            result = result(path)
        return result  # type: ignore[return-value]


def make_ref(root: Path, **changes: object) -> MediaRef:
    values: dict[str, object] = {
        "provider": "wechat4",
        "source_root": str(root),
        "account": "wxid_private_account",
        "conversation_id": "wxid_private_chat",
        "local_id": 41,
        "local_type": 47,
        "shard": "message__message_2.db",
        "server_id": 9,
    }
    values.update(changes)
    return MediaRef(**values)  # type: ignore[arg-type]


def make_case(tmp_path: Path):
    root = tmp_path / "source-root"
    work = tmp_path / "work"
    ref = make_ref(root)
    (root / ref.account).mkdir(parents=True)
    work.mkdir()
    db = FakeDB(root, ref)
    downloader = FakeDownloader()
    return ref, db, downloader, work


def attachment_root(root: Path, ref: MediaRef) -> Path:
    chat_md5 = hashlib.md5(ref.conversation_id.encode("utf-8")).hexdigest()
    return root / ref.account / "msg" / "attach" / chat_md5


def make_dat(root: Path, ref: MediaRef, name: str, *, month: bool = True, folder: str = "Img") -> Path:
    base = attachment_root(root, ref)
    directory = base / "2026-12" / folder if month else base / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"synthetic-encrypted-cache")
    return path


@pytest.mark.parametrize(
    ("data", "extension"),
    [(JPEG, ".jpg"), (PNG, ".png"), (GIF, ".gif"), (WEBP, ".webp")],
)
def test_supported_magic_exact_lookup_and_work_containment(
    tmp_path: Path, data: bytes, extension: str,
) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    original = source.read_bytes()
    downloader.results[source.name] = data

    output = resolve_sticker(db, downloader, ref, work)

    assert output.parent == work.resolve()
    assert output.suffix == extension
    assert output.read_bytes() == data
    assert source.read_bytes() == original
    assert db.calls == [(ref.conversation_id, ref.local_id, ref.local_type, ref.shard)]
    assert downloader.calls == [source]
    assert MD5.lower() not in output.name
    assert ref.conversation_id not in output.name


def test_original_is_preferred_and_stops_before_lower_tiers(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    root = Path(ref.source_root)
    original = make_dat(root, ref, MD5.lower() + "_h.dat")
    make_dat(root, ref, MD5.lower() + ".dat")
    make_dat(root, ref, MD5.lower() + "_t.dat")
    downloader.results.update({original.name: JPEG, MD5.lower() + ".dat": PNG, MD5.lower() + "_t.dat": GIF})

    output = resolve_sticker(db, downloader, ref, work)

    assert output.read_bytes() == JPEG
    assert downloader.calls == [original]


def test_md5_can_come_from_friendly_decoded_content(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    db.row["packed_info"] = b""
    db.row["content"] = b"compressed-content"
    db.friendly = f'<msg><emoji idbuffer="{"f" * 32}" md5="{MD5}" /></msg>'
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    downloader.results[source.name] = GIF

    output = resolve_sticker(db, downloader, ref, work)

    assert output.read_bytes() == GIF and downloader.calls == [source]


def test_tier_fallback_after_decrypt_failure_and_wxgf(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    root = Path(ref.source_root)
    original = make_dat(root, ref, MD5.lower() + "_h.dat", month=False, folder="Emoji")
    middle = make_dat(root, ref, MD5.lower() + ".dat", folder="Emoji")
    thumb = make_dat(root, ref, MD5.lower() + "_t.dat", month=False, folder="Img")
    downloader.results.update({original.name: RuntimeError("private decrypt failure"), middle.name: WXGF, thumb.name: GIF})

    output = resolve_sticker(db, downloader, ref, work)

    assert output.read_bytes() == GIF
    assert output.suffix == ".gif"
    assert downloader.calls == [original, middle, thumb]


def test_content_string_md5_and_direct_emoji_directory(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    assert isinstance(db.row, dict)
    db.row["packed_info"] = None
    db.row["content"] = f'<msg><emoji md5="{MD5.lower()}" desc="synthetic" /></msg>'
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat", month=False, folder="Emoji")

    output = resolve_sticker(db, downloader, ref, work)

    assert output.read_bytes() == PNG
    assert downloader.calls == [source]


def test_packed_info_has_priority_over_content(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    assert isinstance(db.row, dict)
    db.row["content"] = f'<emoji md5="{OTHER_MD5}" />'
    expected = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    make_dat(Path(ref.source_root), ref, OTHER_MD5 + ".dat")

    resolve_sticker(db, downloader, ref, work)

    assert downloader.calls == [expected]


def test_missing_md5_is_unsupported_without_decrypting(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    assert isinstance(db.row, dict)
    db.row["packed_info"] = b"no fingerprint"
    db.row["content"] = "<msg><emoji md5=\"short\" /></msg>"

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsupported"
    assert downloader.calls == []
    assert list(work.iterdir()) == []


def test_missing_cache_does_not_search_outside_attachment_root(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    outside = tmp_path / "outside" / (MD5.lower() + ".dat")
    outside.parent.mkdir()
    outside.write_bytes(b"must-not-be-read")

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "not_found"
    assert downloader.calls == []


def test_unknown_subdirectories_are_not_recursed(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    base = attachment_root(Path(ref.source_root), ref)
    hidden = base / "2026-12" / "Unrelated" / (MD5.lower() + ".dat")
    hidden.parent.mkdir(parents=True)
    hidden.write_bytes(b"must-not-be-read")

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "not_found"
    assert downloader.calls == []


@pytest.mark.parametrize("data", [WXGF, b"WXGF" + b"container", b"<svg xmlns=\"http://www.w3.org/2000/svg\"/>", b""])
def test_wxgf_and_unknown_formats_are_never_written(tmp_path: Path, data: bytes) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    downloader.results[source.name] = data

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsupported"
    assert list(work.iterdir()) == []


def test_encrypted_candidate_size_limit_skips_decrypt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    source.write_bytes(b"123456789")
    monkeypatch.setattr(media_sticker, "_MAX_IMAGE_BYTES", 8)

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsupported"
    assert "大小" in caught.value.safe_message
    assert downloader.calls == []


def test_decrypted_size_limit_is_enforced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    source.write_bytes(b"x")
    downloader.results[source.name] = PNG
    monkeypatch.setattr(media_sticker, "_MAX_IMAGE_BYTES", len(PNG) - 1)

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsupported"
    assert list(work.iterdir()) == []


def test_candidate_count_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    root = Path(ref.source_root)
    for suffix in media_sticker._TIER_SUFFIXES:
        make_dat(root, ref, MD5.lower() + suffix)
    monkeypatch.setattr(media_sticker, "_MAX_CANDIDATES", 2)

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsupported"
    assert downloader.calls == []


def test_scan_entry_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    base = attachment_root(Path(ref.source_root), ref)
    base.mkdir(parents=True)
    (base / "one").write_bytes(b"1")
    (base / "two").write_bytes(b"2")
    monkeypatch.setattr(media_sticker, "_MAX_SCAN_ENTRIES", 1)

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsupported"
    assert downloader.calls == []


@pytest.mark.parametrize(
    ("field", "value"),
    [("local_id", 42), ("local_type", 11000), ("shard", "message__other.db"), ("server_id", 10)],
)
def test_mismatched_message_row_is_rejected(tmp_path: Path, field: str, value: object) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    assert isinstance(db.row, dict)
    db.row[field] = value

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "invalid_ref"
    assert downloader.calls == []


@pytest.mark.parametrize(
    "changes",
    [
        {"provider": "other"}, {"account": "../escape"}, {"conversation_id": "bad/user"},
        {"local_id": True}, {"local_id": 0}, {"local_type": 3}, {"shard": ""}, {"server_id": -1},
    ],
)
def test_invalid_reference_is_rejected_before_row_read(tmp_path: Path, changes: dict[str, object]) -> None:
    root = tmp_path / "source-root"
    work = tmp_path / "work"
    ref = make_ref(root, **changes)
    (root / "wxid_private_account").mkdir(parents=True)
    work.mkdir()
    db = FakeDB(root, ref)
    downloader = FakeDownloader()

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "invalid_ref"
    assert db.calls == []
    assert downloader.calls == []


def test_database_account_path_mismatch_is_rejected(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    other = Path(ref.source_root) / "wxid_other_account"
    other.mkdir()
    db.account_dir = other

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "invalid_ref"
    assert db.calls == []


def test_reparse_candidate_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    real_lstat = media_sticker.os.lstat

    def fake_lstat(path: object):
        value = real_lstat(path)
        if Path(path) == source:  # type: ignore[arg-type]
            return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=media_sticker._REPARSE_POINT)
        return value

    monkeypatch.setattr(media_sticker.os, "lstat", fake_lstat)
    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsafe_path"
    assert downloader.calls == []


def test_non_regular_candidate_is_rejected(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    source.unlink()
    source.mkdir()

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsafe_path"
    assert downloader.calls == []


def test_reparse_work_directory_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    real_lstat = media_sticker.os.lstat

    def fake_lstat(path: object):
        value = real_lstat(path)
        if Path(path) == work:  # type: ignore[arg-type]
            return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=media_sticker._REPARSE_POINT)
        return value

    monkeypatch.setattr(media_sticker.os, "lstat", fake_lstat)
    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsafe_path"
    assert db.calls == []


def test_source_mutation_during_decrypt_is_rejected(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")

    def mutate(path: Path) -> bytes:
        with path.open("ab") as stream:
            stream.write(b"mutation")
        return PNG

    downloader.results[source.name] = mutate
    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    assert caught.value.code == "unsafe_path"
    assert list(work.iterdir()) == []


def test_database_exception_is_sanitized_even_in_traceback(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    secret = f"{ref.source_root} {ref.account} {ref.conversation_id} {ref.shard}"
    db.error = RuntimeError(secret)

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    rendered = "".join(traceback.format_exception(caught.value))
    assert caught.value.code == "unavailable"
    assert caught.value.safe_message == "表情读取失败；未返回任何本地文件。"
    assert secret not in rendered
    assert "wxid_private" not in rendered
    assert str(work) not in rendered


def test_decrypt_exception_is_sanitized_and_never_returns_raw_dat(tmp_path: Path) -> None:
    ref, db, downloader, work = make_case(tmp_path)
    source = make_dat(Path(ref.source_root), ref, MD5.lower() + ".dat")
    secret = f"{source} {ref.conversation_id} {MD5}"
    downloader.results[source.name] = RuntimeError(secret)

    with pytest.raises(MediaUnavailable) as caught:
        resolve_sticker(db, downloader, ref, work)

    rendered = "".join(traceback.format_exception(caught.value))
    assert caught.value.code == "unavailable"
    assert "未返回任何原始缓存文件" in caught.value.safe_message
    assert secret not in rendered
    assert str(source) not in rendered
    assert list(work.iterdir()) == []
