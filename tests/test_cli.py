"""CLI contract tests for WeAnalyse 2.0 (docs/CONTRACT.md §5).

Covers: --help / --version, Chinese error handling and exit codes, doctor,
inspect --json, export round-trip, report --from/--to/--anonymize/--save-json/--open,
and the default `weanalyse demo` 3-minute path (run in a temporary directory).
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import weanalyse.cli as cli
from weanalyse import __version__
from weanalyse.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Asia/Shanghai")


# ---------------------------------------------------------------------------
# helpers / fixtures
# ---------------------------------------------------------------------------


def _ts(local_time: str) -> str:
    """Epoch seconds for an Asia/Shanghai wall-clock time, as a CSV string."""
    moment = datetime.strptime(local_time, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    return str(int(moment.timestamp()))


def _run_module(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run ``python -m weanalyse ...`` as a real subprocess (UTF-8 decoded)."""
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(REPO_ROOT / "src") + (os.pathsep + existing if existing else "")
    env.setdefault("PYTHONUTF8", "1")
    return subprocess.run(
        [sys.executable, "-m", "weanalyse", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )


@pytest.fixture()
def tiny_wif(tmp_path: Path) -> Path:
    """A small hand-written WIF directory with deterministic dates and names.

    Messages: 8 total (7 non-system) across a friend + a group, on 2025-01-01..03.
    """
    root = tmp_path / "tiny-wif"
    root.mkdir(parents=True, exist_ok=True)
    conversations = [
        ("c1", "林夏", "friend"),
        ("c2", "大学室友群", "group"),
    ]
    rows = [
        ("2025-01-01 10:00", "c1", "1", "我", "text", "新年快乐"),
        ("2025-01-01 10:01", "c1", "0", "林夏", "text", "新年快乐！"),
        ("2025-01-01 23:30", "c1", "0", "林夏", "text", "哈哈，晚安"),
        ("2025-01-02 09:00", "c2", "1", "我", "text", "大家早上好"),
        ("2025-01-02 09:05", "c2", "0", "阿哲", "text", "早"),
        ("2025-01-02 23:00", "c2", "0", "小北", "sticker", "[捂脸]"),
        ("2025-01-03 01:30", "c1", "1", "我", "text", "睡不着"),
        ("2025-01-03 08:00", "c1", "", "系统", "system", "你撤回了一条消息"),
    ]
    manifest = {
        "format": "weanalyse-interchange",
        "version": 1,
        "exported_at": "2025-01-04T00:00:00+08:00",
        "generator": f"weanalyse {__version__}",
        "count": len(rows),
        "source": {"format": "weanalyse", "path": "tiny-wif", "label": "手工测试数据", "note": ""},
    }
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    with (root / "conversations.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["conversation_id", "conversation_name", "conversation_kind"])
        writer.writerows(conversations)
    with (root / "messages.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "conversation_id", "is_self", "sender", "kind", "text"])
        for local_time, conversation_id, is_self, sender, kind, text in rows:
            writer.writerow([_ts(local_time), conversation_id, is_self, sender, kind, text])
    return root


@pytest.fixture(scope="module")
def demo_workspace(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, subprocess.CompletedProcess[str]]:
    """Run the real default ``weanalyse demo`` once in a clean temporary cwd."""
    root = tmp_path_factory.mktemp("weanalyse-demo-e2e")
    proc = _run_module("demo", cwd=root)
    return root, proc


@pytest.fixture()
def tiny_dataset(tiny_wif: Path):
    """The tiny WIF fixture loaded through the real sources layer."""
    from weanalyse.sources import load_dataset

    return load_dataset(tiny_wif)


def _recording_loader(dataset, calls: list[dict]):
    """Fake ``load_dataset`` with the extended CONTRACT §2.6 signature."""

    def fake_load(path, *, format="auto", start=None, end=None, timezone="Asia/Shanghai"):
        calls.append({
            "path": str(path),
            "format": format,
            "start": start,
            "end": end,
            "timezone": timezone,
        })
        return dataset

    return fake_load


# ---------------------------------------------------------------------------
# help / version / usage errors
# ---------------------------------------------------------------------------


def test_help_lists_commands_and_global_options(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    for command in ("demo", "report", "inspect", "export", "doctor"):
        assert command in out
    assert "--version" in out
    assert "--debug" in out
    assert "weanalyse demo" in out


def test_no_arguments_prints_help_and_succeeds(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "命令" in out and "demo" in out


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("demo", ["--out", "--report", "--seed", "--no-report", "--open", "--quiet"]),
        (
            "report",
            [
                "--format", "--from", "--to", "--out", "--title", "--top", "--max-words",
                "--timezone", "--anonymize", "--save-json", "--open", "--quiet",
            ],
        ),
        ("inspect", ["--json", "--format", "--from", "--to", "--timezone"]),
        ("export", ["--out", "--format", "--anonymize", "--from", "--to", "--timezone"]),
        ("doctor", ["doctor"]),
    ],
)
def test_subcommand_help_lists_contract_options(
    command: str, expected: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([command, "--help"]) == 0
    out = capsys.readouterr().out
    assert command in out
    for token in expected:
        assert token in out, f"{command} --help 缺少 {token}"


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    out = capsys.readouterr().out
    assert __version__ in out
    assert "weanalyse" in out.lower()


def test_python_m_weanalyse_version_and_help(tmp_path: Path) -> None:
    version_proc = _run_module("--version", cwd=tmp_path)
    assert version_proc.returncode == 0, version_proc.stderr
    assert __version__ in version_proc.stdout
    help_proc = _run_module("--help", cwd=tmp_path)
    assert help_proc.returncode == 0, help_proc.stderr
    assert "demo" in help_proc.stdout and "report" in help_proc.stdout


def test_console_script_entrypoint() -> None:
    script = shutil.which("weanalyse")
    if script is None:
        pytest.skip("weanalyse console script 不在 PATH 上（未安装 editable 包）")
    proc = subprocess.run(
        [script, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60
    )
    assert proc.returncode == 0
    assert __version__ in proc.stdout


def test_usage_errors_are_chinese(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report"]) == 2
    err = capsys.readouterr().err
    assert "错误" in err and "缺少必需参数" in err

    assert main(["report", "x.json", "--bogus"]) == 2
    err = capsys.readouterr().err
    assert "无法识别的参数" in err

    assert main(["report", "x.json", "--top", "abc"]) == 2
    err = capsys.readouterr().err
    assert "整数" in err

    assert main(["frobnicate"]) == 2
    err = capsys.readouterr().err
    assert "无效" in err and "错误" in err

    assert main(["export", "x.json"]) == 2
    err = capsys.readouterr().err
    assert "缺少必需参数" in err and "--out" in err


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def test_doctor_reports_environment_ready(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["doctor"])
    captured = capsys.readouterr()
    assert code == 0, captured.out + captured.err
    out = captured.out
    assert "Python" in out
    assert "jieba" in out
    assert "ECharts" in out
    assert "报告模板" in out
    assert "wechat4 可选依赖" in out
    assert "[通过]" in out
    assert "[失败]" not in out
    assert "结论" in out


def test_doctor_works_in_fresh_directory(tmp_path: Path) -> None:
    proc = _run_module("doctor", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[通过]" in proc.stdout
    assert "结论" in proc.stdout


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------


def test_inspect_json_is_pure_json_and_has_contract_fields(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inspect", str(tiny_wif), "--json"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    info = json.loads(captured.out)
    assert info["format"] == "weanalyse"
    assert Path(info["path"]).resolve() == tiny_wif.resolve()
    assert info["label"]
    assert info["messages"] == 8
    assert info["conversations"] == 2
    assert info["conversation_kinds"] == {"friend": 1, "group": 1}
    assert info["start"] == "2025-01-01"
    assert info["end"] == "2025-01-03"
    assert info["days"] == 3
    assert info["types"] == {"text": 6, "sticker": 1, "system": 1}
    assert info["warnings"] == []


def test_inspect_human_summary(tiny_wif: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", str(tiny_wif)]) == 0
    out = capsys.readouterr().out
    assert "weanalyse" in out
    assert "消息条数" in out and "8" in out
    assert "2025-01-01" in out and "2025-01-03" in out
    assert "会话数量：2" in out
    assert "好友 1" in out and "群聊 1" in out
    assert "文字 6" in out
    assert "数据提示：无" in out


def test_inspect_missing_source_is_friendly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "does-not-exist.json"
    assert main(["inspect", str(missing)]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err
    assert "下一步建议" in err
    assert "Traceback" not in err
    assert "does-not-exist" in err or "不存在" in err


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------


def test_export_writes_wif_and_roundtrips(
    tiny_wif: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "exported"
    assert main(["export", str(tiny_wif), "--out", str(out)]) == 0
    captured = capsys.readouterr()
    assert "交换格式" in captured.out
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "weanalyse-interchange"
    assert manifest["version"] == 1
    assert manifest["count"] == 8
    assert (out / "conversations.csv").is_file()
    assert (out / "messages.csv").is_file()

    assert main(["inspect", str(out), "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["format"] == "weanalyse"
    assert info["messages"] == 8
    assert info["conversations"] == 2
    assert info["start"] == "2025-01-01"
    assert info["end"] == "2025-01-03"


def test_export_anonymize_removes_original_names(
    tiny_wif: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "exported-anon"
    assert main(["export", str(tiny_wif), "--out", str(out), "--anonymize"]) == 0
    capsys.readouterr()
    messages_text = (out / "messages.csv").read_text(encoding="utf-8-sig")
    conversations_text = (out / "conversations.csv").read_text(encoding="utf-8-sig")
    assert "林夏" not in messages_text and "林夏" not in conversations_text
    assert "阿哲" not in messages_text and "小北" not in messages_text
    assert "大学室友群" not in conversations_text
    assert "好友 01" in conversations_text
    assert "群聊 01" in conversations_text


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def test_report_end_to_end_with_open_title_and_save_json(
    tiny_wif: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "report.html"
    payload_path = tmp_path / "payload.json"
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: opened.append(url) or True)

    code = main(
        [
            "report", str(tiny_wif),
            "--out", str(out),
            "--title", "测试小报告",
            "--open",
            "--save-json", str(payload_path),
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    assert "报告已生成" in captured.out
    assert str(out) in captured.out
    assert "Top 联系人" in captured.out and "林夏" in captured.out
    assert out.is_file()
    html = out.read_text(encoding="utf-8")
    assert html.lstrip().lower().startswith("<!doctype html")
    assert "weanalyse-data" in html
    assert "echarts" in html.lower()
    assert len(opened) == 1
    assert opened[0].startswith("file:")
    assert "report.html" in opened[0]

    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["meta"]["title"] == "测试小报告"
    assert payload["meta"]["anonymized"] is False
    assert payload["summary"]["all_messages"] == 8
    assert payload["summary"]["total_messages"] == 7
    assert payload["summary"]["system_messages"] == 1
    assert payload["relations"]["top_contacts"][0]["name"] == "林夏"


def test_report_from_to_filter_is_inclusive(
    tiny_wif: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "jan2.html"
    payload_path = tmp_path / "jan2.json"
    code = main(
        [
            "report", str(tiny_wif),
            "--from", "2025-01-02", "--to", "2025-01-02",
            "--out", str(out), "--save-json", str(payload_path),
        ]
    )
    assert code == 0
    capsys.readouterr()
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload["meta"]["period"]["start"] == "2025-01-02"
    assert payload["meta"]["period"]["end"] == "2025-01-02"
    assert payload["summary"]["all_messages"] == 3
    assert payload["summary"]["total_messages"] == 3
    assert payload["summary"]["system_messages"] == 0


def test_report_default_out_is_outputs_report_html(
    tiny_wif: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["report", str(tiny_wif), "--quiet"]) == 0
    assert capsys.readouterr().out == ""
    default_report = tmp_path / "outputs" / "report.html"
    assert default_report.is_file()
    assert default_report.stat().st_size > 0


def test_report_save_json_creates_parent_directories(
    tiny_wif: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload_path = tmp_path / "nested" / "deep" / "payload.json"
    assert main(["report", str(tiny_wif), "--save-json", str(payload_path), "--out", str(tmp_path / "x.html"), "--quiet"]) == 0
    assert json.loads(payload_path.read_text(encoding="utf-8"))["schema_version"] == 1


def test_report_anonymize_and_quiet(
    tiny_wif: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "anon.html"
    payload_path = tmp_path / "anon.json"
    code = main(
        [
            "report", str(tiny_wif), "--anonymize",
            "--out", str(out), "--save-json", str(payload_path), "--quiet",
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload["meta"]["anonymized"] is True
    assert payload["relations"]["top_contacts"][0]["name"] == "好友 01"
    assert payload["relations"]["top_groups"][0]["name"] == "群聊 01"
    assert "林夏" not in json.dumps(payload, ensure_ascii=False)
    assert "大学室友群" not in json.dumps(payload, ensure_ascii=False)
    assert out.is_file()


def test_report_missing_source_is_friendly(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "no-such-export.json"
    code = main(["report", str(missing)])
    captured = capsys.readouterr()
    assert code == 1
    assert "错误：" in captured.err
    assert "下一步建议" in captured.err
    assert "Traceback" not in captured.err
    assert "no-such-export" in captured.err or "不存在" in captured.err


def test_report_debug_prints_traceback(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "no-such-export.json"
    assert main(["report", str(missing), "--debug"]) == 1
    err = capsys.readouterr().err
    assert "Traceback" in err
    assert "错误：" in err
    assert "下一步建议" in err


def test_report_bad_date_and_reversed_range_are_friendly(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["report", str(tiny_wif), "--from", "2025-13-40"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "YYYY-MM-DD" in err

    assert main(["report", str(tiny_wif), "--from", "2025-01-05", "--to", "2025-01-01"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "不能晚于" in err


def test_report_invalid_timezone_is_friendly(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["report", str(tiny_wif), "--timezone", "Mars/Olympus"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "时区" in err


def test_report_empty_date_range_is_friendly(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["report", str(tiny_wif), "--from", "2030-01-01", "--to", "2030-12-31"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "没有剩余消息" in err
    assert "inspect" in err


def test_report_rejects_negative_top(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["report", str(tiny_wif), "--top", "-1"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "--top" in err


# ---------------------------------------------------------------------------
# interruption / unexpected errors
# ---------------------------------------------------------------------------


def test_keyboard_interrupt_returns_130(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _interrupt(_args: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_cmd_demo", _interrupt)
    assert main(["demo"]) == 130
    err = capsys.readouterr().err
    assert "已取消" in err


def test_unexpected_error_is_wrapped_and_debug_shows_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _boom(_args: object) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "_cmd_doctor", _boom)
    assert main(["doctor"]) == 1
    err = capsys.readouterr().err
    assert "错误：boom" in err
    assert "下一步建议" in err
    assert "Traceback" not in err

    assert main(["doctor", "--debug"]) == 1
    err = capsys.readouterr().err
    assert "Traceback" in err
    assert "错误：boom" in err


# ---------------------------------------------------------------------------
# demo (default 3-minute path) + inspect on the generated data
# ---------------------------------------------------------------------------


def test_demo_defaults_end_to_end(
    demo_workspace: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    root, proc = demo_workspace
    assert proc.returncode == 0, proc.stderr
    data_dir = root / "demo-data"
    report = root / "demo-report.html"
    assert data_dir.is_dir()
    assert (data_dir / "MM.sqlite").is_file()
    assert (data_dir / "WCDB_Contact.sqlite").is_file()
    assert report.is_file()
    assert report.stat().st_size > 100_000
    html = report.read_text(encoding="utf-8")
    assert html.lstrip().lower().startswith("<!doctype html")
    assert "weanalyse-data" in html
    assert "echarts" in html.lower()
    assert "报告已生成" in proc.stdout
    assert str(report) in proc.stdout
    assert "演示数据" in proc.stdout
    assert "错误" not in proc.stderr or "错误" in proc.stdout


def test_inspect_demo_data_json(
    demo_workspace: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    root, demo_proc = demo_workspace
    assert demo_proc.returncode == 0, demo_proc.stderr
    proc = _run_module("inspect", str(root / "demo-data"), "--json", cwd=root)
    assert proc.returncode == 0, proc.stderr
    info = json.loads(proc.stdout)
    assert info["format"] == "legacy-ios"
    assert info["messages"] >= 22_000
    assert info["conversations"] >= 23
    assert info["start"] == "2025-01-01"
    assert info["end"] == "2025-12-31"
    assert info["types"].get("text", 0) > 0
    assert isinstance(info["warnings"], list)


def test_report_demo_month_filtered_anonymized(
    demo_workspace: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    root, demo_proc = demo_workspace
    assert demo_proc.returncode == 0, demo_proc.stderr
    out = root / "march.html"
    payload_path = root / "march.json"
    proc = _run_module(
        "report", str(root / "demo-data"),
        "--from", "2025-03-01", "--to", "2025-03-31",
        "--anonymize", "--out", str(out), "--save-json", str(payload_path),
        "--title", "三月回顾", "--top", "3", "--max-words", "5", "--quiet",
        cwd=root,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == ""
    assert out.is_file()
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    period = payload["meta"]["period"]
    assert "2025-03-01" <= period["start"] <= period["end"] <= "2025-03-31"
    assert payload["meta"]["title"] == "三月回顾"
    assert payload["meta"]["anonymized"] is True
    assert payload["summary"]["total_messages"] > 0
    assert len(payload["relations"]["top_contacts"]) <= 3
    assert len(payload["content"]["top_words"]) <= 5
    assert payload["relations"]["top_contacts"][0]["name"].startswith("好友 ")


def test_demo_no_report_only_generates_data(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Seed 1 with --no-report should be fast-ish and must not create an HTML file.
    code = main(["demo", "--out", str(tmp_path / "demo-data"), "--report", str(tmp_path / "should-not-exist.html"), "--no-report", "--seed", "1"])
    captured = capsys.readouterr()
    assert code == 0
    assert "演示数据" in captured.out
    assert not (tmp_path / "should-not-exist.html").exists()
    assert (tmp_path / "demo-data" / "MM.sqlite").is_file()


# ---------------------------------------------------------------------------
# wechat4 + read-time window filters (CONTRACT §2.6)
# ---------------------------------------------------------------------------


def test_format_help_lists_wechat4_and_optional_dependency(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report", "--help"]) == 0
    out = capsys.readouterr().out
    assert "wechat4" in out
    assert "可选依赖" in out
    assert "pip install -e" in out and ".[wechat4]" in out
    assert "wechat4" in cli.FORMAT_CHOICES
    assert cli.FORMAT_CHOICES[0] == "auto"

    parser = cli.build_parser()
    assert parser.parse_args(["report", "some-source", "--format", "wechat4"]).format == "wechat4"
    assert parser.parse_args(["inspect", "some-source", "--format", "wechat4"]).format == "wechat4"
    assert parser.parse_args(["export", "some-source", "--out", "out", "--format", "wechat4"]).format == "wechat4"


def test_format_invalid_choice_is_chinese(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report", "x.json", "--format", "wechat5"]) == 2
    err = capsys.readouterr().err
    assert "错误" in err and "无效" in err
    assert "wechat4" in err


def test_format_choices_match_sources_supported_formats() -> None:
    from weanalyse import sources

    assert "wechat4" in sources.SUPPORTED_FORMATS
    assert set(cli.FORMAT_CHOICES) == {"auto", *sources.SUPPORTED_FORMATS}


def test_report_passes_window_to_load_dataset(
    tiny_wif: Path,
    tiny_dataset,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from weanalyse import sources

    calls: list[dict] = []
    monkeypatch.setattr(sources, "load_dataset", _recording_loader(tiny_dataset, calls))

    payload_path = tmp_path / "windowed.json"
    out = tmp_path / "windowed.html"
    code = main(
        [
            "report", str(tiny_wif),
            "--from", "2025-01-02", "--to", "2025-01-02", "--timezone", "Asia/Shanghai",
            "--out", str(out), "--save-json", str(payload_path), "--quiet",
        ]
    )
    assert code == 0
    assert capsys.readouterr().out == ""
    assert calls == [
        {
            "path": str(tiny_wif),
            "format": "auto",
            "start": "2025-01-02",
            "end": "2025-01-02",
            "timezone": "Asia/Shanghai",
        }
    ]
    # The fake ignores the window; the post-load filter_dataset fallback still applies it.
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload["summary"]["all_messages"] == 3
    assert payload["meta"]["period"]["start"] == "2025-01-02"
    assert payload["meta"]["period"]["end"] == "2025-01-02"


def test_inspect_forwards_wechat4_format_and_window(
    tiny_wif: Path,
    tiny_dataset,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from weanalyse import sources

    calls: list[dict] = []
    monkeypatch.setattr(sources, "load_dataset", _recording_loader(tiny_dataset, calls))

    assert main(
        [
            "inspect", str(tiny_wif), "--format", "wechat4",
            "--from", "2025-01-02", "--to", "2025-01-02", "--timezone", "Asia/Shanghai", "--json",
        ]
    ) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    info = json.loads(captured.out)
    assert calls == [
        {
            "path": str(tiny_wif),
            "format": "wechat4",
            "start": "2025-01-02",
            "end": "2025-01-02",
            "timezone": "Asia/Shanghai",
        }
    ]
    assert info["messages"] == 3
    assert info["conversations"] == 1
    assert info["conversation_kinds"] == {"group": 1}
    assert info["start"] == "2025-01-02"
    assert info["end"] == "2025-01-02"
    assert info["types"] == {"text": 2, "sticker": 1}

    # Without --from/--to the default timezone is still forwarded (start/end are None).
    calls.clear()
    assert main(["inspect", str(tiny_wif), "--json"]) == 0
    capsys.readouterr()
    assert calls == [
        {"path": str(tiny_wif), "format": "auto", "start": None, "end": None, "timezone": "Asia/Shanghai"}
    ]


def test_export_forwards_window_and_filters(
    tiny_wif: Path,
    tiny_dataset,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from weanalyse import sources

    calls: list[dict] = []
    monkeypatch.setattr(sources, "load_dataset", _recording_loader(tiny_dataset, calls))
    out = tmp_path / "windowed-export"
    assert main(
        [
            "export", str(tiny_wif), "--out", str(out),
            "--from", "2025-01-02", "--to", "2025-01-02", "--timezone", "Asia/Shanghai",
        ]
    ) == 0
    assert "已导出" in capsys.readouterr().out
    assert calls == [
        {
            "path": str(tiny_wif),
            "format": "auto",
            "start": "2025-01-02",
            "end": "2025-01-02",
            "timezone": "Asia/Shanghai",
        }
    ]
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["count"] == 3


def test_inspect_invalid_window_is_friendly(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inspect", str(tiny_wif), "--from", "2025-13-40"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "YYYY-MM-DD" in err

    assert main(["inspect", str(tiny_wif), "--from", "2025-01-05", "--to", "2025-01-01"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "不能晚于" in err

    assert main(["inspect", str(tiny_wif), "--timezone", "Mars/Olympus"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "时区" in err


def test_inspect_empty_window_yields_zero_counts(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inspect", str(tiny_wif), "--from", "2030-01-01", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["messages"] == 0
    assert info["conversations"] == 0
    assert info["start"] is None and info["end"] is None
    assert info["types"] == {}


def test_wechat4_without_window_prints_full_load_hint(
    tiny_wif: Path,
    tiny_dataset,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from weanalyse import sources

    calls: list[dict] = []
    monkeypatch.setattr(sources, "load_dataset", _recording_loader(tiny_dataset, calls))
    out = tmp_path / "full.html"
    assert main(["report", str(tiny_wif), "--format", "wechat4", "--out", str(out), "--quiet"]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""  # --quiet suppresses the hint too
    assert calls[0]["format"] == "wechat4" and calls[0]["start"] is None
    assert out.is_file()

    assert main(["inspect", str(tiny_wif), "--format", "wechat4", "--json"]) == 0
    captured = capsys.readouterr()
    assert "全量" in captured.err
    assert json.loads(captured.out)["messages"] == 8


def test_wechat4_empty_range_source_error_is_friendly(
    tiny_wif: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from weanalyse import sources
    from weanalyse.sources import SourceError

    def fake_load(*args, **kwargs):
        raise SourceError(
            "在所选日期范围内没有 wechat4 消息（2030-01-01 → 2030-12-31，时区 Asia/Shanghai）。"
        )

    monkeypatch.setattr(sources, "load_dataset", fake_load)
    code = main(
        [
            "inspect", str(tiny_wif), "--format", "wechat4",
            "--from", "2030-01-01", "--to", "2030-12-31",
        ]
    )
    assert code == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "没有 wechat4 消息" in err
    assert "下一步建议" in err
    assert "--from" in err and "--to" in err


def test_demo_ci_smoke_command_with_quiet(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """README / CI smoke command must work: demo --seed 7 --out ci-demo ... --quiet."""
    monkeypatch.chdir(tmp_path)
    code = main(
        ["demo", "--seed", "7", "--out", "ci-demo", "--report", "ci-demo-report.html", "--quiet"]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == ""  # --quiet also silences generate_demo statistics
    report = tmp_path / "ci-demo-report.html"
    assert report.is_file() and report.stat().st_size > 100_000
    data_dir = tmp_path / "ci-demo"
    assert (data_dir / "MM.sqlite").is_file()
    assert (data_dir / "WCDB_Contact.sqlite").is_file()
