"""WeAnalyse 2.0 command line interface.

The CLI is a thin orchestration layer: loading, filtering, anonymisation,
analysis and rendering all live in their own modules and are imported only when
a command needs them.  That keeps ``weanalyse --help`` / ``doctor`` fast and
robust even when an optional part of the installation is missing.

Entry points: the ``weanalyse`` console script and ``python -m weanalyse`` both
call :func:`main`.

Exit codes: 0 success, 1 runtime error, 2 usage error, 130 interrupted (Ctrl+C).
"""
from __future__ import annotations

import argparse
import importlib
import io
import json
import platform
import re
import sys
import tempfile
import traceback
import warnings
import webbrowser
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from typing import Sequence

from . import __version__

__all__ = ["main", "build_parser"]

_PROG = "weanalyse"
DEFAULT_DEMO_DIR = "demo-data"
DEFAULT_DEMO_REPORT = "demo-report.html"
DEFAULT_REPORT_OUT = "outputs/report.html"
DEFAULT_TITLE = "我的微信数据报告"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_TOP = 10
DEFAULT_MAX_WORDS = 60
FORMAT_CHOICES = ("auto", "legacy-ios", "wda-json", "wechatmsg-csv", "weanalyse", "wechat4")
WECHAT4_INSTALL = 'pip install -e ".[wechat4]"'
WECHAT4_FORMAT_HELP = (
    "数据源格式；默认 auto 自动识别（可选：auto / legacy-ios / wda-json / "
    "wechatmsg-csv / weanalyse / wechat4）。wechat4 为本机微信 4.x 数据库直读，"
    f"需可选依赖：{WECHAT4_INSTALL}"
)
_SOURCE_HELP = (
    "聊天导出文件或目录：.sqlite / .json / .csv / .zip、WIF 目录，"
    "或本机微信 4.x 数据目录（xwechat_files / 账号目录 / db_storage）"
)

_MAIN_EPILOG = """\
常用示例：
  weanalyse ui                                         打开本地导入、会话筛选与报告定制工作台
  weanalyse demo                                      生成演示数据与示例报告（第一次使用从这里开始）
  weanalyse report 我的导出.json --open               从导出文件生成报告并打开
  weanalyse report 导出.zip --from 2025-01-01 --to 2025-12-31 --anonymize
  weanalyse inspect 我的导出.csv --json               查看数据概况（机器可读）
  weanalyse export 我的导出.json --out ./interchange   转为标准交换格式（WIF）
  weanalyse report "D:\\WeChatData\\xwechat_files" --from 2026-01-01 --to 2026-12-31
                                                      直读本机微信 4.x 数据库（需可选依赖：pip install -e ".[wechat4]"）
  weanalyse doctor                                    检查本机环境与报告资源

退出码：0 成功 · 1 运行错误 · 2 参数用法错误 · 130 用户取消（Ctrl+C）
"""

_DEMO_EPILOG = """\
说明：演示数据完全虚构（legacy-ios 结构），不会读取或上传任何真实聊天记录。
默认写入当前目录的 demo-data/ 与 demo-report.html；可直接用浏览器打开报告。
--quiet 不输出进度、摘要及演示数据统计，适合 CI / 脚本静默运行。
"""

_REPORT_EPILOG = """\
示例：
  weanalyse report 我的导出.json --open
  weanalyse report 导出.zip --from 2025-01-01 --to 2025-12-31 --anonymize --out 数据报告.html
  weanalyse report 导出目录 --save-json outputs/payload.json --quiet
  weanalyse report "D:\\WeChatData\\xwechat_files" --from 2026-01-01 --to 2026-12-31

--from / --to 按 --timezone 的自然日过滤（含端点），并传给数据源做读取阶段过滤
（wechat4 直接在 SQL 中按 create_time 过滤，避免加载全量约 210 万条）。
本机微信 4.x 直读（wechat4）需可选依赖：pip install -e ".[wechat4]"。
--anonymize 会稳定替换识别到的联系人 / 群名 / 发言人名字，但不清除正文中的个人信息；
公开分享前仍需人工检查完整报告及相关导出文件。--save-json 保存报告使用的完整 payload。
"""

_INSPECT_EPILOG = """\
--from / --to 按 --timezone 的自然日过滤（含端点），并透传给数据源在读取阶段过滤。
--json 输出字段：format, path, label, note, messages, conversations,
conversation_kinds, start, end, days, timezone, types, warnings。
"""

_EXPORT_EPILOG = """\
可加 --from / --to / --timezone 只导出一段日期范围（wechat4 在读取阶段过滤）。
输出目录（WIF）：manifest.json、conversations.csv、messages.csv。
可把该目录直接交给 `weanalyse report <目录>` 重新生成报告。
"""

_DOCTOR_EPILOG = """\
检查项：Python 版本、jieba、时区数据、核心模块、报告接口、报告模板、
ECharts 资源、wechat4 可选依赖、当前目录与 outputs/ 是否可写。
有「失败」项时退出码为 1；只有「警告」时退出码仍为 0。
"""


class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Preserve hand-written line breaks in descriptions and examples."""


class _ArgumentParser(argparse.ArgumentParser):
    """ArgumentParser whose usage errors are short, friendly and Chinese."""

    def error(self, message: str) -> None:  # noqa: D401 - argparse API
        self.print_usage(sys.stderr)
        friendly = _localize_argparse_error(message)
        self.exit(2, f"{self.prog}: 错误：{friendly}\n请运行 `{self.prog} --help` 查看用法。\n")


class _CliError(Exception):
    """A user-facing CLI error with an actionable next-step hint."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


def _localize_argparse_error(message: str) -> str:
    """Translate the most common argparse error phrases into Chinese."""
    text = message
    text = re.sub(
        r"argument (.+?): invalid choice: (.+?) \(choose from (.+)\)",
        r"参数 \1 的取值 \2 无效（可选：\3）",
        text,
    )
    text = re.sub(r"argument (.+?): invalid int value: (.+)", r"参数 \1 需要整数，收到 \2", text)
    text = re.sub(r"argument (.+?): expected one argument", r"参数 \1 需要一个值", text)
    text = text.replace("the following arguments are required: ", "缺少必需参数：")
    text = text.replace("unrecognized arguments: ", "无法识别的参数：")
    text = text.replace("invalid choice: ", "无效的选项值：")
    text = text.replace("invalid int value: ", "需要整数，收到：")
    return text


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """Add -h/--help and --debug to a subcommand parser.

    --debug uses SUPPRESS as its default so a top-level ``--debug`` is not
    overwritten by the subparser default.
    """
    parser.add_argument("-h", "--help", action="help", help="显示本帮助并退出")
    parser.add_argument("--debug", action="store_true", default=argparse.SUPPRESS, help="出错时显示完整调用栈")


def _set_group_titles(parser: argparse.ArgumentParser) -> None:
    parser._optionals.title = "选项"  # noqa: SLF001 - stable argparse API in 3.11+
    positional = getattr(parser, "_positionals", None)
    if positional is not None:
        positional.title = "位置参数"


def _add_format_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--format",
        dest="format",
        choices=FORMAT_CHOICES,
        default="auto",
        metavar="FORMAT",
        help=WECHAT4_FORMAT_HELP,
    )


def _add_window_options(parser: argparse.ArgumentParser) -> None:
    """Add --from / --to / --timezone; shared by report, inspect and export."""
    parser.add_argument(
        "--from",
        dest="date_from",
        metavar="YYYY-MM-DD",
        help="起始日期（含当天，按 --timezone 的自然日；读取阶段也会传给数据源过滤）",
    )
    parser.add_argument(
        "--to",
        dest="date_to",
        metavar="YYYY-MM-DD",
        help="结束日期（含当天，按 --timezone 的自然日；读取阶段也会传给数据源过滤）",
    )
    parser.add_argument(
        "--timezone",
        metavar="TZ",
        default=DEFAULT_TIMEZONE,
        help=f"IANA 时区名（默认：{DEFAULT_TIMEZONE}）",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the full argparse parser (``weanalyse --help``)."""
    parser = _ArgumentParser(
        prog=_PROG,
        description=(
            "WeAnalyse 2.0 — 把微信聊天记录变成一份可离线打开的数据报告。\n"
            "全程本地计算，不上传任何数据；支持 legacy iOS 备份、WeChatDataAnalysis JSON、\n"
            "WeChatMsg / MemoTrace CSV、WeAnalyse 交换格式（WIF），以及本机微信 4.x 直读（wechat4，可选依赖）。"
        ),
        epilog=_MAIN_EPILOG,
        formatter_class=_HelpFormatter,
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="显示本帮助并退出")
    parser.add_argument("--version", action="version", version=f"{_PROG} {__version__}", help="显示版本号并退出")
    parser.add_argument("--debug", action="store_true", default=False, help="出错时显示完整调用栈（排查问题用）")
    sub = parser.add_subparsers(dest="command", metavar="<命令>", title="命令")

    # ---- demo ---------------------------------------------------------
    demo = sub.add_parser(
        "demo",
        help="生成合成演示数据并输出示例报告",
        description="生成完全虚构的合成演示数据（legacy-ios 结构），并跑通「加载 → 分析 → 报告」全流程。\n"
                    "第一次使用推荐直接运行 `weanalyse demo`。",
        epilog=_DEMO_EPILOG,
        formatter_class=_HelpFormatter,
        add_help=False,
    )
    _add_common_options(demo)
    demo.add_argument("--out", metavar="DIR", default=DEFAULT_DEMO_DIR, help=f"演示数据输出目录（默认：{DEFAULT_DEMO_DIR}）")
    demo.add_argument("--report", metavar="FILE", default=DEFAULT_DEMO_REPORT, help=f"演示报告输出文件（默认：{DEFAULT_DEMO_REPORT}）")
    demo.add_argument("--seed", metavar="N", type=int, default=2025, help="随机种子；相同种子生成相同数据（默认：2025）")
    demo.add_argument("--open", action="store_true", help="生成后用默认浏览器打开报告")
    demo.add_argument("--quiet", action="store_true", help="不输出进度与摘要（只保留错误信息）")
    demo.add_argument("--no-report", action="store_true", help="只生成演示数据，不生成报告")
    _set_group_titles(demo)

    # ---- local web workbench -----------------------------------------
    ui = sub.add_parser(
        "ui",
        help="打开本地导入、会话筛选与报告定制工作台",
        description=(
            "启动仅绑定 127.0.0.1 的本地网页：导入聊天数据、排除广告群、按会话 / 消息类型 / 方向筛选，"
            "选择时间段和报告章节后生成离线 HTML。数据不会上传到互联网。"
        ),
        formatter_class=_HelpFormatter,
        add_help=False,
    )
    _add_common_options(ui)
    ui.add_argument("--host", choices=("127.0.0.1", "localhost"), default="127.0.0.1", help="监听地址（仅限本机回环）")
    ui.add_argument("--port", metavar="N", type=int, default=8765, help="本地端口（默认：8765；0 表示自动选择空闲端口）")
    ui.add_argument("--no-open", action="store_true", help="不自动打开浏览器，只打印访问地址")
    ui.add_argument("--quiet", action="store_true", help="不输出启动信息与 HTTP 访问日志")
    _set_group_titles(ui)

    # ---- report -------------------------------------------------------
    report = sub.add_parser(
        "report",
        help="从一份聊天导出生成离线 HTML 报告",
        description="读取任意受支持的数据源，按时间范围过滤（可选匿名化）后生成一份自包含的离线 HTML 报告。\n"
                    "数据源：legacy iOS MM.sqlite / WeChatDataAnalysis JSON / WeChatMsg CSV / WIF / zip / 目录，\n"
                    "以及本机微信 4.x 数据库（wechat4，可选依赖）。",
        epilog=_REPORT_EPILOG,
        formatter_class=_HelpFormatter,
        add_help=False,
    )
    _add_common_options(report)
    report.add_argument("source", metavar="SOURCE", help=_SOURCE_HELP)
    _add_format_option(report)
    _add_window_options(report)
    report.add_argument("--out", metavar="FILE", default=DEFAULT_REPORT_OUT, help=f"报告输出路径（默认：{DEFAULT_REPORT_OUT}）")
    report.add_argument("--title", metavar="TEXT", default=DEFAULT_TITLE, help=f"报告标题（默认：{DEFAULT_TITLE}）")
    report.add_argument("--top", metavar="N", type=int, default=DEFAULT_TOP, help=f"Top 联系人 / 群聊数量（默认：{DEFAULT_TOP}；0 表示不显示）")
    report.add_argument("--max-words", metavar="N", type=int, default=DEFAULT_MAX_WORDS, help=f"词频榜最大词数（默认：{DEFAULT_MAX_WORDS}；0 表示不显示）")
    report.add_argument("--anonymize", action="store_true", help="匿名化联系人 / 群名 / 发言人（不完整脱敏，分享前仍需检查）")
    report.add_argument("--save-json", metavar="FILE", help="同时把分析 payload 保存为 JSON（UTF-8）")
    report.add_argument("--open", action="store_true", help="生成后用默认浏览器打开报告")
    report.add_argument("--quiet", action="store_true", help="不输出摘要与路径（只保留错误信息）")
    _set_group_titles(report)

    # ---- inspect ------------------------------------------------------
    inspect_p = sub.add_parser(
        "inspect",
        help="查看数据源格式、条数、日期范围与分布",
        description="读取数据源并打印格式、消息数、日期范围、会话数与类型、消息类型分布与数据提示。\n"
                    "加 --json 输出稳定的机器可读结果（不混入任何额外文字）。",
        epilog=_INSPECT_EPILOG,
        formatter_class=_HelpFormatter,
        add_help=False,
    )
    _add_common_options(inspect_p)
    inspect_p.add_argument("source", metavar="SOURCE", help=_SOURCE_HELP)
    _add_format_option(inspect_p)
    _add_window_options(inspect_p)
    inspect_p.add_argument("--json", action="store_true", help="输出机器可读 JSON（仅 JSON，便于管道处理）")
    _set_group_titles(inspect_p)

    # ---- export -------------------------------------------------------
    export_p = sub.add_parser(
        "export",
        help="转换为 WeAnalyse 标准交换格式（WIF）",
        description="把任意受支持的数据源规范化为 WIF：manifest.json + conversations.csv + messages.csv。\n"
                    "可加 --anonymize 在导出前匿名化。",
        epilog=_EXPORT_EPILOG,
        formatter_class=_HelpFormatter,
        add_help=False,
    )
    _add_common_options(export_p)
    export_p.add_argument("source", metavar="SOURCE", help=_SOURCE_HELP)
    export_p.add_argument("--out", metavar="DIR", required=True, help="WIF 输出目录（必填）")
    _add_format_option(export_p)
    _add_window_options(export_p)
    export_p.add_argument("--anonymize", action="store_true", help="导出前匿名化联系人 / 群名 / 发言人")
    _set_group_titles(export_p)

    # ---- doctor -------------------------------------------------------
    doctor = sub.add_parser(
        "doctor",
        help="检查本机环境与报告资源是否就绪",
        description="逐项检查 Python 版本、jieba、时区数据、核心模块、报告模板 / ECharts 资源与输出目录可写性。\n"
                    "任一项失败时退出码为 1。",
        epilog=_DOCTOR_EPILOG,
        formatter_class=_HelpFormatter,
        add_help=False,
    )
    _add_common_options(doctor)
    _set_group_titles(doctor)

    _set_group_titles(parser)
    return parser


def _configure_stdio() -> None:
    """Make Chinese output safe on Windows consoles and when redirected.

    Modern Windows terminals already use UTF-8 through PEP 528; redirected
    pipes may default to the legacy code page (cp936, ...), so switch those to
    UTF-8 with replacement to avoid UnicodeEncodeError.  Never raise from here.
    """
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            continue
        encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "").replace("_", "")
        if encoding in ("", "utf8"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def _absolute(path: str | Path) -> Path:
    """Return an absolute, normalised path without requiring it to exist."""
    return Path(path).expanduser().resolve()


def _write_json_file(payload: dict, path: str | Path) -> Path:
    target = _absolute(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    target.write_text(text + "\n", encoding="utf-8")
    return target


def _normalize_window(
    date_from: str | None, date_to: str | None, timezone: str
) -> tuple[str | None, str | None]:
    """Validate --from / --to / --timezone early and return canonical ISO dates.

    Validating before loading means a typo fails immediately instead of after a
    slow wechat4 (2.1M rows) or archive load.  The messages match the checks in
    :func:`weanalyse.models.filter_dataset`.
    """
    from .models import get_zoneinfo, parse_date

    get_zoneinfo(timezone)
    start = parse_date(date_from) if date_from is not None else None
    end = parse_date(date_to) if date_to is not None else None
    if start is not None and end is not None and start > end:
        raise ValueError(f"开始日期 {start.isoformat()} 不能晚于结束日期 {end.isoformat()}。")
    return (start.isoformat() if start is not None else None, end.isoformat() if end is not None else None)


def _load_dataset_window(
    source: str | Path,
    *,
    format: str,
    start: str | None,
    end: str | None,
    timezone: str,
):
    """Load a dataset, asking the adapter layer to filter at read time.

    CONTRACT §2.6: load_dataset gained optional start/end/timezone so the
    wechat4 adapter can filter in SQL (avoiding a full 2.1M-row load).  Other
    adapters accept and ignore them; the caller still applies filter_dataset
    afterwards as the shared timezone-aware fallback.

    If the installed sources package predates wechat4 (its load_dataset only
    takes ``path`` and ``format``), fall back to a plain load; filter_dataset
    still narrows the window afterwards.
    """
    from .sources import load_dataset

    try:
        return load_dataset(source, format=format, start=start, end=end, timezone=timezone)
    except TypeError as exc:
        message = str(exc)
        if "unexpected keyword argument" in message and any(
            name in message for name in ("start", "end", "timezone")
        ):
            return load_dataset(source, format=format)
        raise


def _wechat4_full_load_hint(format_name: str, start: str | None, end: str | None) -> str | None:
    """Hint shown when wechat4 is asked to read the whole database unfiltered."""
    if format_name == "wechat4" and start is None and end is None:
        return "提示：wechat4 直读全量数据可能较慢；建议用 --from / --to 限定日期范围（在读取阶段过滤）。"
    return None


def _print_summary(payload: dict) -> None:
    """Print a short human summary of an analytics payload."""
    summary = payload.get("summary") or {}
    meta = payload.get("meta") or {}
    period = meta.get("period") or {}
    relations = payload.get("relations") or {}

    print(
        f"时间范围：{period.get('start', '?')} → {period.get('end', '?')}"
        f"（{summary.get('days', 0)} 天，活跃 {summary.get('active_days', 0)} 天）"
    )
    print(
        f"消息总数：{summary.get('total_messages', 0):,} 条"
        f"（发出 {summary.get('sent', 0):,} · 接收 {summary.get('received', 0):,}"
        f" · 方向未知 {summary.get('unknown_direction', 0):,}）"
    )
    print(
        f"会话数量：{summary.get('conversations', 0)} 个"
        f"（好友 {summary.get('friends', 0)} · 群聊 {summary.get('groups', 0)}"
        f" · 公众号 {summary.get('official', 0)}）"
    )
    contacts = relations.get("top_contacts") or []
    if contacts:
        names = "、".join(f"{item.get('name', '?')}（{item.get('messages', 0):,} 条）" for item in contacts[:5])
        print(f"Top 联系人：{names}")
    groups = relations.get("top_groups") or []
    if groups:
        names = "、".join(f"{item.get('name', '?')}（{item.get('messages', 0):,} 条）" for item in groups[:3])
        print(f"Top 群聊：{names}")
    highlights = payload.get("highlights") or []
    if highlights:
        bits = [
            f"{item.get('kicker', '')}：{item.get('title', '')}（{item.get('value', '')}）"
            for item in highlights[:3]
        ]
        print("报告亮点：" + "；".join(bits))
    if meta.get("anonymized"):
        print("已匿名化：联系人 / 群名 / 发言人已替换为代号（--anonymize）。")


def _open_in_browser(path: Path, *, quiet: bool = False) -> None:
    """Open *path* in the default browser; never fail the command if it cannot."""
    try:
        opened = webbrowser.open(path.resolve().as_uri())
    except Exception as exc:  # noqa: BLE001 - opening a browser is best effort
        print(f"提示：无法自动打开浏览器（{type(exc).__name__}: {exc}）。请手动打开：{path}", file=sys.stderr)
        return
    if not quiet:
        if opened:
            print("已在默认浏览器中打开报告。")
        else:
            print(f"提示：未能自动打开浏览器，请手动打开：{path}", file=sys.stderr)


def _cmd_demo(args: argparse.Namespace) -> int:
    from .analytics import analyze
    from .demo import generate_demo
    from .report import write_report
    from .sources import load_dataset

    quiet = bool(getattr(args, "quiet", False))

    def say(*values: object) -> None:
        if not quiet:
            print(*values)

    if args.no_report and args.open and not quiet:
        print("提示：已指定 --no-report，--open 将被忽略。", file=sys.stderr)

    out_dir = _absolute(args.out)
    report_path = None if args.no_report else _absolute(args.report)

    say(f"正在生成合成演示数据（seed={args.seed}）→ {out_dir}")
    if quiet:
        # generate_demo prints its own statistics block; --quiet silences that too.
        with redirect_stdout(io.StringIO()):
            generated = generate_demo(out_dir, seed=args.seed)
    else:
        generated = generate_demo(out_dir, seed=args.seed)
    data_path = Path(generated) if generated is not None else out_dir
    data_path = data_path.expanduser()
    if data_path.is_file():
        data_path = data_path.parent
    data_path = data_path.resolve()
    say(f"演示数据：{data_path}")

    if report_path is None:
        say("已按 --no-report 跳过报告生成。")
        say(f"随时可以运行：weanalyse report \"{data_path}\" --open")
        return 0

    say("正在加载并分析演示数据…")
    dataset = load_dataset(data_path)
    payload = analyze(dataset)
    say("正在渲染离线报告…")
    out_path = Path(write_report(payload, report_path)).resolve()
    if not quiet:
        print()
        _print_summary(payload)
        print()
        print(f"报告已生成：{out_path}")
        print(f"在浏览器中打开即可离线阅读：{out_path.as_uri()}")
        print("提示：演示数据全部为虚构内容；加 --open 可自动打开报告。")
    if args.open:
        _open_in_browser(out_path, quiet=quiet)
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    from .analytics import analyze
    from .anonymize import anonymize_dataset
    from .models import filter_dataset
    from .report import write_report

    if args.top < 0:
        raise _CliError("--top 不能为负数。", "例如：--top 10；传 0 表示不显示联系人 / 群聊榜。")
    if args.max_words < 0:
        raise _CliError("--max-words 不能为负数。", "例如：--max-words 60；传 0 表示不显示词频榜。")

    date_from, date_to = _normalize_window(args.date_from, args.date_to, args.timezone)
    hint = _wechat4_full_load_hint(args.format, date_from, date_to)
    if not args.quiet:
        print(f"正在读取数据：{args.source}")
        if hint:
            print(hint)
    dataset = _load_dataset_window(
        args.source, format=args.format, start=date_from, end=date_to, timezone=args.timezone
    )
    filtered = filter_dataset(dataset, start=date_from, end=date_to, timezone=args.timezone)
    if not filtered.messages:
        raise _CliError(
            "按所选日期范围过滤后没有剩余消息"
            f"（原数据 {len(dataset):,} 条；--from={date_from or '不限'}，--to={date_to or '不限'}）。",
            "请先运行 `weanalyse inspect <SOURCE>` 查看数据日期范围，再调整 --from / --to。",
        )
    if args.anonymize:
        filtered = anonymize_dataset(filtered)
    if not args.quiet:
        print(f"正在分析 {len(filtered):,} 条消息并渲染报告…")

    payload = analyze(
        filtered,
        timezone=args.timezone,
        title=args.title,
        top_n=args.top,
        max_words=args.max_words,
        anonymized=bool(args.anonymize),
    )
    out_path = Path(write_report(payload, args.out)).resolve()
    json_path = _write_json_file(payload, args.save_json) if args.save_json else None

    if not args.quiet:
        print()
        _print_summary(payload)
        print()
        if json_path is not None:
            print(f"分析数据（JSON）：{json_path}")
        print(f"报告已生成：{out_path}")
        print(f"在浏览器中打开即可离线阅读：{out_path.as_uri()}")
    if args.open:
        _open_in_browser(out_path, quiet=args.quiet)
    return 0


def _cmd_ui(args: argparse.Namespace) -> int:
    from .webapp import run

    if not 0 <= args.port <= 65535:
        raise _CliError("--port 必须在 0–65535 之间。", "使用默认的 8765，或传 --port 0 自动选择空闲端口。")
    try:
        return run(host=args.host, port=args.port, open_browser=not args.no_open, quiet=args.quiet)
    except OSError as exc:
        raise _CliError(
            f"无法启动本地工作台：{exc}",
            "端口可能已被占用；请换一个端口，或使用 --port 0 自动选择。",
        ) from exc


def _sorted_counts(counter: Counter, order: Sequence[str]) -> list[tuple[str, int]]:
    """Sort a Counter by count desc, then by the canonical label order."""
    rank = {name: index for index, name in enumerate(order)}
    return sorted(counter.items(), key=lambda item: (-item[1], rank.get(item[0], 999), item[0]))


def _cmd_inspect(args: argparse.Namespace) -> int:
    from .models import CONVERSATION_KIND_LABELS, MESSAGE_KIND_LABELS, dataset_date_range, filter_dataset

    date_from, date_to = _normalize_window(args.date_from, args.date_to, args.timezone)
    hint = _wechat4_full_load_hint(args.format, date_from, date_to)
    if hint:
        print(hint, file=sys.stderr)
    dataset = _load_dataset_window(
        args.source, format=args.format, start=date_from, end=date_to, timezone=args.timezone
    )
    dataset = filter_dataset(dataset, start=date_from, end=date_to, timezone=args.timezone)
    messages = dataset.messages
    source = dataset.source

    conversation_kinds_by_id: dict[str, str] = {}
    for message in messages:
        conversation_kinds_by_id.setdefault(message.conversation_id, message.conversation_kind)
    conversation_kind_counts = Counter(conversation_kinds_by_id.values())
    type_counts = Counter(message.kind for message in messages)
    ordered_conv_kinds = _sorted_counts(conversation_kind_counts, tuple(CONVERSATION_KIND_LABELS))
    ordered_types = _sorted_counts(type_counts, tuple(MESSAGE_KIND_LABELS))

    date_range = dataset_date_range(dataset, args.timezone)
    if date_range is not None:
        start, end = date_range[0].isoformat(), date_range[1].isoformat()
        days = (date_range[1] - date_range[0]).days + 1
    else:
        start, end, days = None, None, 0
    warnings = list(dataset.warnings)

    if args.json:
        info = {
            "format": source.format,
            "path": source.path,
            "label": source.label,
            "note": source.note,
            "messages": len(messages),
            "conversations": len(conversation_kinds_by_id),
            "conversation_kinds": {name: count for name, count in ordered_conv_kinds},
            "start": start,
            "end": end,
            "days": days,
            "timezone": args.timezone,
            "types": {name: count for name, count in ordered_types},
            "warnings": warnings,
        }
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    print(f"格式：{source.format} · {source.label}")
    if source.note:
        print(f"说明：{source.note}")
    print(f"路径：{source.path}")
    print(f"消息条数：{len(messages):,} 条")
    if date_range is not None:
        print(f"日期范围：{start} → {end}（{days} 天，按 {args.timezone}）")
    else:
        print("日期范围：无有效日期")
    if ordered_conv_kinds:
        bits = " · ".join(
            f"{CONVERSATION_KIND_LABELS.get(name, name)} {count:,}" for name, count in ordered_conv_kinds
        )
        print(f"会话数量：{len(conversation_kinds_by_id):,} 个（{bits}）")
    else:
        print("会话数量：0 个")
    if ordered_types:
        bits = " · ".join(f"{MESSAGE_KIND_LABELS.get(name, name)} {count:,}" for name, count in ordered_types)
        print(f"消息类型：{bits}")
    else:
        print("消息类型：无")
    if warnings:
        print(f"数据提示（{len(warnings)} 条）：")
        for warning in warnings[:50]:
            print(f"  - {warning}")
        if len(warnings) > 50:
            print(f"  … 另有 {len(warnings) - 50} 条提示未显示")
    else:
        print("数据提示：无")
    print("提示：加 --json 可输出机器可读结果。")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    from .anonymize import anonymize_dataset
    from .models import filter_dataset
    from .sources import write_interchange

    date_from, date_to = _normalize_window(args.date_from, args.date_to, args.timezone)
    hint = _wechat4_full_load_hint(args.format, date_from, date_to)
    if hint:
        print(hint)
    dataset = _load_dataset_window(
        args.source, format=args.format, start=date_from, end=date_to, timezone=args.timezone
    )
    dataset = filter_dataset(dataset, start=date_from, end=date_to, timezone=args.timezone)
    if not dataset.messages:
        raise _CliError(
            "按所选日期范围过滤后没有剩余消息，未导出任何内容。",
            "请先运行 `weanalyse inspect <SOURCE>` 查看数据日期范围，再调整 --from / --to。",
        )
    if args.anonymize:
        dataset = anonymize_dataset(dataset)
    written = write_interchange(dataset, args.out)
    written_path = Path(written).expanduser().resolve()
    out_dir = written_path.parent if written_path.is_file() else written_path
    conversation_count = len({message.conversation_id for message in dataset.messages})
    print(f"已导出 WeAnalyse 交换格式（WIF）：{out_dir}")
    print(f"  消息 {len(dataset):,} 条 · 会话 {conversation_count:,} 个" + (" · 已匿名化" if args.anonymize else ""))
    print("  文件：manifest.json / conversations.csv / messages.csv")
    print(f"  下一步：weanalyse report \"{out_dir}\" --open")
    return 0


def _probe_writable(directory: Path) -> tuple[bool, str]:
    """Create and remove a tiny temp file to prove *directory* is writable."""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".weanalyse-doctor-", suffix=".tmp", dir=str(directory), delete=True
        ) as handle:
            handle.write(b"weanalyse doctor\n")
            handle.flush()
        return True, ""
    except OSError as exc:
        return False, str(exc)


def _human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def _find_report_dir() -> Path | None:
    report_module = _load_report_module()
    if report_module is None:
        return None
    report_dir = getattr(report_module, "REPORT_DIR", None)
    if report_dir is not None:
        try:
            candidate = Path(report_dir).expanduser().resolve()
            if candidate.is_dir():
                return candidate
        except (TypeError, OSError, ValueError):
            pass
    origin = getattr(report_module, "__file__", None)
    if not origin:
        return None
    return Path(origin).resolve().parent


def _load_report_module():
    """Import weanalyse.report, returning None when it is unavailable."""
    try:
        return importlib.import_module("weanalyse.report")
    except Exception:
        return None


def _module_asset_path(module, attribute: str) -> Path | None:
    """Use an asset constant published by weanalyse.report when it exists."""
    value = getattr(module, attribute, None) if module is not None else None
    if value is None:
        return None
    try:
        path = Path(value).expanduser().resolve()
        if path.is_file() and path.stat().st_size > 0:
            return path
    except (TypeError, OSError, ValueError):
        return None
    return None


def _find_report_template(report_dir: Path) -> Path | None:
    candidates = [
        report_dir / "template.html",
        report_dir / "templates" / "report.html",
        report_dir / "templates" / "template.html",
        report_dir / "report.html",
        report_dir / "report_template.html",
    ]
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    for candidate in sorted(report_dir.rglob("*.html")):
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def _find_echarts(report_dir: Path) -> Path | None:
    candidates = [report_dir / "assets" / "echarts.min.js", report_dir / "echarts.min.js"]
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    for candidate in sorted(report_dir.rglob("echarts*.js")):
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def _collect_doctor_checks() -> list[tuple[str, str, str]]:
    """Return a list of (status, name, detail) checks; status is ok/warn/fail."""
    checks: list[tuple[str, str, str]] = []

    python_version = platform.python_version()
    if sys.version_info >= (3, 11):
        checks.append(("ok", "Python 版本", f"{python_version}（需要 ≥ 3.11）"))
    else:
        checks.append(("fail", "Python 版本", f"{python_version}（需要 ≥ 3.11）— 请升级 Python 后重试"))

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import jieba

        checks.append(("ok", "中文分词 jieba", str(getattr(jieba, "__version__", "已安装"))))
    except Exception as exc:
        checks.append((
            "warn",
            "中文分词 jieba",
            f"不可用（{type(exc).__name__}: {exc}）— 词频分析会降级；可运行 pip install jieba 修复",
        ))

    try:
        from zoneinfo import ZoneInfo

        ZoneInfo("Asia/Shanghai")
        checks.append(("ok", "时区数据", "Asia/Shanghai 可用"))
    except Exception as exc:
        checks.append(("fail", "时区数据", f"缺少 IANA 时区数据（{type(exc).__name__}: {exc}）— 请安装：pip install tzdata"))

    module_errors: list[str] = []
    for module_name in ("weanalyse.sources", "weanalyse.analytics", "weanalyse.anonymize", "weanalyse.report"):
        try:
            importlib.import_module(module_name)
        except Exception as exc:
            module_errors.append(f"{module_name}（{type(exc).__name__}: {exc}）")
    if module_errors:
        checks.append(("fail", "核心模块", "无法导入：" + "；".join(module_errors)))
    else:
        checks.append(("ok", "核心模块", "sources / analytics / anonymize / report 均可导入"))

    try:
        from importlib.util import find_spec

        if find_spec("wechatauto") is not None:
            try:
                from importlib.metadata import version as package_version

                wechatauto_version = package_version("wechatauto-replica")
            except Exception:
                wechatauto_version = "已安装"
            checks.append(("ok", "wechat4 可选依赖", f"wechatauto-replica {wechatauto_version} 已安装"))
        else:
            checks.append((
                "warn",
                "wechat4 可选依赖",
                f"未安装 wechatauto-replica — 仅影响 wechat4 数据源；需要时运行 {WECHAT4_INSTALL}",
            ))
    except Exception as exc:
        checks.append((
            "warn",
            "wechat4 可选依赖",
            f"无法检测（{type(exc).__name__}: {exc}）；需要 wechat4 时运行 {WECHAT4_INSTALL}",
        ))

    try:
        from weanalyse.report import render_report, write_report

        if not (callable(render_report) and callable(write_report)):
            raise TypeError("render_report / write_report 不是可调用对象")
        checks.append(("ok", "报告接口", "render_report / write_report 可用"))
    except Exception as exc:
        checks.append(("fail", "报告接口", f"weanalyse.report 缺少可用接口（{type(exc).__name__}: {exc}）"))

    report_dir = _find_report_dir()
    if report_dir is None:
        checks.append(("fail", "报告模板", "未找到 weanalyse.report 包 — 请确认安装完整（pip install -e .）"))
        checks.append(("fail", "ECharts 资源", "未找到 weanalyse.report 包 — 请确认安装完整（pip install -e .）"))
    else:
        report_module = _load_report_module()
        template = _module_asset_path(report_module, "TEMPLATE_PATH") or _find_report_template(report_dir)
        if template is not None:
            checks.append(("ok", "报告模板", f"{template.name}（{_human_size(template.stat().st_size)}）"))
        else:
            checks.append(("fail", "报告模板", f"未在 {report_dir} 找到 HTML 模板 — 安装可能不完整，请重新 pip install -e ."))
        echarts = _module_asset_path(report_module, "ECHARTS_PATH") or _find_echarts(report_dir)
        if echarts is not None:
            checks.append(("ok", "ECharts 资源", f"{echarts.name}（{_human_size(echarts.stat().st_size)}）"))
        else:
            checks.append(("fail", "ECharts 资源", f"未在 {report_dir} 找到 echarts.min.js — 交互图表将不可用，请重新安装"))

    cwd = Path.cwd()
    cwd_ok, cwd_detail = _probe_writable(cwd)
    if cwd_ok:
        checks.append(("ok", "当前目录可写", str(cwd)))
    else:
        checks.append(("fail", "当前目录可写", f"{cwd} 不可写（{cwd_detail}）— 请切换到有写权限的目录"))
    outputs_dir = cwd / "outputs"
    if outputs_dir.exists():
        outputs_ok, outputs_detail = _probe_writable(outputs_dir)
        if outputs_ok:
            checks.append(("ok", "输出目录 outputs/", str(outputs_dir)))
        else:
            checks.append(("fail", "输出目录 outputs/", f"{outputs_dir} 不可写（{outputs_detail}）— 请修复权限或改用 --out"))
    elif cwd_ok:
        checks.append(("ok", "输出目录 outputs/", "尚未创建；首次生成报告时会自动创建"))
    else:
        checks.append(("fail", "输出目录 outputs/", f"{outputs_dir} 不存在且当前目录不可写"))

    return checks


def _cmd_doctor(args: argparse.Namespace) -> int:
    checks = _collect_doctor_checks()
    labels = {"ok": "通过", "warn": "警告", "fail": "失败"}
    print(f"WeAnalyse {__version__} · 环境自检")
    print("-" * 48)
    for status, name, detail in checks:
        print(f"[{labels.get(status, status)}] {name}：{detail}")
    counts = Counter(status for status, _name, _detail in checks)
    print("-" * 48)
    if counts.get("fail", 0):
        print(
            f"结论：{counts.get('ok', 0)} 项通过，{counts.get('warn', 0)} 项警告，{counts.get('fail', 0)} 项失败。"
            "请先处理失败项，然后重新运行 `weanalyse doctor`。"
        )
        return 1
    if counts.get("warn", 0):
        print(
            f"结论：{counts.get('ok', 0)} 项通过，{counts.get('warn', 0)} 项警告，0 项失败。"
            "环境基本可用（警告项会降级）；可运行 `weanalyse demo` 体验。"
        )
    else:
        print(f"结论：全部 {counts.get('ok', 0)} 项通过，环境就绪。下一步：运行 `weanalyse demo` 体验。")
    return 0


def _get_exception_class(module_name: str, class_name: str) -> type[BaseException] | None:
    try:
        module = importlib.import_module(module_name)
    except Exception:
        return None
    candidate = getattr(module, class_name, None)
    if isinstance(candidate, type) and issubclass(candidate, BaseException):
        return candidate
    return None


def _describe_error(exc: BaseException) -> tuple[str, str]:
    """Return (message, next-step hint) for any exception raised by a command."""
    message = str(exc).strip() or type(exc).__name__
    if isinstance(exc, _CliError):
        return message, exc.hint
    source_error = _get_exception_class("weanalyse.sources", "SourceError")
    if source_error is not None and isinstance(exc, source_error):
        if "没有 wechat4 消息" in message:
            return message, (
                "请先运行 `weanalyse inspect <SOURCE> --from <日期> --to <日期>` 查看数据日期范围，"
                "再调整 --from / --to；或去掉日期筛选。"
            )
        if "wechatauto" in message:
            return message, f"wechat4 是可选数据源：请先安装可选依赖（{WECHAT4_INSTALL}），再重新运行本命令。"
        return message, (
            "请确认数据源路径与格式；可先运行 `weanalyse inspect <SOURCE>` 查看，或阅读 docs/data-sources.md 了解支持的数据源（wechat4 为可选依赖）。"
        )
    analytics_error = _get_exception_class("weanalyse.analytics", "AnalyticsError")
    if analytics_error is not None and isinstance(exc, analytics_error):
        return message, (
            "请检查 --timezone 是否为 IANA 时区名（如 Asia/Shanghai）、--from / --to 是否与数据日期范围匹配"
            "（可先运行 `weanalyse inspect <SOURCE>` 查看），并确认数据中至少有 1 条非系统消息。"
        )
    if isinstance(exc, FileNotFoundError):
        if "报告资源缺失" in message:
            return message, "请重新安装 weanalyse（pip install -e .）以恢复随包分发的报告资源，然后运行 `weanalyse doctor` 复检。"
        return message, "请确认路径是否存在、拼写是否正确；Windows 路径含空格时请用引号包裹。可先运行 `weanalyse inspect <SOURCE>` 试试。"
    if isinstance(exc, PermissionError):
        return message, "请确认输出文件 / 目录可写，或改用 --out 指定其他位置；可运行 `weanalyse doctor` 检查环境。"
    if isinstance(exc, ValueError):
        return message, (
            "请检查参数取值：日期用 YYYY-MM-DD（如 2025-01-01），时区用 IANA 名称（如 Asia/Shanghai）；"
            "也可运行 `weanalyse <命令> --help` 查看用法。"
        )
    if isinstance(exc, OSError):
        return message, "请确认路径与输出目录是否存在且可写；可先运行 `weanalyse doctor` 检查环境。"
    return message, "请核对输入路径与参数后重试；可运行 `weanalyse <命令> --help` 查看用法。"


def _report_error(exc: BaseException, *, debug: bool = False) -> int:
    if debug:
        traceback.print_exception(type(exc), exc, exc.__traceback__)
    message, hint = _describe_error(exc)
    print(f"错误：{message}", file=sys.stderr)
    if hint:
        print(f"下一步建议：{hint}", file=sys.stderr)
    if not debug:
        print("提示：加 --debug 可查看完整调用栈。", file=sys.stderr)
    return 1


def _on_keyboard_interrupt() -> int:
    print("\n已取消（Ctrl+C）。", file=sys.stderr)
    return 130


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "demo":
        return _cmd_demo(args)
    if args.command == "ui":
        return _cmd_ui(args)
    if args.command == "report":
        return _cmd_report(args)
    if args.command == "inspect":
        return _cmd_inspect(args)
    if args.command == "export":
        return _cmd_export(args)
    if args.command == "doctor":
        return _cmd_doctor(args)
    raise _CliError(f"未知命令：{args.command!r}。", "请运行 `weanalyse --help` 查看可用命令。")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the WeAnalyse CLI and return a process exit code."""
    _configure_stdio()
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else (0 if code is None else 1)
    except KeyboardInterrupt:
        return _on_keyboard_interrupt()

    if not getattr(args, "command", None):
        parser.print_help()
        return 0

    debug = bool(getattr(args, "debug", False))
    try:
        return _dispatch(args)
    except KeyboardInterrupt:
        return _on_keyboard_interrupt()
    except Exception as exc:  # noqa: BLE001 - CLI boundary: turn errors into friendly text
        return _report_error(exc, debug=debug)


if __name__ == "__main__":  # pragma: no cover - exercised via -m weanalyse
    raise SystemExit(main())
