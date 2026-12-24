"""Local-only web workbench for importing, filtering and reporting.

The browser is only a UI: source parsing and analysis still use the same
adapters and pipeline as the CLI. The HTTP server binds to loopback, requires
a per-process token for mutations, and never needs a third-party web package.
"""
from __future__ import annotations

import io
import json
import mimetypes
import secrets
import tempfile
import threading
import webbrowser
from collections import OrderedDict
from contextlib import redirect_stdout
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import BinaryIO
from urllib.parse import parse_qs, urlparse

from . import __version__
from .analytics import analyze
from .anonymize import anonymize_dataset
from .models import MESSAGE_KINDS, Dataset, filter_dataset, get_zoneinfo, parse_date
from .reader import ReaderManager, conversation_ref, write_archive
from .report import REPORT_SECTIONS, write_report
from .selection import apply_selection, list_conversations, selection_summary, validate_selection
from .sources import FORMAT_LABELS, load_dataset
from .workspace_store import WorkspaceStore, default_workspace_dir

__all__ = ["ImportWorkspace", "WebError", "create_server", "run"]

WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_TIMEZONE = "Asia/Shanghai"
MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_SESSIONS = 3
ALLOWED_UPLOAD_SUFFIXES = {".zip", ".json", ".csv", ".tsv", ".sqlite", ".sqlite3", ".db"}


class WebError(ValueError):
    """An expected API error that is safe to show in the browser."""

    def __init__(self, message: str, *, status: int = 400, hint: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.hint = hint


def _window(start: str | None, end: str | None, timezone: str) -> tuple[str | None, str | None]:
    get_zoneinfo(timezone)
    start_date = parse_date(start) if start else None
    end_date = parse_date(end) if end else None
    if start_date and end_date and start_date > end_date:
        raise WebError("开始日期不能晚于结束日期。", hint="请调整时间范围后重新扫描。")
    return (start_date.isoformat() if start_date else None, end_date.isoformat() if end_date else None)


def _json_safe_error(exc: Exception) -> WebError:
    if isinstance(exc, WebError):
        return exc
    message = str(exc).strip() or type(exc).__name__
    hint = "请检查数据源、日期与格式；也可以先用 weanalyse inspect 命令排查。"
    return WebError(message, hint=hint)


class ImportWorkspace:
    """Own imported datasets and temporary files for one local server process."""

    def __init__(self, *, state_dir: str | Path | None = None, persist: bool = False) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="weanalyse-web-")
        self.temp_dir = Path(self._temporary.name)
        self.upload_dir = self.temp_dir / "uploads"
        self.upload_dir.mkdir()
        self.reader_manager = ReaderManager()
        self.public_origin = "http://127.0.0.1:8765"
        self._sessions: OrderedDict[str, Dataset] = OrderedDict()
        self._reports: dict[str, Path] = {}
        self._report_archives: dict[str, Path] = {}
        self._session_timezones: dict[str, str] = {}
        self._workspace_state: dict = {}
        self._persistent_sessions: set[str] = set()
        self._restore_error = ""
        self.store = (
            WorkspaceStore(state_dir or default_workspace_dir())
            if persist or state_dir is not None else None
        )
        self._lock = threading.RLock()
        if self.store is not None:
            try:
                restored = self.store.load()
                if restored is not None:
                    state, dataset = restored
                    session_id = str(state.get("session_id") or secrets.token_urlsafe(24))
                    timezone = str(state.get("timezone") or DEFAULT_TIMEZONE)
                    self._sessions[session_id] = dataset
                    self._persistent_sessions.add(session_id)
                    self._session_timezones[session_id] = timezone
                    self._workspace_state = state
                elif self.store.last_error:
                    self._restore_error = self.store.last_error
            except Exception as exc:  # noqa: BLE001 - a bad cache must not prevent a fresh import
                self._restore_error = f"本机工作区缓存恢复失败：{exc}"

    def close(self) -> None:
        self.reader_manager.close()
        with self._lock:
            self._sessions.clear()
            self._reports.clear()
            self._report_archives.clear()
        self._temporary.cleanup()

    def _remember(self, dataset: Dataset, *, persistent: bool = True) -> str:
        session_id = secrets.token_urlsafe(24)
        with self._lock:
            if self.store is not None:
                active_id = str(self._workspace_state.get("session_id") or "")
                for old_id in list(self._sessions):
                    if persistent or old_id != active_id:
                        self._sessions.pop(old_id, None)
                        self._session_timezones.pop(old_id, None)
                if persistent:
                    self._persistent_sessions.clear()
                    self._reports.clear()
                    self._report_archives.clear()
            self._sessions[session_id] = dataset
            while self.store is None and len(self._sessions) > MAX_SESSIONS:
                old_id, _ = self._sessions.popitem(last=False)
                self._reports.pop(old_id, None)
        return session_id

    def _persistence(self) -> dict:
        return {
            "enabled": self.store is not None,
            "path": str(self.store.root) if self.store is not None else "",
            "saved_at": self._workspace_state.get("saved_at", ""),
            "error": self._restore_error,
        }

    def _session_payload(
        self, session_id: str, dataset: Dataset, timezone: str, *, restored: bool = False, isolated: bool = False,
    ) -> dict:
        payload = self._payload(session_id, dataset, timezone)
        payload["restored"] = restored
        payload["persistence"] = self._persistence()
        if isolated:
            payload["persistence"] = {**payload["persistence"], "enabled": False}
        payload["saved_state"] = {
            "import": self._workspace_state.get("import_config", {}),
            "selection": self._workspace_state.get("selection", {}),
            "report": self._workspace_state.get("report_config", {}),
        }
        if isolated:
            payload["saved_state"] = {}
        return payload

    def current(self) -> dict:
        with self._lock:
            return self._current_locked()

    def _current_locked(self) -> dict:
        with self._lock:
            session_id = str(self._workspace_state.get("session_id") or "")
            if session_id not in self._sessions and self._sessions:
                session_id = next(reversed(self._sessions))
            dataset = self._sessions.get(session_id)
        if dataset is None:
            return {"session": None, "persistence": self._persistence()}
        timezone = self._session_timezones.get(session_id, DEFAULT_TIMEZONE)
        return {
            "session": self._session_payload(session_id, dataset, timezone, restored=True),
            "persistence": self._persistence(),
        }

    def save_ui_state(self, session_id: str, config: dict) -> dict:
        with self._lock:
            return self._save_ui_state_locked(session_id, config)

    def _save_ui_state_locked(self, session_id: str, config: dict) -> dict:
        self._dataset(session_id)
        if self.store is not None and session_id not in self._persistent_sessions:
            return {"saved": False, "persistence": self._persistence()}
        if self.store is not None and session_id != self._workspace_state.get("session_id"):
            raise WebError("此标签页已不是当前工作区，请刷新页面后继续。", status=409)
        state = dict(self._workspace_state)
        state["session_id"] = session_id
        if "selection" in config:
            state["selection"] = asdict(validate_selection(config.get("selection") or {}))
        report = config.get("report")
        if isinstance(report, dict):
            allowed = {"title", "output", "top_n", "max_words", "sections", "anonymize"}
            state["report_config"] = {key: report[key] for key in allowed if key in report}
        self._workspace_state = state
        if self.store is not None and session_id in self._persistent_sessions:
            try:
                self._workspace_state = self.store.update_state(state)
                self._restore_error = ""
            except Exception as exc:  # noqa: BLE001 - state saving must not invalidate the live dataset
                self._restore_error = f"界面状态保存失败：{exc}"
        return {"saved": self.store is not None and not self._restore_error, "persistence": self._persistence()}

    def clear_saved(self) -> dict:
        with self._lock:
            return self._clear_saved_locked()

    def _clear_saved_locked(self) -> dict:
        with self._lock:
            self._sessions.clear()
            self._reports.clear()
            self._report_archives.clear()
            self._session_timezones.clear()
            self._persistent_sessions.clear()
            self._workspace_state = {}
        if self.store is not None:
            self.store.clear()
        self._restore_error = ""
        return {"cleared": True, "persistence": self._persistence()}

    def _dataset(self, session_id: str) -> Dataset:
        with self._lock:
            dataset = self._sessions.get(session_id)
        if dataset is None:
            raise WebError(
                "这份导入会话已失效，请重新扫描数据。",
                status=404,
                hint="为避免长期占用内存，本地工作台只保留最近几次导入。",
            )
        return dataset

    @staticmethod
    def _payload(session_id: str, dataset: Dataset, timezone: str) -> dict:
        inventory = list_conversations(dataset, timezone=timezone)
        dates = [row["first_active"] for row in inventory if row["first_active"]]
        end_dates = [row["last_active"] for row in inventory if row["last_active"]]
        kinds: dict[str, int] = {}
        for row in inventory:
            kinds[row["kind"]] = kinds.get(row["kind"], 0) + 1
        source = dataset.source
        return {
            "session_id": session_id,
            "source": {
                "format": source.format,
                "format_label": FORMAT_LABELS.get(source.format, source.format),
                "path": source.path,
                "label": source.label,
                "note": source.note,
            },
            "timezone": timezone,
            "messages": len(dataset.messages),
            "conversations": len(inventory),
            "conversation_kinds": kinds,
            "start": min(dates) if dates else None,
            "end": max(end_dates) if end_dates else None,
            "suspected_marketing": sum(1 for row in inventory if row["suspected_marketing"]),
            "warnings": list(dataset.warnings),
            "inventory": inventory,
        }

    def inspect(
        self, source: str | Path, *, format: str = "auto", start: str | None = None,
        end: str | None = None, timezone: str = DEFAULT_TIMEZONE, persist: bool = True,
    ) -> dict:
        with self._lock:
            return self._inspect_locked(
                source, format=format, start=start, end=end, timezone=timezone, persist=persist,
            )

    def _inspect_locked(
        self,
        source: str | Path,
        *,
        format: str = "auto",
        start: str | None = None,
        end: str | None = None,
        timezone: str = DEFAULT_TIMEZONE,
        persist: bool = True,
    ) -> dict:
        start, end = _window(start, end, timezone)
        try:
            dataset = load_dataset(source, format=format, start=start, end=end, timezone=timezone)
            dataset = filter_dataset(dataset, start=start, end=end, timezone=timezone)
        except Exception as exc:
            raise _json_safe_error(exc) from exc
        session_id = self._remember(dataset, persistent=persist or self.store is None)
        self._session_timezones[session_id] = timezone
        state = {
            "session_id": session_id,
            "timezone": timezone,
            "import_config": {
                "source": str(source), "format": format, "start": start, "end": end,
            },
        }
        if persist or self.store is None:
            self._workspace_state = state
        if self.store is not None and persist:
            try:
                self._workspace_state = self.store.save(dataset, state)
                self._persistent_sessions.add(session_id)
                self._restore_error = ""
            except Exception as exc:  # noqa: BLE001 - keep the successfully imported live session usable
                self._restore_error = f"导入完成，但本机缓存保存失败：{exc}"
        return self._session_payload(
            session_id, dataset, timezone, isolated=not persist and self.store is not None,
        )

    def demo(self) -> dict:
        from .demo import generate_demo

        target = self.temp_dir / f"demo-{secrets.token_hex(4)}"
        try:
            with redirect_stdout(io.StringIO()):
                generate_demo(target, seed=2025)
        except Exception as exc:
            raise _json_safe_error(exc) from exc
        return self.inspect(target, format="legacy-ios", persist=False)

    def save_upload(self, filename: str, stream: BinaryIO, length: int) -> Path:
        """Stream one browser-selected file into this process temp directory."""
        name = Path(filename.replace(chr(92), "/")).name.strip()
        suffix = Path(name).suffix.lower()
        if not name or suffix not in ALLOWED_UPLOAD_SUFFIXES:
            raise WebError("请选择 ZIP、JSON、CSV、TSV 或 SQLite 导出文件。")
        if length < 0 or length > MAX_UPLOAD_BYTES:
            raise WebError("文件大小无效或超过 4 GB 限制。", status=413)
        target = self.upload_dir / f"{secrets.token_hex(6)}-{name}"
        remaining = length
        try:
            with target.open("xb") as output:
                while remaining:
                    chunk = stream.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise WebError("文件传输提前结束，请重新选择文件。", status=400)
                    output.write(chunk)
                    remaining -= len(chunk)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        if length == 0:
            target.unlink(missing_ok=True)
            raise WebError("不能导入空文件。")
        return target

    def preview(self, session_id: str, config: dict) -> dict:
        dataset = self._dataset(session_id)
        try:
            selection = validate_selection(config)
            summary = selection_summary(dataset, selection)
            self.save_ui_state(session_id, {"selection": config})
        except Exception as exc:
            raise _json_safe_error(exc) from exc
        return summary

    def generate(self, session_id: str, config: dict) -> dict:
        dataset = self._dataset(session_id)
        selection_config = config.get("selection") or {}
        timezone = str(config.get("timezone") or DEFAULT_TIMEZONE)
        get_zoneinfo(timezone)
        title = str(config.get("title") or "我的微信数据报告").strip()
        output = str(config.get("output") or "outputs/report.html").strip()
        sections = config.get("sections") or list(REPORT_SECTIONS)
        try:
            top_n = int(config.get("top_n", 10))
            max_words = int(config.get("max_words", 60))
        except (TypeError, ValueError) as exc:
            raise WebError("榜单数量和热词数量必须是整数。") from exc
        if not 0 <= top_n <= 100 or not 0 <= max_words <= 500:
            raise WebError("榜单数量需在 0–100 之间，热词数量需在 0–500 之间。")
        report_id = secrets.token_urlsafe(18)
        self.save_ui_state(session_id, {"selection": selection_config, "report": {
            "title": title, "output": output, "top_n": top_n, "max_words": max_words,
            "sections": sections, "anonymize": bool(config.get("anonymize", False)),
        }})
        try:
            selection = validate_selection(selection_config)
            filtered = apply_selection(dataset, selection)
            summary = selection_summary(dataset, selection)
            if not filtered.messages:
                raise WebError("筛选后没有剩余消息。", hint="请至少保留一个含消息的会话，并放宽类型或方向筛选。")
            anonymized = bool(config.get("anonymize", False))
            if anonymized:
                filtered = anonymize_dataset(filtered)
            payload = analyze(
                filtered, timezone=timezone, title=title, top_n=top_n,
                max_words=max_words, anonymized=anonymized,
            )
            direction_restricted = bool(selection.directions) and set(selection.directions) != {"sent", "received", "unknown"}
            kind_restricted = bool(selection.message_kinds) and set(selection.message_kinds) != set(MESSAGE_KINDS)
            if direction_restricted or kind_restricted:
                payload["relations"]["contact_insights"] = []
                payload["time"]["conversation_sessions"] = {}
                payload["relations"]["quick_responses"] = {}
                payload["content"]["small_counts"]["sticker_streak"] = {}
                payload["methodology"]["notes"].append(
                    "由于方向或消息类型筛选会删除会话段与响应配对所需的消息基线，本次不生成 contact_insights、conversation_sessions、"
                    "quick_responses 与 sticker_streak，"
                    "避免把筛选后的首条消息或跨缺口消息误认为主动发起或真实响应。"
                )
            if selection.directions == ["sent"]:
                payload["methodology"]["notes"].append(
                    "本人视角：本次所有保留指标仅基于 is_self=True 的非系统消息重算；"
                    "is_self=False 与 None 均不并入本人，热词、时段、类型和活跃日均使用同一 lens。"
                )
            out_path = Path(output).expanduser().resolve()
            archive_path = out_path.with_name(out_path.stem + ".reader.sqlite")
            self.reader_manager.release(archive_path)
            archive = write_archive(filtered, archive_path, timezone=timezone)
            payload["meta"]["reader"] = {
                "url": f"{self.public_origin}/reader/report/{report_id}",
                "archive": archive_path.name,
                "messages": archive["messages"],
                "note": "消息正文保存在本机 companion SQLite；阅读器链接需要本机工作台正在运行。",
            }
            candidates: dict[tuple[str, str], set[str]] = {}
            for message in filtered.messages:
                candidates.setdefault((message.conversation_name, message.conversation_kind), set()).add(
                    conversation_ref(message.conversation_id)
                )
            for section, kind in (("top_contacts", "friend"), ("top_groups", "group")):
                for item in payload["relations"][section]:
                    refs = candidates.get((item["name"], kind), set())
                    if len(refs) == 1:
                        item["reader_ref"] = next(iter(refs))
            for item in payload["relations"]["contact_insights"]:
                refs = candidates.get((item["name"], "friend"), set())
                if len(refs) == 1:
                    item["reader_ref"] = next(iter(refs))
            longest_chat = payload["relations"].get("longest_chat_streak", {})
            if longest_chat:
                refs = candidates.get((longest_chat["name"], "friend"), set())
                if len(refs) == 1:
                    longest_chat["reader_ref"] = next(iter(refs))
            most_active = payload["time"].get("conversation_sessions", {}).get("most_active", {})
            if most_active:
                refs = candidates.get((most_active["conversation"], most_active["kind"]), set())
                if len(refs) == 1:
                    most_active["reader_ref"] = next(iter(refs))
            sticker_streak = payload["content"].get("small_counts", {}).get("sticker_streak", {})
            if sticker_streak:
                refs = candidates.get((sticker_streak["conversation"], sticker_streak["kind"]), set())
                if len(refs) == 1:
                    sticker_streak["reader_ref"] = next(iter(refs))
            for item in payload["conversations"]:
                refs = candidates.get((item["name"], item["kind"]), set())
                if len(refs) == 1:
                    item["reader_ref"] = next(iter(refs))
            original_messages = summary["original_messages"]
            original_conversations = summary["original_conversations"]
            kept_messages = summary["kept_messages"]
            kept_conversations = summary["kept_conversations"]
            payload["meta"]["selection"] = summary
            payload["methodology"]["notes"].append(
                f"本地工作台筛选：原始 {original_messages} 条消息 / {original_conversations} 个会话，"
                f"保留 {kept_messages} 条消息 / {kept_conversations} 个会话；排除会话优先于包含名单，"
                "类型与方向筛选在消息级执行。"
                "筛选计数中的消息数包含系统消息，会话数也包含仅有系统消息的会话；"
                "summary.total_messages 与 summary.conversations 则只统计非系统消息及含非系统消息的会话。"
                "因此来源会话数、筛选保留会话数和报告关系会话数可能依次减小，并非同一口径。",
            )
            out_path = write_report(payload, output, sections=sections)
        except Exception as exc:
            raise _json_safe_error(exc) from exc
        with self._lock:
            self._reports[report_id] = out_path
            self._report_archives[report_id] = archive_path
        return {
            "report_id": report_id,
            "report_url": f"/reports/{report_id}",
            "reader_url": f"/reader/report/{report_id}",
            "path": str(out_path),
            "selection": summary,
            "summary": payload["summary"],
            "sections": sections,
        }

    def report(self, report_id: str) -> Path:
        with self._lock:
            path = self._reports.get(report_id)
        if path is None or not path.is_file():
            raise WebError("报告不存在或已被新的导入清理，请重新生成。", status=404)
        return path

    def open_session_reader(self, session_id: str) -> str:
        dataset = self._dataset(session_id)
        archive = self.temp_dir / f"{session_id}.sqlite"
        if not archive.is_file():
            write_archive(dataset, archive)
        return self.reader_manager.open_archive(archive)

    def open_report_reader(self, report_id: str) -> str:
        with self._lock:
            archive = self._report_archives.get(report_id)
        if archive is None or not archive.is_file():
            raise WebError("消息数据库不存在或已被清理，请重新生成报告。", status=404)
        return self.reader_manager.open_archive(archive)


def _make_handler(server: "WeAnalyseServer") -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "WeAnalyse/2.0"

        def log_message(self, format: str, *args: object) -> None:
            if not server.quiet:
                super().log_message(format, *args)

        def _common_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")

        def _send_bytes(self, body: bytes, content_type: str, *, status: int = 200, csp: bool = True) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self._common_headers()
            if csp:
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self'; style-src 'self'; "
                    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
                )
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: dict, *, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self._send_bytes(body, "application/json; charset=utf-8", status=status)

        def _error(self, exc: Exception) -> None:
            error = _json_safe_error(exc)
            self._send_json({"error": str(error), "hint": error.hint}, status=error.status)

        def _authorized(self) -> bool:
            host = self.headers.get("Host", "")
            allowed_hosts = {f"127.0.0.1:{server.server_port}", f"localhost:{server.server_port}"}
            if host not in allowed_hosts:
                self._send_json({"error": "只允许从本机工作台访问。"}, status=403)
                return False
            if not secrets.compare_digest(self.headers.get("X-WeAnalyse-Token", ""), server.token):
                self._send_json({"error": "本地工作台令牌无效，请刷新页面后重试。"}, status=403)
                return False
            return True

        def _json_body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as exc:
                raise WebError("请求长度无效。") from exc
            if length <= 0 or length > MAX_JSON_BYTES:
                raise WebError("配置为空或过大。", status=413)
            try:
                value = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise WebError("配置不是有效的 JSON。") from exc
            if not isinstance(value, dict):
                raise WebError("配置必须是 JSON 对象。")
            return value

        def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
            parsed = urlparse(self.path)
            try:
                if parsed.path.startswith("/reader/"):
                    parts = parsed.path.strip("/").split("/")
                    if len(parts) != 3 or parts[0] != "reader":
                        raise WebError("阅读器地址无效。", status=404)
                    if parts[1] == "import":
                        target = server.workspace.open_session_reader(parts[2])
                    elif parts[1] == "report":
                        target = server.workspace.open_report_reader(parts[2])
                    else:
                        raise WebError("阅读器地址无效。", status=404)
                    if parsed.query:
                        target += "?" + parsed.query
                    self.send_response(302)
                    self.send_header("Location", target)
                    self._common_headers()
                    self.end_headers()
                    return
                if parsed.path == "/api/health":
                    self._send_json({"ok": True, "version": __version__})
                    return
                if parsed.path.startswith("/reports/"):
                    path = server.workspace.report(parsed.path.rsplit("/", 1)[-1])
                    body = path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self._common_headers()
                    self.send_header(
                        "Content-Security-Policy",
                        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                        "img-src data:; connect-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
                    )
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._static(parsed.path)
            except Exception as exc:
                self._error(exc)

        def _static(self, route: str) -> None:
            if route == "/favicon.ico":
                self._send_bytes(b"", "image/x-icon", status=204)
                return
            if route == "/":
                path = WEB_DIR / "index.html"
                body = path.read_text(encoding="utf-8").replace("%%API_TOKEN%%", server.token).encode("utf-8")
                self._send_bytes(body, "text/html; charset=utf-8")
                return
            assets = {"/app.js": WEB_DIR / "app.js", "/app.css": WEB_DIR / "app.css"}
            path = assets.get(route)
            if path is None or not path.is_file():
                self._send_json({"error": "页面不存在。"}, status=404)
                return
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self._send_bytes(path.read_bytes(), f"{content_type}; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802 - stdlib handler API
            if not self._authorized():
                return
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/api/import":
                    query = parse_qs(parsed.query)
                    length = int(self.headers.get("Content-Length", "-1"))
                    path = server.workspace.save_upload(query.get("filename", [""])[0], self.rfile, length)
                    result = server.workspace.inspect(
                        path, format=query.get("format", ["auto"])[0],
                        start=query.get("start", [None])[0], end=query.get("end", [None])[0],
                        timezone=query.get("timezone", [DEFAULT_TIMEZONE])[0],
                    )
                    self._send_json(result)
                    return
                if parsed.path == "/api/demo":
                    self._send_json(server.workspace.demo())
                    return
                data = self._json_body()
                if parsed.path == "/api/workspace":
                    self._send_json(server.workspace.current())
                elif parsed.path == "/api/workspace/clear":
                    self._send_json(server.workspace.clear_saved())
                elif parsed.path == "/api/workspace/state":
                    self._send_json(server.workspace.save_ui_state(
                        str(data.get("session_id") or ""), data.get("state") or {},
                    ))
                elif parsed.path == "/api/inspect":
                    source = str(data.get("source") or "").strip()
                    if not source:
                        raise WebError("请填写聊天导出文件或目录的本地路径。")
                    result = server.workspace.inspect(
                        source, format=str(data.get("format") or "auto"), start=data.get("start"),
                        end=data.get("end"), timezone=str(data.get("timezone") or DEFAULT_TIMEZONE),
                    )
                    self._send_json(result)
                elif parsed.path == "/api/preview":
                    result = server.workspace.preview(str(data.get("session_id") or ""), data.get("selection") or {})
                    self._send_json(result)
                elif parsed.path == "/api/report":
                    result = server.workspace.generate(str(data.get("session_id") or ""), data)
                    self._send_json(result)
                else:
                    self._send_json({"error": "接口不存在。"}, status=404)
            except Exception as exc:
                self._error(exc)

    return Handler


class WeAnalyseServer(ThreadingHTTPServer):
    """Threaded loopback server carrying isolated workspace and token state."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self, address: tuple[str, int], *, quiet: bool = False,
        persist: bool = False, state_dir: str | Path | None = None,
    ) -> None:
        self.workspace = ImportWorkspace(persist=persist, state_dir=state_dir)
        self.token = secrets.token_urlsafe(32)
        self.quiet = quiet
        super().__init__(address, _make_handler(self))
        self.workspace.public_origin = f"http://127.0.0.1:{self.server_port}"

    def server_close(self) -> None:
        self.workspace.close()
        super().server_close()


def create_server(
    *, host: str = "127.0.0.1", port: int = 8765, quiet: bool = False,
    persist: bool = False, state_dir: str | Path | None = None,
) -> WeAnalyseServer:
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("为保护聊天隐私，本地工作台只允许绑定 127.0.0.1 或 localhost。")
    return WeAnalyseServer((host, port), quiet=quiet, persist=persist, state_dir=state_dir)


def run(*, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True, quiet: bool = False) -> int:
    """Run the workbench until Ctrl+C; port 0 asks the OS for a free port."""
    server = create_server(host=host, port=port, quiet=quiet, persist=True)
    url = f"http://127.0.0.1:{server.server_port}/"
    if not quiet:
        print("WeAnalyse 本地筛选工作台")
        print(f"地址：{url}")
        print("数据仅在这台电脑处理；按 Ctrl+C 停止。临时上传会清理，已保存工作区会保留。")
    try:
        if open_browser:
            timer = threading.Timer(0.25, lambda: webbrowser.open(url))
            timer.daemon = True
            timer.start()
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        if not quiet:
            print("\n已停止本地工作台。")
    finally:
        server.server_close()
    return 0
