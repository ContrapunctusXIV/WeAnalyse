"""Offline, self-contained chat report renderer for WeAnalyse 2.0.

Public API::

    render_report(payload: dict, *, sections=None) -> str
    write_report(payload: dict, out_path: str | Path, *, sections=None) -> Path

The renderer only uses the Python standard library.  CSS, JavaScript, the
payload and a local copy of Apache ECharts are inlined into a single HTML
document so the report works when opened directly from file:// with no
network access.  User-provided text is HTML-escaped at render time and, in
the browser, written with textContent; the embedded JSON escapes the
characters that could break out of its script element.
"""

from __future__ import annotations

import html
import json
import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .. import __version__
from ..models import get_zoneinfo

__all__ = [
    "render_report",
    "write_report",
    "REPORT_SECTIONS",
    "REPORT_SECTION_LABELS",
    "REPORT_DIR",
    "TEMPLATE_PATH",
    "CSS_PATH",
    "JS_PATH",
    "ECHARTS_PATH",
    "NOTICES_PATH",
]

REPORT_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = REPORT_DIR / "template.html"
CSS_PATH = REPORT_DIR / "report.css"
JS_PATH = REPORT_DIR / "report.js"
ECHARTS_PATH = REPORT_DIR / "assets" / "echarts.min.js"
NOTICES_PATH = REPORT_DIR / "assets" / "THIRD_PARTY_NOTICES.txt"

REPORT_SECTIONS = ("cover", "highlights", "overview", "time", "relations", "content", "method")
REPORT_SECTION_LABELS = {
    "cover": "封面",
    "highlights": "高光",
    "overview": "总览",
    "time": "时间",
    "relations": "关系",
    "content": "内容",
    "method": "方法",
}

_TONES = ("coral", "jade", "gold", "ink", "sky")

_KIND_COLORS = {
    "text": "#bf4b32",
    "image": "#b58542",
    "sticker": "#3f725f",
    "voice": "#406a86",
    "video": "#655b7a",
    "link": "#8a6d4a",
    "location": "#7d8a4f",
    "card": "#985a6a",
    "call": "#4e858a",
    "file": "#7c6a58",
    "transfer": "#c18b36",
    "redpacket": "#c65a3f",
    "quote": "#6c7a56",
    "applet": "#5c63a0",
    "other": "#9b958a",
}
_KIND_PALETTE = tuple(_KIND_COLORS.values())

_TOKEN_RE = re.compile(r"%%([A-Z0-9_]+)%%")


# ---------------------------------------------------------------------------
# Small defensive helpers
# ---------------------------------------------------------------------------


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    return str(value)


def _esc(value: Any) -> str:
    return html.escape(_text(value), quote=True)


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        try:
            number = float(value.replace(",", "").strip())
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _int(value: Any, default: int = 0) -> int:
    number = _num(value)
    if number is None:
        return default
    return int(round(number))


def _fmt_int(value: Any, default: str = "—") -> str:
    number = _num(value)
    if number is None:
        return default
    return f"{int(round(number)):,}"


def _fmt_num(value: Any, digits: int = 1, default: str = "—") -> str:
    number = _num(value)
    if number is None:
        return default
    return f"{number:,.{digits}f}"


def _pct(value: Any, digits: int = 1, default: str = "—") -> str:
    number = _num(value)
    if number is None:
        return default
    return f"{number * 100:.{digits}f}%"


def _share(part: float, whole: float, digits: int = 1, default: str = "—") -> str:
    if not whole or whole <= 0:
        return default
    return f"{part / whole * 100:.{digits}f}%"


def _bar(part: Any, whole: Any) -> float:
    p = _num(part) or 0.0
    w = _num(whole) or 0.0
    if w <= 0:
        return 0.0
    return max(0.0, min(100.0, p / w * 100.0))


def _as_date(value: Any) -> date | None:
    if isinstance(value, str):
        match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", value.strip())
        if match:
            try:
                return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                return None
    return None


def _date_label(value: Any, with_year: bool = False) -> str:
    parsed = _as_date(value)
    if parsed is None:
        return _text(value)
    if with_year:
        return f"{parsed.year} 年 {parsed.month} 月 {parsed.day} 日"
    return f"{parsed.month} 月 {parsed.day} 日"


def _month_key(value: Any) -> str | None:
    text = _text(value).strip()
    match = re.match(r"^(\d{4})-(\d{1,2})", text)
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if month < 1 or month > 12:
        return None
    return f"{year:04d}-{month:02d}"


def _month_label(key: str, with_year: bool = False) -> str:
    match = re.match(r"^(\d{4})-(\d{2})$", key)
    if not match:
        return key
    month = int(match.group(2))
    return f"{match.group(1)} 年 {month} 月" if with_year else f"{month} 月"


def _as_iso(value: Any) -> str:
    parsed = _as_date(value)
    return parsed.isoformat() if parsed else ""


def _reader_url(p: dict, **params: Any) -> str:
    reader = _dict(_dict(p.get("meta")).get("reader"))
    base = _text(reader.get("url")).strip()
    if not base:
        return ""
    clean = {key: _text(value) for key, value in params.items() if value is not None and _text(value) != ""}
    return base + ("?" + urlencode(clean) if clean else "")


def _sanitize(value: Any, depth: int = 0) -> Any:
    """Return a JSON-safe deep copy without dropping useful payload fields."""
    if depth > 64:
        return None
    if value is None or isinstance(value, str) or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _sanitize(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item, depth + 1) for item in value]
    try:
        return str(value)
    except Exception:  # noqa: BLE001 - defensive conversion for hand-edited payloads
        return None


def _json_for_script(value: Any) -> str:
    """Serialise payload for a JSON script element without HTML break-out."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return (
        text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _read_asset(path: Path, label: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"WeAnalyse 报告资源缺失（{label}）：{path}。请重新安装 weanalyse 或恢复该文件。"
        ) from exc


def _normalize_sections(sections: list[str] | tuple[str, ...] | set[str] | None) -> tuple[str, ...]:
    """Validate a section selection and return it in canonical report order."""
    if sections is None:
        return REPORT_SECTIONS
    if isinstance(sections, (str, bytes)) or not isinstance(sections, (list, tuple, set)):
        raise TypeError("sections 必须是章节名字符串的列表、元组或集合，不能接受单个字符串或其他类型。")
    non_strings = [item for item in sections if not isinstance(item, str)]
    if non_strings:
        raise TypeError(f"sections 中的章节名必须是字符串，收到非字符串值：{non_strings!r}。")
    unknown = sorted(set(sections).difference(REPORT_SECTIONS))
    if unknown:
        raise ValueError(
            f"未知报告章节：{', '.join(unknown)}。可选章节：{', '.join(REPORT_SECTIONS)}。"
        )
    if not sections:
        raise ValueError(f"sections 至少要选择一个章节。可选章节：{', '.join(REPORT_SECTIONS)}。")
    selected = set(sections)
    return tuple(section for section in REPORT_SECTIONS if section in selected)


# ---------------------------------------------------------------------------
# Derived helpers shared by several chapters
# ---------------------------------------------------------------------------


def _total_messages(p: dict) -> int:
    summary = _dict(p.get("summary"))
    total = _num(summary.get("total_messages"))
    if total is not None:
        return int(round(total))
    daily = _daily_rows(_dict(p.get("time")))
    return int(sum(int(_num(row.get("total")) or 0) for row in daily))


def _daily_rows(time: dict) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in _list(time.get("daily")):
        if not isinstance(item, dict):
            continue
        key = _as_iso(item.get("date"))
        if not key:
            continue
        rows[key] = {
            "date": key,
            "total": int(round(_num(item.get("total")) or 0)),
            "sent": int(round(_num(item.get("sent")) or 0)),
            "received": int(round(_num(item.get("received")) or 0)),
        }
    return [rows[key] for key in sorted(rows)]


def _hourly_rows(time: dict) -> list[dict]:
    raw = _list(time.get("hourly"))
    if not raw:
        return []
    by_hour: dict[int, dict] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        hour = _int(item.get("hour"), -1)
        if 0 <= hour <= 23:
            by_hour[hour] = {
                "hour": hour,
                "total": int(round(_num(item.get("total")) or 0)),
                "sent": int(round(_num(item.get("sent")) or 0)),
                "received": int(round(_num(item.get("received")) or 0)),
            }
    if not by_hour:
        return []
    return [by_hour.get(hour, {"hour": hour, "total": 0, "sent": 0, "received": 0}) for hour in range(24)]


def _weekday_rows(time: dict) -> list[dict]:
    raw = _list(time.get("weekday"))
    if not raw:
        return []
    labels = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    by_day: dict[int, dict] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        weekday = _int(item.get("weekday"), -1)
        if 0 <= weekday <= 6:
            label = _text(item.get("label")).strip() or labels[weekday]
            by_day[weekday] = {
                "weekday": weekday,
                "label": label,
                "total": int(round(_num(item.get("total")) or 0)),
                "sent": int(round(_num(item.get("sent")) or 0)),
                "received": int(round(_num(item.get("received")) or 0)),
            }
    if not by_day:
        return []
    return [
        by_day.get(day, {"weekday": day, "label": labels[day], "total": 0, "sent": 0, "received": 0})
        for day in range(7)
    ]


def _monthly_rows(p: dict) -> list[dict]:
    time = _dict(p.get("time"))
    raw = _list(time.get("monthly"))
    rows: dict[str, dict] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = _month_key(item.get("month"))
        if not key:
            continue
        rows[key] = {
            "month": key,
            "total": int(round(_num(item.get("total")) or 0)),
            "sent": int(round(_num(item.get("sent")) or 0)),
            "received": int(round(_num(item.get("received")) or 0)),
        }
    if not rows:
        for day in _daily_rows(time):
            key = day["date"][:7]
            target = rows.setdefault(key, {"month": key, "total": 0, "sent": 0, "received": 0})
            target["total"] += day["total"]
            target["sent"] += day["sent"]
            target["received"] += day["received"]
    return [rows[key] for key in sorted(rows)]


def _hour_weekday_matrix(time: dict) -> list[list[int]]:
    """Return a 7 (Mon..Sun) x 24 (hour) matrix, tolerating shape variants."""
    hw = time.get("hour_weekday")
    if not isinstance(hw, list) or not hw:
        return [[0] * 24 for _ in range(7)]

    def numeric(value: Any) -> bool:
        return not isinstance(value, (list, dict)) and _num(value) is not None

    # Canonical contract shape: hour_weekday[weekday][hour] -> number (7 x 24).
    if len(hw) == 7 and all(isinstance(row, list) and len(row) == 24 for row in hw):
        if all(numeric(cell) for row in hw for cell in row):
            return [[int(round(_num(hw[w][h]) or 0)) for h in range(24)] for w in range(7)]
    # Tolerated transpose: hour_weekday[hour][weekday] -> number (24 x 7).
    if len(hw) == 24 and all(isinstance(row, list) and len(row) == 7 for row in hw):
        if all(numeric(cell) for row in hw for cell in row):
            return [[int(round(_num(hw[h][w]) or 0)) for h in range(24)] for w in range(7)]

    # Tolerated flat triples (either [weekday, hour, total] or [hour, weekday, total]).
    matrix_a = [[0.0] * 24 for _ in range(7)]
    matrix_b = [[0.0] * 24 for _ in range(7)]
    for item in hw:
        if not isinstance(item, list) or len(item) < 3:
            continue
        first, second, value = _num(item[0]), _num(item[1]), _num(item[2])
        if first is None or second is None or value is None:
            continue
        fi, si = int(round(first)), int(round(second))
        if 0 <= fi <= 6 and 0 <= si <= 23:
            matrix_a[fi][si] += value
        if 0 <= fi <= 23 and 0 <= si <= 6:
            matrix_b[si][fi] += value

    hourly = _hourly_rows(time)
    weekday = _weekday_rows(time)
    wd_target = [row["total"] for row in weekday] if weekday else []
    hr_target = [row["total"] for row in hourly] if hourly else []

    def score(matrix: list[list[float]], row_targets: list[int], col_targets: list[int]) -> float:
        result = 0.0
        if row_targets:
            result += sum(abs(sum(matrix[w]) - row_targets[w]) for w in range(7))
        if col_targets:
            result += sum(abs(sum(matrix[w][h] for w in range(7)) - col_targets[h]) for h in range(24))
        return result

    if score(matrix_a, wd_target, hr_target) <= score(matrix_b, wd_target, hr_target):
        chosen = matrix_a
    else:
        chosen = matrix_b
    return [[int(round(chosen[w][h])) for h in range(24)] for w in range(7)]


def _streak_runs(daily: list[dict]) -> list[dict]:
    """Return consecutive active-day runs, longest first (ties: earlier start)."""
    active = sorted({row["date"] for row in daily if (_num(row.get("total")) or 0) > 0})
    runs: list[dict] = []
    if not active:
        return runs
    start = prev = active[0]
    prev_d = _as_date(prev)
    for value in active[1:]:
        current = _as_date(value)
        if current and prev_d and (current - prev_d).days == 1:
            prev, prev_d = value, current
            continue
        run_start, run_end = _as_date(start), _as_date(prev)
        runs.append(
            {"start": start, "end": prev, "days": (run_end - run_start).days + 1 if run_start and run_end else 1}
        )
        start = prev = value
        prev_d = current
    run_start, run_end = _as_date(start), _as_date(prev)
    runs.append({"start": start, "end": prev, "days": (run_end - run_start).days + 1 if run_start and run_end else 1})
    runs.sort(key=lambda item: (-item["days"], item["start"]))
    return runs


def _is_multi_year(p: dict) -> bool:
    meta = _dict(p.get("meta"))
    period = _dict(meta.get("period"))
    start = _text(period.get("start"))[:4]
    end = _text(period.get("end"))[:4]
    if start and end and start.isdigit() and end.isdigit():
        return start != end
    daily = _daily_rows(_dict(p.get("time")))
    if daily:
        return daily[0]["date"][:4] != daily[-1]["date"][:4]
    return False


def _is_year_scope(p: dict) -> bool:
    """True only for a complete calendar year."""
    period = _dict(_dict(p.get("meta")).get("period"))
    start, end = _as_date(period.get("start")), _as_date(period.get("end"))
    return bool(
        start and end and start.year == end.year
        and start.month == 1 and start.day == 1 and end.month == 12 and end.day == 31
    )


def _generated_local_date(meta: dict) -> date | None:
    raw = _text(meta.get("generated_at")).strip()
    if not raw:
        return None
    try:
        generated = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if generated.tzinfo is None:
        return generated.date()
    try:
        tz = get_zoneinfo(_text(meta.get("timezone")).strip() or "Asia/Shanghai")
    except ValueError:
        return None
    return generated.astimezone(tz).date()


def _is_ytd_scope(p: dict) -> bool:
    """True when a Jan 1 window ends on the report's local generation date."""
    meta = _dict(p.get("meta"))
    period = _dict(meta.get("period"))
    start, end = _as_date(period.get("start")), _as_date(period.get("end"))
    return bool(
        start and end and start.year == end.year and start.month == 1 and start.day == 1
        and not _is_year_scope(p) and _generated_local_date(meta) == end
    )


def _is_annual_scope(p: dict) -> bool:
    return _is_year_scope(p) or _is_ytd_scope(p)


def _scope_label(p: dict, annual: str = "全年", scoped: str = "统计期") -> str:
    return annual if _is_year_scope(p) else scoped


def _range_label(start: str, end: str, with_year: bool = False) -> str:
    if start == end:
        return _date_label(start, with_year)
    return f"{_date_label(start, with_year)} – {_date_label(end, with_year)}"


def _period_label(p: dict) -> str:
    meta = _dict(p.get("meta"))
    period = _dict(meta.get("period"))
    label = _text(period.get("label")).strip()
    if label:
        return label
    start, end = _text(period.get("start")), _text(period.get("end"))
    start_d, end_d = _as_date(start), _as_date(end)
    if start_d and end_d:
        if start_d.year == end_d.year:
            return f"{start_d.year} 年"
        return f"{start_d.year} 年 – {end_d.year} 年"
    return "数据档案"


def _year_token(p: dict) -> str:
    label = _period_label(p)
    match = re.search(r"(\d{4})", label)
    if match:
        return match.group(1)
    start = _text(_dict(_dict(p.get("meta")).get("period")).get("start"))
    match = re.match(r"(\d{4})", start)
    return match.group(1) if match else ""


# ---------------------------------------------------------------------------
# Navigation / footer
# ---------------------------------------------------------------------------


def _nav_html(p: dict, sections: tuple[str, ...] | None = None) -> str:
    selected = REPORT_SECTIONS if sections is None else sections
    links: list[tuple[str, str]] = []
    if "highlights" in selected and _clean_highlights(p):
        links.append(("#highlights", REPORT_SECTION_LABELS["highlights"]))
    links.extend(
        (f"#{section}", REPORT_SECTION_LABELS[section])
        for section in REPORT_SECTIONS[2:]
        if section in selected
    )
    return "".join(f'<a class="nav__link" href="{href}">{label}</a>' for href, label in links)


def _footer_html(p: dict, sections: tuple[str, ...] | None = None) -> str:
    selected = REPORT_SECTIONS if sections is None else sections
    meta = _dict(p.get("meta"))
    generator = _text(meta.get("generator")).strip() or f"WeAnalyse {__version__}"
    generated_at = _text(meta.get("generated_at")).strip()
    meta_line = _esc(generator)
    if generated_at:
        meta_line += " · 生成于 " + _esc(generated_at)
    back_label = "回到封面 ↑" if "cover" in selected else "回到顶部 ↑"
    return f"""
<footer class="site-footer" role="contentinfo">
  <div class="wrap site-footer__inner">
    <div class="site-footer__brand">
      <span class="brand-mark brand-mark--small" aria-hidden="true">W</span>
      <div>
        <p class="site-footer__name">WeAnalyse <span>2.0</span></p>
        <p class="site-footer__tag">时光档案 · 数据特刊</p>
      </div>
    </div>
    <p class="site-footer__note">本地生成 · 无网络请求 · 无遥测 · 不包含情绪或人格推断</p>
    <p class="site-footer__meta">{meta_line} · <a class="site-footer__top" href="#top">{back_label}</a></p>
  </div>
</footer>
"""


# ---------------------------------------------------------------------------
# Cover / highlighted moments
# ---------------------------------------------------------------------------


def _summary_sentence(p: dict) -> str:
    summary = _dict(p.get("summary"))
    total = _num(summary.get("total_messages")) or 0.0
    annual = _is_annual_scope(p)
    if total <= 0:
        return "当前没有可统计的消息，请调整筛选条件或选择其他数据源。"
    scope = "这一年的记录" if annual else "这段记录"
    conversations = _num(summary.get("conversations"))
    active = _num(summary.get("active_days"))
    if conversations is not None and conversations > 0:
        line = f"{scope}包含 {_fmt_int(conversations)} 个会话、{_fmt_int(total)} 条非系统消息"
    else:
        line = f"{scope}包含 {_fmt_int(total)} 条非系统消息"
    if active is not None and active > 0:
        line += f"，其中 {_fmt_int(active)} 天有消息往来"
    contacts = [item for item in _list(_dict(p.get("relations")).get("top_contacts")) if isinstance(item, dict)]
    if contacts and _text(contacts[0].get("name")).strip():
        line += f"；消息最多的联系人是{_text(contacts[0].get('name')).strip()}"
    peak = _dict(summary.get("peak_day"))
    if _as_date(peak.get("date")):
        line += f"，消息最多的一天是 {_date_label(peak.get('date'), _is_multi_year(p))}"
    return line + "。"


def _decorated_title(title: str) -> str:
    chunks: list[str] = []
    for part in re.split(r"(\d+)", title):
        if not part:
            continue
        if part.isdigit():
            chunks.append('<span class="cover__num">' + _esc(part) + "</span>")
        else:
            chunks.append(_esc(part))
    return "".join(chunks) or "我的微信数据报告"


def _cover_stat_html(no: int, label: str, value: str, unit: str, note: str, text_value: bool = False) -> str:
    unit_html = f'<span class="cover-stat__unit">{_esc(unit)}</span>' if unit else ""
    cls = "cover-stat__value cover-stat__value--text" if text_value else "cover-stat__value"
    return (
        '<div class="cover-stat" role="listitem">'
        f'<span class="cover-stat__no" aria-hidden="true">{no:02d}</span>'
        f'<p class="cover-stat__label">{_esc(label)}</p>'
        f'<p class="{cls}">{_esc(value)}{unit_html}</p>'
        f'<p class="cover-stat__note">{_esc(note)}</p>'
        "</div>"
    )


def _cover_figures(p: dict) -> str:
    summary = _dict(p.get("summary"))
    relations = _dict(p.get("relations"))
    time = _dict(p.get("time"))
    total = _num(summary.get("total_messages")) or 0.0
    days = _num(summary.get("days")) or 0.0
    active = _num(summary.get("active_days")) or 0.0
    hourly = _hourly_rows(time)
    figures: list[str] = []

    if total > 0:
        figures.append(
            _cover_stat_html(
                1,
                "总消息",
                _fmt_int(total),
                "条",
                f"覆盖 {_fmt_int(days)} 天 · 日均 {_fmt_num(summary.get('avg_per_day'))} 条"
                if days
                else f"日均 {_fmt_num(summary.get('avg_per_day'))} 条",
            )
        )
    else:
        figures.append(_cover_stat_html(1, "总消息", "0", "条", "这份数据里还没有消息"))

    figures.append(
        _cover_stat_html(
            2,
            "活跃天数",
            _fmt_int(active),
            "天",
            f"占 {_pct(summary.get('active_days_ratio'))} · 共 {_fmt_int(days)} 天" if days else "有消息往来的自然日",
        )
    )

    contacts = [item for item in _list(relations.get("top_contacts")) if isinstance(item, dict)]
    top_contact = contacts[0] if contacts else None
    if top_contact and _text(top_contact.get("name")).strip():
        figures.append(
            _cover_stat_html(
                3,
                "最常聊天",
                _text(top_contact.get("name")).strip(),
                "",
                f"{_fmt_int(top_contact.get('messages'))} 条 · 占 {_pct(top_contact.get('share'))}"
                if _num(top_contact.get("share")) is not None
                else f"{_fmt_int(top_contact.get('messages'))} 条",
                text_value=True,
            )
        )
    else:
        figures.append(
            _cover_stat_html(
                3,
                "会话",
                _fmt_int(summary.get("conversations")),
                "个",
                f"{_fmt_int(summary.get('friends'))} 位好友 · {_fmt_int(summary.get('groups'))} 个群聊",
            )
        )

    busiest = _num(summary.get("busiest_hour"))
    if busiest is not None and 0 <= int(round(busiest)) <= 23:
        hour = int(round(busiest))
        row = next((item for item in hourly if item["hour"] == hour), None)
        if row and row["total"] > 0 and total > 0:
            note = f"{_fmt_int(row['total'])} 条 · 占 {_pct(row['total'] / total)}"
        else:
            note = f"{_scope_label(p)}最活跃的一小时"
        figures.append(_cover_stat_html(4, "消息最多时段", f"{hour:02d}:00", "", note))
    else:
        late = _num(summary.get("late_night_messages"))
        figures.append(
            _cover_stat_html(
                4,
                "深夜消息",
                _fmt_int(late),
                "条",
                f"占 {_pct(summary.get('late_night_ratio'))} · 00:00–05:59",
            )
        )
    return "".join(figures)


def _cover_html(p: dict, sections: tuple[str, ...] | None = None) -> str:
    selected = REPORT_SECTIONS if sections is None else sections
    meta = _dict(p.get("meta"))
    period = _dict(meta.get("period"))
    summary = _dict(p.get("summary"))
    title = _text(meta.get("title")).strip() or "我的微信数据报告"
    label = _period_label(p)
    start = _as_iso(period.get("start"))
    end = _as_iso(period.get("end"))
    days = _int(period.get("days")) or _int(summary.get("days"))
    year = _year_token(p)
    annual_scope = _is_annual_scope(p)
    edition = "年度" if annual_scope else "数据"
    ghost = year or "档案"
    anon = meta.get("anonymized") is True
    meta_parts: list[str] = [f'<span class="cover__badge">{_esc(label)}</span>']
    if start and end:
        meta_parts.append(
            f'<span class="cover__date">{_esc(start)} <span aria-hidden="true">—</span> {_esc(end)}</span>'
        )
    if days:
        meta_parts.append(f'<span class="cover__date">共 {_fmt_int(days)} 天</span>')
    meta_parts.append('<span class="cover__date cover__date--offline">本地生成 · 无网络请求</span>')
    if anon:
        meta_parts.append('<span class="cover__badge cover__badge--anon">匿名化视图</span>')

    next_section = next(
        (
            section
            for section in REPORT_SECTIONS[1:]
            if section in selected and (section != "highlights" or _clean_highlights(p))
        ),
        None,
    )
    cover_scroll = (
        f'<a class="cover__scroll" href="#{next_section}">翻开{"这一年" if annual_scope else "这段记录"} <span aria-hidden="true">↓</span></a>'
        if next_section
        else ""
    )

    return f"""
<section class="cover" id="cover" aria-labelledby="cover-title">
  <div class="wrap cover__wrap">
    <div class="cover__mast">
      <span class="cover__mast-left"><span class="cover__mast-mark" aria-hidden="true">✦</span>WEANALYSE · {_esc(edition)}特刊</span>
      <span class="cover__mast-rule" aria-hidden="true"></span>
      <span class="cover__mast-right">{_esc(label)} · VOL. 01</span>
    </div>
    <div class="cover__grid">
      <div class="cover__copy">
        <p class="cover__kicker"><span class="kicker-mark" aria-hidden="true"></span>{_esc(edition)}微信数据档案</p>
        <h1 class="cover__title" id="cover-title">{_decorated_title(title)}</h1>
        <p class="cover__deck">{_esc(_summary_sentence(p))}</p>
        <div class="cover__meta">{"".join(meta_parts)}</div>
      </div>
      <div class="cover__art" aria-hidden="true">
        <span class="cover__ghost">{_esc(ghost)}</span>
        <div class="cover__ring" id="year-ring" role="img" aria-label="年轮图：按月呈现消息量">
          <div class="cover__ring-fallback"><span>WE</span><small>{_esc(edition)}档案</small></div>
        </div>
        <div class="cover__seal"><span>{_esc(edition)}</span><span>档案</span><small>WEANALYSE</small></div>
        <p class="cover__ring-caption">年轮 · 每月消息量</p>
      </div>
    </div>
    <div class="cover__figures" role="list" aria-label="关键数字">{_cover_figures(p)}</div>
    <div class="cover__foot">
      {cover_scroll}
      <span class="cover__foot-note">本地生成 · 可离线阅读与打印</span>
    </div>
  </div>
</section>
"""


def _clean_highlights(p: dict) -> list[dict]:
    result: list[dict] = []
    for item in _list(p.get("highlights"))[:24]:
        if not isinstance(item, dict):
            continue
        has_text = any(_text(item.get(key)).strip() for key in ("kicker", "title", "value", "body"))
        if has_text:
            result.append(item)
    return result


def _highlights_html(p: dict) -> str:
    highlights = _clean_highlights(p)
    total = _total_messages(p)
    if not highlights:
        return """
<section class="highlights" id="highlights" aria-labelledby="highlights-title" hidden>
  <div class="wrap"><h2 id="highlights-title" class="sr-only">高光时刻</h2></div>
</section>
"""
    count = len(highlights)
    editorial = count >= 5
    cards: list[str] = []
    for index, item in enumerate(highlights):
        tone = _text(item.get("tone")).strip().lower()
        if tone not in _TONES:
            tone = "ink"
        modifier = ""
        if editorial and index == 0:
            modifier = " highlight--feature"
        elif editorial and index == count - 1:
            modifier = " highlight--wide"
        kicker = _text(item.get("kicker")).strip()
        title = _text(item.get("title")).strip()
        value = _text(item.get("value")).strip()
        body = _text(item.get("body")).strip()
        parts = [f'<article class="highlight highlight--{tone}{modifier}">']
        parts.append('<header class="highlight__top">')
        parts.append(f'<span class="highlight__index" aria-hidden="true">{index + 1:02d}</span>')
        if kicker:
            parts.append(f'<p class="highlight__kicker">{_esc(kicker)}</p>')
        parts.append("</header>")
        if title:
            parts.append(f'<h3 class="highlight__title">{_esc(title)}</h3>')
        if value:
            parts.append(f'<p class="highlight__value">{_esc(value)}</p>')
        if body:
            parts.append(f'<p class="highlight__text">{_esc(body)}</p>')
        parts.append("</article>")
        cards.append("".join(parts))
    grid_class = "highlights__grid highlights__grid--editorial" if editorial else "highlights__grid"
    if count == 7:
        grid_class += " highlights__grid--seven"
    return f"""
<section class="highlights" id="highlights" aria-labelledby="highlights-title">
  <div class="wrap">
    <header class="highlights__head">
      <p class="eyebrow"><span class="eyebrow__line" aria-hidden="true"></span>卷首 · HIGHLIGHTS</p>
      <div class="highlights__headrow">
        <h2 class="highlights__title" id="highlights-title">统计高光</h2>
        <p class="highlights__lede">以下 {count} 项统计来自所选时间范围内的 {_fmt_int(total)} 条非系统消息。</p>
      </div>
    </header>
    <div class="{grid_class}">{"".join(cards)}</div>
  </div>
</section>
"""


# ---------------------------------------------------------------------------
# Chapter 01 — overview
# ---------------------------------------------------------------------------


def _chapter_head(slug: str, number: str, en: str, zh: str, title: str, lede_html: str) -> str:
    return f"""
    <header class="chapter__head">
      <div class="chapter__no" aria-hidden="true">{number}</div>
      <div class="chapter__heading">
        <p class="chapter__kicker">{en} <span aria-hidden="true">/</span> {zh}</p>
        <h2 class="chapter__title" id="{slug}-title">{title}</h2>
        <p class="chapter__lede">{lede_html}</p>
      </div>
    </header>
"""


def _ratio_value(summary: dict, ratio_key: str, part_key: str, total: float) -> float | None:
    value = _num(summary.get(ratio_key))
    if value is not None:
        return value
    part = _num(summary.get(part_key))
    if part is not None and total > 0:
        return part / total
    return None


def _kpi_html(
    index: int,
    label: str,
    value: str,
    unit: str,
    note: str,
    tone: str = "ink",
    meter: float | None = None,
    lead: bool = False,
) -> str:
    classes = f"kpi kpi--{tone}" + (" kpi--lead" if lead else "")
    meter_html = ""
    if meter is not None:
        safe = max(0.0, min(100.0, meter))
        meter_html = f'<span class="kpi__meter" aria-hidden="true"><i style="width:{safe:.2f}%"></i></span>'
    unit_html = f'<span class="kpi__unit">{_esc(unit)}</span>' if unit else ""
    return (
        f'<article class="{classes}">'
        f'<span class="kpi__no" aria-hidden="true">{index:02d}</span>'
        f'<p class="kpi__label">{_esc(label)}</p>'
        f'<p class="kpi__value">{_esc(value)}{unit_html}</p>'
        f"{meter_html}"
        f'<p class="kpi__note">{_esc(note)}</p>'
        "</article>"
    )


def _overview_lede(p: dict) -> str:
    summary = _dict(p.get("summary"))
    meta = _dict(p.get("meta"))
    period = _dict(meta.get("period"))
    total = _num(summary.get("total_messages")) or 0.0
    if total <= 0:
        return "这份数据里还没有可汇总的消息。"
    start, end = _as_iso(period.get("start")), _as_iso(period.get("end"))
    days = _num(summary.get("days")) or _num(period.get("days"))
    bits: list[str] = []
    if start and end:
        bits.append(f"从 {_date_label(start, True)} 到 {_date_label(end, True)}")
    if days:
        bits.append(f"覆盖 {_fmt_int(days)} 天")
    bits.append(f"共留下 {_fmt_int(total)} 条非系统消息")
    lede = "，".join(bits) + "。"
    conversations = _num(summary.get("conversations"))
    if conversations:
        lede += f"它们分布在 {_fmt_int(conversations)} 个会话里："
        kinds: list[str] = []
        if (_num(summary.get("friends")) or 0) > 0:
            kinds.append(f"{_fmt_int(summary.get('friends'))} 位好友")
        if (_num(summary.get("groups")) or 0) > 0:
            kinds.append(f"{_fmt_int(summary.get('groups'))} 个群聊")
        if (_num(summary.get("official")) or 0) > 0:
            kinds.append(f"{_fmt_int(summary.get('official'))} 个公众号")
        lede += "、".join(kinds) + "。" if kinds else "。"
    lede += "先看几个最直接的数字。"
    return lede


def _monthly_figure_html(p: dict) -> str:
    monthly = _monthly_rows(p)
    if not monthly:
        return '<p class="empty-note">暂无月度数据，无法绘制月度趋势。</p>'
    multi = _is_multi_year(p)
    total = sum(row["total"] for row in monthly)
    top = max(monthly, key=lambda row: row["total"])
    low = min(monthly, key=lambda row: row["total"])
    average = total / len(monthly) if monthly else 0
    caption = (
        f"月均 {_fmt_num(average)} 条；最高是 {_month_label(top['month'], multi)}（{_fmt_int(top['total'])} 条），"
        f"最低是 {_month_label(low['month'], multi)}（{_fmt_int(low['total'])} 条）。"
    )
    return f"""
    <figure class="figure figure--monthly" id="monthly-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">MONTHLY RHYTHM</p>
          <h3 class="figure__title" id="monthly-title">逐月读{"这一年" if _is_annual_scope(p) else "这段记录"}</h3>
          <p class="figure__lede">柱形是发出与收到，金线是当月总量；拖动下方滑杆或滚动缩放，查看任意时段。</p>
        </div>
        <p class="figure__hint" aria-hidden="true">拖动滑杆 · 查看任意时段</p>
      </header>
      <div class="chart chart--monthly" id="chart-monthly" role="img" aria-label="月度消息趋势：按月展示发出、收到与总量"></div>
      <p class="empty-note" id="empty-monthly" hidden>暂无月度数据。</p>
      <figcaption class="figure__caption">{_esc(caption)}</figcaption>
    </figure>
"""


def _yearly_html(p: dict) -> str:
    rows = [item for item in _list(_dict(p.get("time")).get("yearly")) if isinstance(item, dict)]
    if len(rows) < 2:
        return ""
    body = []
    for row in rows:
        body.append(
            "<tr>"
            f"<th scope=\"row\">{_esc(row.get('year'))}</th>"
            f"<td>{_fmt_int(row.get('total'))}</td><td>{_fmt_int(row.get('sent'))}</td>"
            f"<td>{_fmt_int(row.get('received'))}</td><td>{_fmt_int(row.get('active_days'))}</td>"
            f"<td>{_fmt_int(row.get('sent_active_days'))}</td>"
            f"<td>{_fmt_int(row.get('late_night_messages'))}</td><td>{_fmt_int(row.get('late_night_sent'))}</td>"
            "</tr>"
        )
    return f"""
    <figure class="figure figure--yearly" id="yearly-figure">
      <header class="figure__head"><div class="figure__heading">
        <p class="figure__kicker">YEAR BY YEAR</p><h3 class="figure__title">逐年对照</h3>
        <p class="figure__lede">首尾年份可能不是完整自然年；活跃日包含收到，本人发言日只计算 is_self=True。</p>
      </div></header>
      <div class="data-table-wrap"><table class="data-table">
        <thead><tr><th>年份</th><th>总消息</th><th>发出</th><th>收到</th><th>活跃日</th><th>本人发言日</th><th>深夜</th><th>深夜发出</th></tr></thead>
        <tbody>{''.join(body)}</tbody>
      </table></div>
    </figure>"""


def _overview_html(p: dict) -> str:
    summary = _dict(p.get("summary"))
    period = _dict(_dict(p.get("meta")).get("period"))
    total = _num(summary.get("total_messages")) or 0.0
    days = _num(summary.get("days")) or _num(period.get("days")) or 0.0
    active = _num(summary.get("active_days")) or 0.0
    sent = _num(summary.get("sent")) or 0.0
    received = _num(summary.get("received")) or 0.0
    system = _num(summary.get("system_messages")) or 0.0
    unknown = _num(summary.get("unknown_direction")) or 0.0
    text_count = _num(summary.get("text_messages"))
    chars = _num(summary.get("total_text_chars"))
    media = _num(summary.get("media_messages"))
    late = _num(summary.get("late_night_messages"))

    sent_ratio = _ratio_value(summary, "sent_ratio", "sent", total) or 0.0
    received_ratio = received / total if total else 0.0
    active_ratio = _ratio_value(summary, "active_days_ratio", "active_days", days or 1) or 0.0
    media_ratio = _ratio_value(summary, "media_ratio", "media_messages", total) or 0.0
    late_ratio = _ratio_value(summary, "late_night_ratio", "late_night_messages", total) or 0.0
    avg_day = _num(summary.get("avg_per_day"))
    if avg_day is None and days:
        avg_day = total / days
    avg_active = _num(summary.get("avg_per_active_day"))
    if avg_active is None and active:
        avg_active = total / active
    avg_len = _num(summary.get("avg_text_length"))

    cards: list[str] = []
    cards.append(
        _kpi_html(
            1,
            "总消息",
            _fmt_int(total),
            "条",
            f"另有 {_fmt_int(system)} 条系统消息未计入" if system else "只统计非系统消息",
            tone="ink",
            lead=True,
        )
    )
    cards.append(
        _kpi_html(
            2,
            "发出",
            _fmt_int(sent),
            "条",
            f"占全部消息的 {_pct(sent_ratio)}",
            tone="coral",
            meter=sent_ratio * 100,
        )
    )
    cards.append(
        _kpi_html(
            3,
            "收到",
            _fmt_int(received),
            "条",
            f"占全部消息的 {_pct(received_ratio)}",
            tone="jade",
            meter=received_ratio * 100,
        )
    )
    cards.append(
        _kpi_html(
            4,
            "活跃天数",
            _fmt_int(active),
            "天",
            (f"共 {_fmt_int(days)} 天 · 本人发言 {_fmt_int(summary.get('sent_active_days'))} 天"
             if days and _num(summary.get("sent_active_days")) is not None else
             (f"占 {_pct(active_ratio)} · 共 {_fmt_int(days)} 天" if days else f"占 {_pct(active_ratio)}")),
            tone="gold",
        )
    )
    cards.append(
        _kpi_html(
            5,
            "日均消息",
            _fmt_num(avg_day),
            "条",
            f"活跃日均 {_fmt_num(avg_active)} 条",
            tone="sky",
        )
    )
    cards.append(
        _kpi_html(
            6,
            "文字字数",
            _fmt_int(chars),
            "字",
            f"平均每条 {_fmt_num(avg_len)} 字"
            + (f" · {_fmt_int(text_count)} 条文字" if text_count is not None else ""),
            tone="ink",
        )
    )
    cards.append(
        _kpi_html(
            7,
            "深夜消息",
            _fmt_int(late),
            "条",
            f"{_pct(late_ratio)} · 00:00–05:59",
            tone="sky",
            meter=late_ratio * 100,
        )
    )
    cards.append(
        _kpi_html(
            8,
            "非文字消息",
            _fmt_int(media),
            "条",
            f"{_pct(media_ratio)} · 含链接、转账等",
            tone="gold",
            meter=media_ratio * 100,
        )
    )

    unknown_note = ""
    if unknown > 0:
        unknown_note = (
            f'<p class="kpi-footnote">有 {_fmt_int(unknown)} 条消息无法判断收发方向，'
            "已计入总数，但未计入发出或收到。</p>"
        )

    return f"""
<section class="chapter chapter--overview" id="overview" aria-labelledby="overview-title">
  <div class="wrap">
    {_chapter_head("overview", "01", "OVERVIEW", "总览", f"数字里的{'这一年' if _is_annual_scope(p) else '这段记录'}", _overview_lede(p))}
    <div class="kpi-grid" role="list" aria-label="总览关键数字">{"".join(cards)}</div>
    {unknown_note}
    {_monthly_figure_html(p)}
    {_yearly_html(p)}
  </div>
</section>
"""


# ---------------------------------------------------------------------------
# Chapter 02 — time
# ---------------------------------------------------------------------------


def _hour_range(hour: int) -> str:
    return f"{hour:02d}:00–{(hour + 1) % 24:02d}:00" if hour < 23 else "23:00–24:00"


def _time_lede(p: dict) -> str:
    summary = _dict(p.get("summary"))
    time = _dict(p.get("time"))
    hourly = _hourly_rows(time)
    days = _num(summary.get("days")) or 0.0
    active = _num(summary.get("active_days")) or 0.0
    late = _num(summary.get("late_night_messages"))
    if late is None and hourly:
        late = sum(row["total"] for row in hourly[:6])
    late_sent = _num(summary.get("late_night_sent"))
    late_received = _num(summary.get("late_night_received"))
    late_unknown = _num(summary.get("late_night_unknown"))
    if late_sent is None and hourly:
        late_sent = sum(row["sent"] for row in hourly[:6])
    if late_received is None and hourly:
        late_received = sum(row["received"] for row in hourly[:6])
    if late_unknown is None and hourly and late is not None:
        late_unknown = late - late_sent - late_received
    bits: list[str] = []
    if days:
        bits.append(f"{_fmt_int(days)} 天里，有 {_fmt_int(active)} 天留下了消息")
    if late is not None and late > 0:
        direction = f"发出 {_fmt_int(late_sent)} · 收到 {_fmt_int(late_received)}"
        if late_unknown:
            direction += f" · 方向未知 {_fmt_int(late_unknown)}"
        bits.append(f"00:00–05:59 共 {_fmt_int(late)} 条（{direction}）")
    if not bits:
        return "这里按自然日、星期和小时展示全部保留会话的消息节奏。"
    return "；".join(bits) + "。深夜统计含所有保留会话的收发，不等于本人发言。"


def _time_facts_html(p: dict) -> str:
    summary = _dict(p.get("summary"))
    time = _dict(p.get("time"))
    daily = _daily_rows(time)
    hourly = _hourly_rows(time)
    multi = _is_multi_year(p)
    total = _total_messages(p)
    facts: list[str] = []

    runs = _streak_runs(daily)
    longest = _dict(summary.get("longest_streak"))
    streak_days = _int(longest.get("days"), 0)
    streak_start = _as_iso(longest.get("start"))
    streak_end = _as_iso(longest.get("end"))
    if not streak_days and runs:
        streak_days = int(runs[0]["days"])
        streak_start, streak_end = runs[0]["start"], runs[0]["end"]
    if streak_days > 0:
        streak_items = runs[:3] if runs else [{"start": streak_start, "end": streak_end, "days": streak_days}]
        list_html = "".join(
            f'<li class="streak-list__item"><span class="streak-list__no" aria-hidden="true">{index + 1:02d}</span>'
            f'<span class="streak-list__range">{_esc(_range_label(item["start"], item["end"], multi))}</span>'
            f'<span class="streak-list__days">{_fmt_int(item["days"])} 天</span></li>'
            for index, item in enumerate(streak_items)
        )
        sent_active = _num(summary.get("sent_active_days"))
        active_note = (f"本人主动发言 {_fmt_int(sent_active)} 天；连续活跃按全部收发计算。"
                       if sent_active is not None else "连续活跃按全部收发计算。")
        facts.append(f"""
      <article class="time-fact time-fact--streak">
        <p class="time-fact__kicker">LONGEST STREAK</p>
        <p class="time-fact__label">最长连续活跃</p>
        <p class="time-fact__value"><strong>{_fmt_int(streak_days)}</strong><span>天</span></p>
        <p class="time-fact__sub">{_esc(_range_label(streak_start, streak_end, multi))}</p>
        <ol class="streak-list" aria-label="连续活跃前三名">{list_html}</ol>
        <p class="time-fact__note">{_esc(active_note)}</p>
      </article>""")

    busiest = _int(summary.get("busiest_hour"), -1)
    if hourly:
        if not (0 <= busiest <= 23):
            busiest = max(hourly, key=lambda row: row["total"])["hour"]
        hour_row = next((row for row in hourly if row["hour"] == busiest), None)
        if hour_row and hour_row["total"] > 0:
            share = hour_row["total"] / total if total else 0.0
            peak_note = f"{_fmt_int(hour_row['total'])} 条 · 占 {_pct(share)}"
            facts.append(f"""
      <article class="time-fact time-fact--hour">
        <p class="time-fact__kicker">BUSIEST HOUR</p>
        <p class="time-fact__label">消息最多时段</p>
        <p class="time-fact__value time-fact__value--time"><strong>{busiest:02d}:00</strong><span>– {busiest + 1:02d}:00</span></p>
        <p class="time-fact__sub">{_esc(peak_note)}</p>
        <p class="time-fact__note">全部保留会话在这个钟点的消息最集中，包含发出与收到。</p>
      </article>""")

    late = _num(summary.get("late_night_messages"))
    if late is None and hourly:
        late = sum(row["total"] for row in hourly[:6])
    late_ratio = _num(summary.get("late_night_ratio"))
    if late_ratio is None and total and late is not None:
        late_ratio = late / total
    if late is not None:
        late_sent = _num(summary.get("late_night_sent"))
        late_received = _num(summary.get("late_night_received"))
        late_unknown = _num(summary.get("late_night_unknown"))
        if late_sent is None:
            late_sent = sum(row["sent"] for row in hourly[:6])
        if late_received is None:
            late_received = sum(row["received"] for row in hourly[:6])
        if late_unknown is None:
            late_unknown = late - late_sent - late_received
        direction_note = f"发出 {_fmt_int(late_sent)} · 收到 {_fmt_int(late_received)}"
        if late_unknown:
            direction_note += f" · 方向未知 {_fmt_int(late_unknown)}"
        direction_note += "；含所有保留会话。"
        facts.append(f"""
      <article class="time-fact time-fact--night">
        <p class="time-fact__kicker">AFTER HOURS</p>
        <p class="time-fact__label">深夜消息</p>
        <p class="time-fact__value"><strong>{_fmt_int(late)}</strong><span>条</span></p>
        <p class="time-fact__sub">00:00–05:59 · 占 {_pct(late_ratio)}</p>
        <p class="time-fact__note">{_esc(direction_note)}</p>
      </article>""")

    if not facts:
        return '<p class="empty-note">暂无时间分布数据。</p>'
    return f'<div class="time-facts" aria-label="时间档案速写">{"".join(facts)}</div>'


def _calendar_html(p: dict) -> str:
    time = _dict(p.get("time"))
    daily = _daily_rows(time)
    if not daily:
        return '<p class="empty-note">暂无逐日数据，无法绘制日历热力图。</p>'
    period = _dict(_dict(p.get("meta")).get("period"))
    start, end = _as_date(period.get("start")), _as_date(period.get("end"))
    if not start or not end or start > end:
        start, end = _as_date(daily[0]["date"]), _as_date(daily[-1]["date"])
    if not start or not end:
        return '<p class="empty-note">暂无有效逐日数据，无法绘制日历热力图。</p>'
    start_iso, end_iso = start.isoformat(), end.isoformat()
    in_range = [row for row in daily if start_iso <= row["date"] <= end_iso]
    positives = [row for row in in_range if row["total"] > 0]
    active = len(positives)
    peak = (
        max(positives, key=lambda row: (row["total"], -int(row["date"].replace("-", ""))))
        if positives else None
    )
    range_text = f"{_date_label(start_iso, True)} 至 {_date_label(end_iso, True)}"
    summary = f"完整统计窗口（{range_text}）有 {_fmt_int(active)} 个活跃日"
    if peak:
        summary += f"；全时段最多的是 {_date_label(peak['date'], True)}（{_fmt_int(peak['total'])} 条）"
    summary += "。"
    multi_year = start.year != end.year
    caption = summary + (f"按年切换可查看完整起止范围内的每一天；当前为 {end.year} 年。" if multi_year else "")
    aria = f"日历热力图：{summary}当前显示 {end.year} 年。悬停格子可查看当天详情。"
    year_options = "".join(
        f'<option value="{year}"{" selected" if year == end.year else ""}>{year} 年</option>'
        for year in range(start.year, end.year + 1)
    )
    return f"""
    <figure class="figure figure--calendar" id="calendar-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">EVERY DAY IN SQUARES</p>
          <h3 class="figure__title" id="calendar-title">日历热力图</h3>
          <p class="figure__lede">颜色表示每日消息量；按年切换可查看完整时间范围，悬停格子可查看当天的发出、收到与总消息数。</p>
        </div>
        <div class="cal-legend" aria-hidden="true">
          <span>少</span><i class="cal-legend__ramp"></i><span>多</span>
        </div>
      </header>
      <div class="calendar-controls no-print" id="calendar-controls" role="group" aria-label="日历年份切换">
        <button class="calendar-nav" id="calendar-prev" type="button" aria-label="查看上一年"><span aria-hidden="true">←</span> 上一年</button>
        <label class="calendar-year-control" for="calendar-year"><span>按年查看</span>
          <select id="calendar-year" aria-label="选择日历年份">{year_options}</select>
        </label>
        <button class="calendar-nav" id="calendar-next" type="button" aria-label="查看下一年">下一年 <span aria-hidden="true">→</span></button>
      </div>
      <p class="calendar-view" id="calendar-view" aria-live="polite">{end.year} 年 · {_esc(range_text)}</p>
      <div class="calendar-scroll" id="calendar-scroll">
        <div class="calendar" id="calendar" role="img" aria-label="{_esc(aria)}"></div>
      </div>
      <p class="calendar-hint" id="calendar-hint" hidden>← 左右滑动，查看完整一年 →</p>
      <figcaption class="figure__caption">{_esc(caption)}</figcaption>
    </figure>
"""


def _heatmap_html(p: dict) -> str:
    time = _dict(p.get("time"))
    matrix = _hour_weekday_matrix(time)
    has_data = any(cell > 0 for row in matrix for cell in row)
    if not has_data:
        return '<p class="empty-note">暂无星期 × 小时数据。</p>'
    weekday = _weekday_rows(time)
    labels = [row["label"] for row in weekday] if weekday else ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    peak_value = -1
    peak_w = peak_h = 0
    for w in range(7):
        for h in range(24):
            if matrix[w][h] > peak_value:
                peak_value, peak_w, peak_h = matrix[w][h], w, h
    peak_label = labels[peak_w] if peak_w < len(labels) else "周?"
    caption = (
        f"最密集的一格是 {peak_label} {_hour_range(peak_h)}，共 {_fmt_int(peak_value)} 条消息。"
        "横轴为本地小时，纵轴为周一至周日。"
    )
    aria = f"星期与小时热力图：最密集的时段是{peak_label} {_hour_range(peak_h)}，{_fmt_int(peak_value)} 条消息。"
    return f"""
    <figure class="figure figure--heatmap" id="heatmap-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">THE WEEK, HOUR BY HOUR</p>
          <h3 class="figure__title" id="heatmap-title">星期 × 小时热力图</h3>
          <p class="figure__lede">横轴是一天的 24 个小时，纵轴是周一至周日；颜色越深，消息越密。</p>
        </div>
        <p class="figure__hint" aria-hidden="true">悬停任意格子 · 查看具体数量</p>
      </header>
      <div class="chart chart--heatmap" id="chart-heatmap" role="img" aria-label="{_esc(aria)}"></div>
      <p class="empty-note" id="empty-heatmap" hidden>暂无星期 × 小时数据。</p>
      <figcaption class="figure__caption">{_esc(caption)}</figcaption>
    </figure>
"""


def _hourly_figure_html(p: dict) -> str:
    hourly = _hourly_rows(_dict(p.get("time")))
    total = _total_messages(p)
    if not hourly or sum(row["total"] for row in hourly) <= 0:
        return """
    <figure class="figure figure--half figure--hourly">
      <header class="figure__head"><div class="figure__heading">
        <p class="figure__kicker">24 HOURS</p><h3 class="figure__title">24 小时分布</h3>
        <p class="figure__lede">把一天摊开成 24 根柱子：哪个钟点最热闹？</p>
      </div></header>
      <p class="empty-note">暂无小时分布数据。</p>
    </figure>"""
    top = max(hourly, key=lambda row: row["total"])
    late = sum(row["total"] for row in hourly[:6])
    late_share = late / total if total else 0.0
    caption = (
        f"最热闹的是 {_hour_range(top['hour'])}（{_fmt_int(top['total'])} 条）；"
        f"00:00–05:59 的深夜共 {_fmt_int(late)} 条，占 {_pct(late_share)}。"
    )
    aria = f"24 小时消息分布：最热闹的是 {_hour_range(top['hour'])}，{_fmt_int(top['total'])} 条。"
    return f"""
    <figure class="figure figure--half figure--hourly">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">24 HOURS</p>
          <h3 class="figure__title" id="hourly-title">24 小时分布</h3>
          <p class="figure__lede">把一天摊开成 24 根柱子。浅色区域是 00:00–05:59 的深夜。</p>
        </div>
      </header>
      <div class="chart chart--hourly" id="chart-hourly" role="img" aria-label="{_esc(aria)}"></div>
      <p class="empty-note" id="empty-hourly" hidden>暂无小时分布数据。</p>
      <figcaption class="figure__caption">{_esc(caption)}</figcaption>
    </figure>
"""


def _weekday_figure_html(p: dict) -> str:
    weekday = _weekday_rows(_dict(p.get("time")))
    if not weekday or sum(row["total"] for row in weekday) <= 0:
        return """
    <figure class="figure figure--half figure--weekday">
      <header class="figure__head"><div class="figure__heading">
        <p class="figure__kicker">DAY OF WEEK</p><h3 class="figure__title">一周的节奏</h3>
        <p class="figure__lede">周一至周日，哪一天的消息最多？</p>
      </div></header>
      <p class="empty-note">暂无星期分布数据。</p>
    </figure>"""
    top = max(weekday, key=lambda row: row["total"])
    low = min(weekday, key=lambda row: row["total"])
    caption = (
        f"{top['label']}最热闹（{_fmt_int(top['total'])} 条），{low['label']}最安静（{_fmt_int(low['total'])} 条）。"
    )
    aria = f"一周消息分布：{top['label']}最多，{_fmt_int(top['total'])} 条；{low['label']}最少。"
    return f"""
    <figure class="figure figure--half figure--weekday">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">DAY OF WEEK</p>
          <h3 class="figure__title" id="weekday-title">一周的节奏</h3>
          <p class="figure__lede">周一至周日，哪一天的消息最多？</p>
        </div>
      </header>
      <div class="chart chart--weekday" id="chart-weekday" role="img" aria-label="{_esc(aria)}"></div>
      <p class="empty-note" id="empty-weekday" hidden>暂无星期分布数据。</p>
      <figcaption class="figure__caption">{_esc(caption)}</figcaption>
    </figure>
"""


def _moment_label(value: Any) -> str:
    try:
        moment = datetime.fromisoformat(_text(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    return f"{moment.year} 年 {moment.month} 月 {moment.day} 日 {moment.hour:02d}:{moment.minute:02d}"


def _conversation_sessions_html(p: dict) -> str:
    data = _dict(_dict(p.get("time")).get("conversation_sessions"))
    count = _int(data.get("count"), 0)
    if count <= 0:
        return ""
    messages = _dict(data.get("messages_per_session"))
    span = _dict(data.get("span"))
    single = _int(data.get("single_message_sessions"), 0)
    median_messages = _num(messages.get("median_messages"))
    stats = [
        ("观察到的片段", f"{_fmt_int(count)} 段", "同一会话内相邻消息超过 6 小时才切段"),
        ("每段消息量中位", (f"{_fmt_num(median_messages)} 条" if median_messages is not None else "—"),
         f"P90 {_fmt_num(messages.get('p90_messages'))} 条 · {_int(messages.get('samples'), 0)} 个样本"),
        ("首末跨度中位", _seconds_label(span.get("median_seconds")),
         f"P90 {_seconds_label(span.get('p90_seconds'))} · 不是持续聊天时长"),
        ("单消息片段", f"{_fmt_int(single)} 段", f"占全部观察片段 {_pct(data.get('single_message_session_share'))}"),
    ]
    stats_html = "".join(
        f'<div><dt>{_esc(label)}</dt><dd>{_esc(value)}</dd><small>{_esc(note)}</small></div>'
        for label, value, note in stats
    )
    peak = _dict(data.get("most_active"))
    peak_html = '<p class="empty-note">没有可展示的对话片段峰值。</p>'
    if peak:
        name = _text(peak.get("conversation")).strip() or "未命名会话"
        reader_link = (
            _reader_url(
                p,
                conversation_ref__exact=peak.get("reader_ref"),
                timestamp__gte=peak.get("start_timestamp"),
                timestamp__lte=peak.get("end_timestamp"),
                kind__not="system",
                _sort="timestamp",
            )
            if peak.get("reader_ref") else ""
        )
        name_html = (
            f'<a class="contact__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">{_esc(name)}</a>'
            if reader_link else _esc(name)
        )
        start = _moment_label(peak.get("start"))
        end = _moment_label(peak.get("end"))
        censor_note = (
            '<p class="time-fact__note">这是该会话在统计窗口内的首个观察片段，起点可能被导入窗口截断。</p>'
            if peak.get("left_censored") else ""
        )
        peak_html = f"""
          <p class="speaker-card__index">MOST ACTIVE SEGMENT</p>
          <p class="time-fact__label">消息最多的一段</p>
          <h4 class="speaker-card__title">{name_html}</h4>
          <p class="session-card__peak"><strong>{_fmt_int(peak.get('messages'))}</strong><span>条消息</span></p>
          <p class="time-fact__sub">{_esc(start)}<br>至 {_esc(end)}</p>
          <p class="time-fact__note">发出 {_fmt_int(peak.get('sent'))} · 收到 {_fmt_int(peak.get('received'))} · 首末跨度 {_seconds_label(peak.get('span_seconds'))}</p>
          {censor_note}
          {f'<a class="session-card__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">查看这一段消息</a>' if reader_link else ''}
        """
    return f"""
    <section class="session-insights" aria-labelledby="session-insights-title">
      <header class="subhead">
        <div><h3 id="session-insights-title">对话片段</h3><p class="subhead__en">CONVERSATION SEGMENTS</p></div>
        <p class="subhead__note">同一会话内相邻消息超过 6 小时才切段；片段跨度不等于持续在线或聊天时长</p>
      </header>
      <div class="session-grid">
        <article class="speaker-card session-card"><dl class="session-metrics">{stats_html}</dl></article>
        <article class="speaker-card session-card session-card--peak">{peak_html}</article>
      </div>
    </section>
    """


def _time_html(p: dict) -> str:
    return f"""
<section class="chapter chapter--time" id="time" aria-labelledby="time-title">
  <div class="wrap">
    {_chapter_head("time", "02", "TIME", "时间", "日子是怎样流过的", _time_lede(p))}
    {_calendar_html(p)}
    {_time_facts_html(p)}
    {_conversation_sessions_html(p)}
    {_heatmap_html(p)}
    <div class="chart-pair">
      {_hourly_figure_html(p)}
      {_weekday_figure_html(p)}
    </div>
  </div>
</section>
"""


# ---------------------------------------------------------------------------
# Chapter 03 — relations
# ---------------------------------------------------------------------------


def _contact_rows(p: dict) -> list[dict]:
    relations = _dict(p.get("relations"))
    raw = relations.get("top_contacts")
    rows = [item for item in _list(raw) if isinstance(item, dict)]
    if not isinstance(raw, list):
        conversations = [item for item in _list(p.get("conversations")) if isinstance(item, dict)]
        friends = [item for item in conversations if item.get("kind") == "friend"]
        friends.sort(key=lambda item: -(_num(item.get("messages")) or 0))
        rows = friends[:10]
    return rows[:20]


def _group_rows(p: dict) -> list[dict]:
    relations = _dict(p.get("relations"))
    raw = relations.get("top_groups")
    rows = [item for item in _list(raw) if isinstance(item, dict)]
    if not isinstance(raw, list):
        conversations = [item for item in _list(p.get("conversations")) if isinstance(item, dict)]
        groups = [item for item in conversations if item.get("kind") == "group"]
        groups.sort(key=lambda item: -(_num(item.get("messages")) or 0))
        rows = groups[:10]
    return rows[:20]


def _speaker_groups(p: dict) -> list[dict]:
    relations = _dict(p.get("relations"))
    result: list[dict] = []
    for item in _list(relations.get("group_speakers"))[:6]:
        if not isinstance(item, dict):
            continue
        speakers = [
            speaker
            for speaker in _list(item.get("speakers"))
            if isinstance(speaker, dict) and _text(speaker.get("name")).strip()
        ]
        speakers.sort(key=lambda speaker: -(_num(speaker.get("messages")) or 0))
        if not speakers:
            continue
        result.append(
            {
                "conversation": _text(item.get("conversation")).strip(),
                "total": _num(item.get("total")) or 0.0,
                "speakers": speakers[:8],
                "unknown_sender_messages": _int(item.get("unknown_sender_messages"), 0),
            }
        )
    return result


def _relations_lede(p: dict) -> str:
    summary = _dict(p.get("summary"))
    contacts = _contact_rows(p)
    things: list[str] = []
    conversations = _num(summary.get("conversations"))
    if conversations:
        kinds: list[str] = []
        if (_num(summary.get("friends")) or 0) > 0:
            kinds.append(f"{_fmt_int(summary.get('friends'))} 位好友")
        if (_num(summary.get("groups")) or 0) > 0:
            kinds.append(f"{_fmt_int(summary.get('groups'))} 个群聊")
        if (_num(summary.get("official")) or 0) > 0:
            kinds.append(f"{_fmt_int(summary.get('official'))} 个公众号")
        if (_num(summary.get("unknown_conversations")) or 0) > 0:
            kinds.append(f"{_fmt_int(summary.get('unknown_conversations'))} 个未分类会话")
        line = f"所选记录包含 {_fmt_int(conversations)} 个会话" + ("：" + "、".join(kinds) if kinds else "") + "。"
        things.append(line)
    if contacts:
        top = contacts[0]
        name = _text(top.get("name")).strip()
        share = _num(top.get("share"))
        if share is None and _total_messages(p):
            share = (_num(top.get("messages")) or 0.0) / _total_messages(p)
        if name:
            safe_name = _esc(name)
            line = (
                f"其中，和{safe_name}的对话占去 {_pct(share)}" if share is not None else f"其中最常聊天的是{safe_name}"
            )
            things.append(line)
    if not things:
        return "消息总是去往某个人。这份数据里，还没有可排行的关系记录。"
    return "。".join(thing.rstrip("。") for thing in things) + "。下面按消息数，看看这些来往。"


def _contact_tip(contact: dict, total: int) -> str:
    name = _text(contact.get("name")).strip() or "未命名"
    bits = [name, f"{_fmt_int(contact.get('messages'))} 条"]
    share = _num(contact.get("share"))
    if share is not None:
        bits.append(f"占总消息 {_pct(share)}")
    bits.append(f"发出 {_fmt_int(contact.get('sent'))} · 收到 {_fmt_int(contact.get('received'))}")
    bits.append(f"活跃 {_fmt_int(contact.get('active_days'))} 天")
    last = _as_iso(contact.get("last_active"))
    if last:
        bits.append(f"最近 {_date_label(last, True)}")
    return " · ".join(bits)


def _contacts_html(p: dict) -> str:
    contacts = _contact_rows(p)
    if not contacts:
        return """
    <section class="relations-block" aria-labelledby="contacts-title">
      <header class="subhead"><h3 id="contacts-title">常联系的人</h3><p class="subhead__en">TOP CONTACTS</p></header>
      <p class="empty-note">暂无好友会话排行。</p>
    </section>"""
    max_messages = max((_num(item.get("messages")) or 0.0) for item in contacts) or 1.0
    total = _total_messages(p)
    rows: list[str] = []
    for index, contact in enumerate(contacts):
        name = _text(contact.get("name")).strip() or "未命名"
        reader_link = (
            _reader_url(p, conversation_ref__exact=contact.get("reader_ref"))
            if contact.get("reader_ref") else ""
        )
        name_html = (
            f'<a class="contact__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">{_esc(name)}</a>'
            if reader_link else _esc(name)
        )
        messages = _num(contact.get("messages")) or 0.0
        share = _num(contact.get("share"))
        if share is None and total:
            share = messages / total
        bar_width = _bar(messages, max_messages)
        sent = _fmt_int(contact.get("sent"))
        received = _fmt_int(contact.get("received"))
        active = _fmt_int(contact.get("active_days"))
        last = _as_iso(contact.get("last_active"))
        meta_bits = [f"发出 {sent}", f"收到 {received}", f"活跃 {active} 天"]
        if last:
            meta_bits.append(f"最近 {_date_label(last, True)}")
        rows.append(
            f'<li class="contact" data-tip="{_esc(_contact_tip(contact, total))}">'
            f'<span class="contact__rank" aria-hidden="true">{index + 1:02d}</span>'
            '<div class="contact__body">'
            '<div class="contact__line">'
            f'<h4 class="contact__name">{name_html}</h4>'
            f'<span class="contact__value"><strong>{_fmt_int(messages)}</strong><small>条</small></span>'
            "</div>"
            f'<div class="contact__bar" aria-hidden="true"><i style="width:{bar_width:.2f}%"></i></div>'
            f'<p class="contact__meta">{" · ".join(_esc(bit) for bit in meta_bits)}</p>'
            "</div>"
            f'<span class="contact__share" aria-label="占总消息的 {_esc(_pct(share))}">{_esc(_pct(share))}</span>'
            "</li>"
        )
    return f"""
    <section class="relations-block relations-block--contacts" aria-labelledby="contacts-title">
      <header class="subhead">
        <div><h3 id="contacts-title">常联系的人</h3><p class="subhead__en">TOP CONTACTS</p></div>
        <p class="subhead__note">按非系统消息数排序 · 展示前 {len(contacts)} 位</p>
      </header>
      <ol class="contact-list" aria-label="最常联系的人排行">{"".join(rows)}</ol>
    </section>
"""


def _groups_html(p: dict) -> str:
    groups = _group_rows(p)
    if not groups:
        return """
    <section class="relations-block relations-block--groups" aria-labelledby="groups-title">
      <header class="subhead"><div><h3 id="groups-title">群聊现场</h3><p class="subhead__en">TOP GROUPS</p></div></header>
      <p class="empty-note">暂无群聊排行。</p>
    </section>"""
    max_messages = max((_num(item.get("messages")) or 0.0) for item in groups) or 1.0
    total = _total_messages(p)
    overview = _dict(_dict(p.get("relations")).get("group_overview"))
    group_total = _int(overview.get("groups"), 0)
    group_with_self = _int(overview.get("groups_with_self_messages"), 0)
    overview_note = (
        f"有本人发言记录的群 {group_with_self}/{group_total}（{_pct(overview.get('self_participation_share'))}）"
        if group_total else ""
    )
    rows: list[str] = []
    for index, group in enumerate(groups):
        name = _text(group.get("name")).strip() or "未命名群聊"
        reader_link = (
            _reader_url(p, conversation_ref__exact=group.get("reader_ref"))
            if group.get("reader_ref") else ""
        )
        name_html = (
            f'<a class="group__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">{_esc(name)}</a>'
            if reader_link else _esc(name)
        )
        messages = _num(group.get("messages")) or 0.0
        share = _num(group.get("share"))
        if share is None and total:
            share = messages / total
        participants = _num(group.get("participants"))
        active = _fmt_int(group.get("active_days"))
        last = _as_iso(group.get("last_active"))
        meta = [f"占总消息 {_pct(share)}"]
        if participants is not None:
            meta.append(f"{_fmt_int(participants)} 位已知发言人")
        meta.append(f"活跃 {active} 天")
        if last:
            meta.append(f"最近 {_date_label(last, True)}")
        self_share = _num(group.get("self_share"))
        if self_share is not None:
            meta.append(f"本人发言 {_pct(self_share)}")
        top_speakers_share = _num(group.get("top_speakers_share"))
        top_speakers_count = _int(group.get("top_speakers_count"), 0)
        if top_speakers_share is not None and top_speakers_count:
            meta.append(f"前 {top_speakers_count} 位已知发言人合计 {_pct(top_speakers_share)}")
        tip_bits = [name, f"{_fmt_int(messages)} 条", f"占总消息 {_pct(share)}"]
        if participants is not None:
            tip_bits.append(f"{_fmt_int(participants)} 位已知发言人")
        tip_bits.append(f"活跃 {active} 天")
        rows.append(
            f'<li class="group-item" data-tip="{_esc(" · ".join(tip_bits))}">'
            '<div class="group-item__line">'
            f'<span class="group-item__rank" aria-hidden="true">{index + 1:02d}</span>'
            f'<h4 class="group-item__name">{name_html}</h4>'
            f'<span class="group-item__value"><strong>{_fmt_int(messages)}</strong><small>条</small></span>'
            "</div>"
            f'<div class="group-item__bar" aria-hidden="true"><i style="width:{_bar(messages, max_messages):.2f}%"></i></div>'
            '<p class="group-item__meta">' + "".join(f"<span>{_esc(bit)}</span>" for bit in meta) + "</p>"
            "</li>"
        )
    return f"""
    <section class="relations-block relations-block--groups" aria-labelledby="groups-title">
      <header class="subhead">
        <div><h3 id="groups-title">群聊现场</h3><p class="subhead__en">TOP GROUPS</p></div>
        <p class="subhead__note">按群内非系统消息数排序{_esc(' · ' + overview_note if overview_note else '')}；占比只描述当前筛选记录</p>
      </header>
      <ol class="group-list" aria-label="最活跃的群聊排行">{"".join(rows)}</ol>
    </section>
"""


def _seconds_label(value: Any) -> str:
    seconds = _num(value)
    if seconds is None:
        return "—"
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds} 秒"
    if seconds < 3600:
        return f"{seconds / 60:.1f}".rstrip("0").rstrip(".") + " 分钟"
    if seconds < 86400:
        return f"{seconds / 3600:.1f}".rstrip("0").rstrip(".") + " 小时"
    return f"{seconds / 86400:.1f}".rstrip("0").rstrip(".") + " 天"


def _contact_insights_html(p: dict) -> str:
    relations = _dict(p.get("relations"))
    rows = [item for item in _list(relations.get("contact_insights")) if isinstance(item, dict)][:5]
    if not rows:
        return ""
    cards = []
    for index, row in enumerate(rows):
        name = _text(row.get("name")).strip() or "未命名联系人"
        # A name is not a unique key: same-name contacts would otherwise be
        # combined into one misleading deep link when reader_ref is withheld.
        reader_link = (
            _reader_url(p, conversation_ref__exact=row.get("reader_ref"))
            if row.get("reader_ref") else ""
        )
        name_html = (
            f'<a class="contact__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">{_esc(name)}</a>'
            if reader_link else _esc(name)
        )
        self_started = _int(row.get("self_initiated_sessions"), 0)
        other_started = _int(row.get("other_initiated_sessions"), 0)
        known = self_started + other_started
        initiation = (f"你发起 {_pct(row.get('self_initiation_share'))}（{self_started}/{known}）"
                      if known else "发起方向样本不足")
        response_lines = []
        for label, key in (("你的回复", "self_response"), ("对方回复", "other_response")):
            response = _dict(row.get(key))
            samples = _int(response.get("samples"), 0)
            median = _seconds_label(response.get("median_seconds"))
            p90 = _seconds_label(response.get("p90_seconds"))
            response_lines.append(
                f'<li class="streak-list__item"><span class="streak-list__range">{label}中位</span>'
                f'<span class="streak-list__days">{median}</span></li>'
                f'<li class="streak-list__item"><span class="streak-list__range">P90 · {samples} 次方向切换</span>'
                f'<span class="streak-list__days">{p90}</span></li>'
            )
        context_lines = []
        session_messages = _dict(row.get("messages_per_session"))
        session_span = _dict(row.get("session_span"))
        if session_messages:
            median_messages = _num(session_messages.get("median_messages"))
            context_lines.append(
                '<li class="streak-list__item"><span class="streak-list__range">每段消息量中位</span>'
                f'<span class="streak-list__days">{_fmt_num(median_messages) if median_messages is not None else "—"} 条</span></li>'
            )
        if session_span:
            context_lines.append(
                '<li class="streak-list__item"><span class="streak-list__range">片段首末跨度中位</span>'
                f'<span class="streak-list__days">{_seconds_label(session_span.get("median_seconds"))}</span></li>'
            )
        if "two_sided_sessions" in row:
            two_sided = _int(row.get("two_sided_sessions"), 0)
            session_count = _int(row.get("sessions"), 0)
            context_lines.append(
                '<li class="streak-list__item"><span class="streak-list__range">观察到双向消息的片段</span>'
                f'<span class="streak-list__days">{_pct(row.get("two_sided_session_share"))} · {two_sided}/{session_count}</span></li>'
            )
        context_html = (
            f'<p class="insight-card__label">片段结构</p><ol class="streak-list">{"".join(context_lines)}</ol>'
            if context_lines else ""
        )
        cards.append(
            '<article class="speaker-card insight-card">'
            f'<header class="speaker-card__head"><p class="speaker-card__index">单聊 {index + 1:02d}</p>'
            f'<h4 class="speaker-card__title">{name_html}</h4>'
            f'<p class="speaker-card__total">{_fmt_int(row.get("sessions"))} 个会话片段 · {initiation}</p></header>'
            f'<ol class="streak-list">{"".join(response_lines)}</ol>'
            f'{context_html}'
            '</article>'
        )
    return f"""
    <section class="speakers contact-insights" aria-labelledby="contact-insights-title">
      <header class="subhead">
        <div><h3 id="contact-insights-title">单聊深读</h3><p class="subhead__en">CONVERSATION CONTEXT</p></div>
        <p class="subhead__note">连续 6 小时无消息则切分新片段；回复是方向切换间隔，双向片段也不是回复率或关系评价</p>
      </header>
      <div class="speaker-grid">{"".join(cards)}</div>
    </section>"""


def _speakers_html(p: dict) -> str:
    groups = _speaker_groups(p)
    if not groups:
        return ""
    cards: list[str] = []
    for index, item in enumerate(groups):
        conversation = item["conversation"] or "未命名群聊"
        speakers = item["speakers"]
        max_messages = max((_num(speaker.get("messages")) or 0.0) for speaker in speakers) or 1.0
        total = _num(item.get("total")) or 0.0
        unknown_sender = _int(item.get("unknown_sender_messages"), 0)
        speaker_rows: list[str] = []
        for speaker in speakers:
            name = _text(speaker.get("name")).strip() or "未知"
            messages = _num(speaker.get("messages")) or 0.0
            share = _num(speaker.get("share"))
            if share is None and total:
                share = messages / total
            is_me = name == "我"
            class_name = "speaker speaker--me" if is_me else "speaker"
            tip = f"{conversation} · {name} · {_fmt_int(messages)} 条 · 占群内 {_pct(share)}"
            speaker_rows.append(
                f'<li class="{class_name}" data-tip="{_esc(tip)}">'
                f'<span class="speaker__name">{_esc(name)}</span>'
                f'<span class="speaker__track" aria-hidden="true"><i style="width:{_bar(messages, max_messages):.2f}%"></i></span>'
                f'<span class="speaker__num">{_fmt_int(messages)}</span>'
                f'<span class="speaker__pct">{_pct(share)}</span>'
                "</li>"
            )
        cards.append(
            '<article class="speaker-card">'
            '<header class="speaker-card__head">'
            f'<p class="speaker-card__index">群聊 {index + 1:02d}</p>'
            f'<h4 class="speaker-card__title">{_esc(conversation)}</h4>'
            f'<p class="speaker-card__total">群内消息 <strong>{_fmt_int(total)}</strong> 条 · 前 {len(speakers)} 位已知发言人'
            + (f" · 另有 {_fmt_int(unknown_sender)} 条发送者未知" if unknown_sender else "") + "</p>"
            "</header>"
            f'<ol class="speaker-list" aria-label="{_esc(conversation)} 群内发言人排行">{"".join(speaker_rows)}</ol>'
            "</article>"
        )
    return f"""
    <section class="speakers" aria-labelledby="speakers-title">
      <header class="subhead">
        <div><h3 id="speakers-title">群内发言人榜</h3><p class="subhead__en">WHO SAID WHAT</p></div>
        <p class="subhead__note">占比的分母是该群非系统消息总数，包含「我」</p>
      </header>
      <div class="speaker-grid">{"".join(cards)}</div>
    </section>
"""


def _relation_totals_html(p: dict) -> str:
    summary = _dict(p.get("summary"))
    items = [
        ("会话", summary.get("conversations")),
        ("好友", summary.get("friends")),
        ("群聊", summary.get("groups")),
        ("公众号", summary.get("official")),
        ("未分类", summary.get("unknown_conversations")),
    ]
    present = [(label, _num(value)) for label, value in items if _num(value) is not None]
    if not present:
        return ""
    return (
        '<dl class="relation-totals" aria-label="会话构成">'
        + "".join(f"<div><dt>{_esc(label)}</dt><dd>{_fmt_int(value)}</dd></div>" for label, value in present)
        + "</dl>"
    )


def _chat_streak_html(p: dict) -> str:
    streak = _dict(_dict(p.get("relations")).get("longest_chat_streak"))
    name = _text(streak.get("name")).strip()
    days = _int(streak.get("days"), 0)
    start, end = _as_date(streak.get("start")), _as_date(streak.get("end"))
    if not name or days <= 0 or start is None or end is None:
        return ""
    reader_link = ""
    if streak.get("reader_ref"):
        try:
            tz = get_zoneinfo(_text(_dict(p.get("meta")).get("timezone")).strip() or "Asia/Shanghai")
            start_ts = int(datetime(start.year, start.month, start.day, tzinfo=tz).timestamp())
            # The next local day's first instant includes both sides of a DST
            # fold; a wall-clock 23:59:59 with fold=0 can miss the repeated hour.
            end_start = datetime(end.year, end.month, end.day, tzinfo=tz)
            end_ts = int((end_start + timedelta(days=1)).timestamp()) - 1
            reader_link = _reader_url(
                p,
                conversation_ref__exact=streak.get("reader_ref"),
                timestamp__gte=start_ts,
                timestamp__lte=end_ts,
                kind__not="system",
                _sort="timestamp",
            )
        except (ValueError, OverflowError, OSError):
            reader_link = ""
    link_html = (
        f'<a class="chat-streak__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">查看这段聊天 <span aria-hidden="true">↗</span></a>'
        if reader_link else ""
    )
    date_range = _range_label(start.isoformat(), end.isoformat(), True)
    return f"""
    <aside class="chat-streak" aria-labelledby="chat-streak-title">
      <div class="chat-streak__heading"><p>LONGEST CHAT STREAK</p><h3 id="chat-streak-title">最长连续聊天的人</h3></div>
      <div class="chat-streak__person"><strong>{_esc(name)}</strong><span>连续 <b>{days}</b> 天</span></div>
      <div class="chat-streak__detail"><p>{_esc(date_range)} · 段内 {_fmt_int(streak.get('messages'))} 条非系统消息</p>
        <small>当天至少有 1 条消息即计入连续，不要求双方当天都发言。</small>{link_html}</div>
    </aside>"""


def _relations_html(p: dict) -> str:
    return f"""
<section class="chapter chapter--relations" id="relations" aria-labelledby="relations-title">
  <div class="wrap">
    {_chapter_head("relations", "03", "RELATIONS", "关系", "消息去了谁那里", _relations_lede(p))}
    {_relation_totals_html(p)}
    {_chat_streak_html(p)}
    <div class="relations__split">
      {_contacts_html(p)}
      {_groups_html(p)}
    </div>
    {_contact_insights_html(p)}
    {_speakers_html(p)}
  </div>
</section>
"""


# ---------------------------------------------------------------------------
# Chapter 04 — content
# ---------------------------------------------------------------------------

_KIND_LABELS = {
    "text": "文字",
    "image": "图片",
    "voice": "语音",
    "video": "视频",
    "sticker": "表情",
    "link": "链接",
    "location": "位置",
    "card": "名片",
    "call": "通话",
    "file": "文件",
    "transfer": "转账",
    "redpacket": "红包",
    "quote": "引用",
    "applet": "小程序",
    "system": "系统",
    "other": "其他",
}


def _type_rows(p: dict) -> list[dict]:
    content = _dict(p.get("content"))
    rows: list[dict] = []
    for index, item in enumerate(_list(content.get("types"))):
        if not isinstance(item, dict):
            continue
        kind = _text(item.get("kind")).strip() or "other"
        count = _num(item.get("count")) or 0.0
        share = _num(item.get("share"))
        total = _total_messages(p)
        if share is None and total:
            share = count / total
        rows.append(
            {
                "kind": kind,
                "label": _text(item.get("label")).strip() or _KIND_LABELS.get(kind, kind),
                "count": int(round(count)),
                "share": share,
                "color": _KIND_COLORS.get(kind) or _KIND_PALETTE[index % len(_KIND_PALETTE)],
            }
        )
    rows.sort(key=lambda row: -row["count"])
    return rows


def _word_rows(p: dict, *, items_key: str = "top_words", total_key: str = "word_tokens_total") -> list[dict]:
    content = _dict(p.get("content"))
    total_tokens = _num(content.get(total_key)) or 0.0
    rows: list[dict] = []
    for item in _list(content.get(items_key)):
        if not isinstance(item, dict):
            continue
        word = _text(item.get("word")).strip()
        if not word:
            continue
        count = _num(item.get("count")) or 0.0
        share = _num(item.get("share"))
        if share is None and total_tokens:
            share = count / total_tokens
        rows.append({"word": word, "count": int(round(count)), "share": share})
    rows.sort(key=lambda row: (-row["count"], row["word"]))
    return rows


def _emoji_rows(p: dict) -> list[dict]:
    content = _dict(p.get("content"))
    rows: list[dict] = []
    for item in _list(content.get("top_emojis")):
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name")).strip()
        if not name:
            continue
        rows.append({"name": name, "count": int(round(_num(item.get("count")) or 0))})
    rows.sort(key=lambda row: -row["count"])
    return rows[:20]


_STICKER_PLACEHOLDERS = {
    "动画表情",
    "表情",
    "表情包",
    "sticker",
    "emoji",
    "[动画表情]",
    "[表情]",
    "[表情包]",
    "[sticker]",
}


def _readable_sticker_name(name: str) -> bool:
    """Reject raw message XML / placeholders that cannot be shown as a title."""
    value = name.strip()
    if not value or value in _STICKER_PLACEHOLDERS:
        return False
    lower = value.lower()
    if value.startswith("<") or "<msg" in lower or "fromusername" in lower or "wxid_" in lower:
        return False
    if re.search(r"</?[a-zA-Z][^>]*>", value):
        return False
    return True


def _sticker_rows(p: dict) -> list[dict]:
    content = _dict(p.get("content"))
    rows: list[dict] = []
    for item in _list(content.get("top_stickers")):
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name")).strip()
        if not _readable_sticker_name(name):
            continue
        rows.append({"name": name, "count": int(round(_num(item.get("count")) or 0))})
    rows.sort(key=lambda row: -row["count"])
    return rows[:20]


def _content_lede(p: dict) -> str:
    summary = _dict(p.get("summary"))
    total = _total_messages(p)
    types = _type_rows(p)
    if total <= 0 or not types:
        return "这段记录聊了些什么？消息里的字、图片与表情，会告诉我们一部分答案。"
    top = types[0]
    line = f"{_fmt_int(total)} 条消息里，{_esc(top['label'])}有 {_fmt_int(top['count'])} 条，占 {_pct(top['share'])}"
    if len(types) > 1:
        line += f"；其次是{_esc(types[1]['label'])}（{_pct(types[1]['share'])}）"
    line += "。"
    chars = _num(summary.get("total_text_chars"))
    if chars is not None:
        line += f"{_scope_label(p)}文字累计 {_fmt_int(chars)} 字，平均每条 {_fmt_num(summary.get('avg_text_length'))} 字。"
    line += "文字之外，还有图片、表情、语音与视频在屏幕间流动。"
    return line


def _types_figure_html(p: dict) -> str:
    types = _type_rows(p)
    if not types:
        return '<p class="empty-note">暂无消息类型数据。</p>'
    total = sum(row["count"] for row in types) or _total_messages(p)
    legend: list[str] = []
    for row in types:
        legend.append(
            f'<li class="type-legend__item" data-kind="{_esc(row["kind"])}">'
            f'<span class="type-legend__dot" style="background:{row["color"]}" aria-hidden="true"></span>'
            f'<span class="type-legend__label">{_esc(row["label"])}</span>'
            f'<span class="type-legend__count">{_fmt_int(row["count"])}</span>'
            f'<span class="type-legend__share">{_pct(row["share"])}</span>'
            "</li>"
        )
    caption = f"共 {len(types)} 种消息类型；占比的分母为全部非系统消息（{_fmt_int(total)} 条）。"
    return f"""
    <figure class="figure figure--types" id="types-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">WHAT WE SENT</p>
          <h3 class="figure__title" id="types-title">消息类型构成</h3>
          <p class="figure__lede">一朵由消息组成的环。悬停任意一瓣，查看类型、数量与占比。</p>
        </div>
        <p class="figure__hint" aria-hidden="true">悬停环图 · 查看类型占比</p>
      </header>
      <div class="types-layout">
        <div class="donut">
          <div class="chart chart--donut" id="chart-types" role="img" aria-label="消息类型构成环形图，共 {len(types)} 种类型"></div>
          <div class="donut__center" id="donut-center" aria-hidden="true">
            <strong>{_fmt_int(total)}</strong><span>条消息</span>
          </div>
        </div>
        <ul class="type-legend" aria-label="消息类型图例">{"".join(legend)}</ul>
      </div>
      <figcaption class="figure__caption">{_esc(caption)}</figcaption>
    </figure>
"""


def _words_figure_html(p: dict) -> str:
    words = _word_rows(p)
    if not words:
        return '<p class="empty-note">暂无词频数据。</p>'
    content = _dict(p.get("content"))
    tokens_total = _num(content.get("word_tokens_total")) or 0.0
    word_title = "年度热词" if _is_annual_scope(p) else "统计期热词"
    method = _text(content.get("word_method")).strip() or "jieba"
    method_label = "jieba" if method == "jieba" else "正则中文二元组"
    top12 = words[:12]
    max_count = max(row["count"] for row in top12) or 1
    list_rows: list[str] = []
    for index, row in enumerate(top12):
        tip = f"{row['word']} · {_fmt_int(row['count'])} 次" + (
            f" · 占有效词 {_pct(row['share'])}" if row["share"] is not None else ""
        )
        reader_link = _reader_url(p, text__contains=row["word"])
        word_html = (
            f'<a class="word-item__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">{_esc(row["word"])}</a>'
            if reader_link else _esc(row["word"])
        )
        list_rows.append(
            f'<li class="word-item" data-tip="{_esc(tip)}">'
            f'<span class="word-item__no" aria-hidden="true">{index + 1:02d}</span>'
            f'<span class="word-item__word">{word_html}</span>'
            f'<span class="word-item__track" aria-hidden="true"><i style="width:{_bar(row["count"], max_count):.2f}%"></i></span>'
            f'<span class="word-item__count">{_fmt_int(row["count"])}</span>'
            f'<span class="word-item__share">{_pct(row["share"])}</span>'
            "</li>"
        )
    cloud_aria = (
        f"{word_title}词云：按出现次数排布。最多的词是「{words[0]['word']}」，"
        f"出现 {_fmt_int(words[0]['count'])} 次；旁边是前 {len(top12)} 名的词频榜单。"
    )
    return f"""
    <figure class="figure figure--words" id="words-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">WORDS OF THE YEAR</p>
          <h3 class="figure__title" id="words-title">{_esc(word_title)}</h3>
          <p class="figure__lede">按出现次数排布；语料含保留会话中的他人、群聊与机器人消息，不等于本人用词。</p>
        </div>
        <p class="figure__stat">{_fmt_int(tokens_total)}<span>个有效词</span></p>
      </header>
      <div class="words-layout">
        <div class="word-cloud" id="word-cloud" role="img" aria-label="{_esc(cloud_aria)}"></div>
        <ol class="word-list" aria-label="{_esc(word_title)}前 12 名">{"".join(list_rows)}</ol>
      </div>
      <figcaption class="figure__caption">词频来自全部保留文字消息的 {_esc(method_label)} 分词；已过滤单字、纯数字、标点、URL 与停用词。占比分母是有效词 token 总数。</figcaption>
    </figure>
"""


def _personal_text_html(p: dict) -> str:
    content = _dict(p.get("content"))
    words = _word_rows(p, items_key="self_top_words", total_key="self_word_tokens_total")[:8]
    if "self_text" not in content and not words:
        return ""
    self_text = _dict(content.get("self_text"))
    other_text = _dict(content.get("other_text"))
    self_length = _dict(self_text.get("length"))
    other_length = _dict(other_text.get("length"))
    self_median = _num(self_length.get("median_characters"))
    other_median = _num(other_length.get("median_characters"))
    self_question_share = _num(self_text.get("question_share"))
    stats = [
        ("本人文字消息", f"{_fmt_int(self_text.get('messages'))} 条", "只统计 is_self=True"),
        ("本人单条长度中位", f"{_fmt_num(self_median)} 字" if self_median is not None else "—",
         f"P90 {_fmt_num(self_length.get('p90_characters'))} 字" if self_length else "暂无本人文字样本"),
        ("他人单条长度中位", f"{_fmt_num(other_median)} 字" if other_median is not None else "—",
         f"{_fmt_int(other_text.get('messages'))} 条他人文字"),
        ("本人含问号文字", _pct(self_question_share) if self_question_share is not None else "—",
         f"{_fmt_int(self_text.get('question_messages'))} 条 · 只按 ? / ？ 字符，不判断语义"),
    ]
    stats_html = "".join(
        f'<div><dt>{_esc(label)}</dt><dd>{_esc(value)}</dd><small>{_esc(note)}</small></div>'
        for label, value, note in stats
    )
    if words:
        max_count = max(row["count"] for row in words) or 1
        word_rows = []
        for index, row in enumerate(words):
            reader_link = _reader_url(
                p, text__contains=row["word"], direction__exact="sent", kind__exact="text"
            )
            word_html = (
                f'<a class="word-item__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">{_esc(row["word"])}</a>'
                if reader_link else _esc(row["word"])
            )
            word_rows.append(
                f'<li class="word-item"><span class="word-item__no" aria-hidden="true">{index + 1:02d}</span>'
                f'<span class="word-item__word">{word_html}</span>'
                f'<span class="word-item__track" aria-hidden="true"><i style="width:{_bar(row["count"], max_count):.2f}%"></i></span>'
                f'<span class="word-item__count">{_fmt_int(row["count"])}</span>'
                f'<span class="word-item__share">{_pct(row["share"])}</span></li>'
            )
        words_html = f'<ol class="word-list personal-word-list" aria-label="本人常用词前 {len(words)} 名">{"".join(word_rows)}</ol>'
    else:
        words_html = '<p class="empty-note">本人文字经过分词与停用词过滤后，没有可排行的词。</p>'
    return f"""
    <figure class="figure figure--personal-text" id="personal-text-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">YOUR TEXT</p>
          <h3 class="figure__title" id="personal-text-title">本人文字习惯</h3>
          <p class="figure__lede">与包含所有人的热词分开，只看本人发出的文字。长度按字符数计算，问号不代表语义提问。</p>
        </div>
        <p class="figure__stat">{_fmt_int(content.get('self_word_tokens_total'))}<span>个本人有效词</span></p>
      </header>
      <div class="personal-text-layout"><dl class="personal-text-stats">{stats_html}</dl>{words_html}</div>
      <figcaption class="figure__caption">本人常用词可直接跳转到“本人 + 文字 + 关键词”的消息筛选；他人长度仅作同批数据的描述性对照。</figcaption>
    </figure>
    """


def _small_counts_html(p: dict) -> str:
    content = _dict(p.get("content"))
    small = _dict(content.get("small_counts"))
    cards: list[str] = []

    laughter = _dict(small.get("laughter"))
    self_ha = _dict(laughter.get("self"))
    other_ha = _dict(laughter.get("other"))
    if _int(self_ha.get("runs"), 0) or _int(other_ha.get("runs"), 0):
        common = "；".join(
            f"{_fmt_int(row.get('length'))} 个哈 × {_fmt_int(row.get('count'))} 次"
            for row in _list(self_ha.get("common_runs"))[:3] if isinstance(row, dict)
        ) or "没有本人连发样本"
        cards.append(f"""
        <article class="speaker-card fun-card">
          <p class="speaker-card__index">LITERAL HA</p><h4 class="speaker-card__title">「哈」字连发</h4>
          <p class="fun-card__value"><strong>{_fmt_int(self_ha.get('longest_run'))}</strong><span>个哈 · 本人最长</span></p>
          <p class="time-fact__sub">本人累计 {_fmt_int(self_ha.get('characters'))} 个“哈”，见于 {_fmt_int(self_ha.get('messages'))} 条文字。</p>
          <p class="time-fact__note">{_esc(common)}；非本人共 {_fmt_int(other_ha.get('characters'))} 个。只数字符，不推测情绪。</p>
        </article>""")

    quick = _dict(_dict(p.get("relations")).get("quick_responses"))
    self_quick = _dict(quick.get("self"))
    other_quick = _dict(quick.get("other"))
    if _int(self_quick.get("samples"), 0) or _int(other_quick.get("samples"), 0):
        self_samples = _int(self_quick.get("samples"), 0)
        other_samples = _int(other_quick.get("samples"), 0)
        self_summary = (
            f"{_fmt_int(self_quick.get('within_threshold'))} / {_fmt_int(self_samples)} 次"
            if self_samples else "暂无有效样本"
        )
        other_summary = (
            f"{_pct(other_quick.get('share'))}（{_fmt_int(other_quick.get('within_threshold'))} / {_fmt_int(other_samples)}）"
            if other_samples else "暂无有效样本"
        )
        cards.append(f"""
        <article class="speaker-card fun-card">
          <p class="speaker-card__index">UNDER 10 SECONDS</p><h4 class="speaker-card__title">10 秒内回复</h4>
          <p class="fun-card__value"><strong>{_pct(self_quick.get('share')) if self_samples else '—'}</strong><span>本人可见回复样本</span></p>
          <p class="time-fact__sub">本人 {self_summary}；对方 {other_summary}。</p>
          <p class="time-fact__note">覆盖全部单聊，沿用同片段方向切换口径；同秒顺序不明确不计，不是已读回执。</p>
        </article>""")

    streak = _dict(small.get("sticker_streak"))
    if _int(streak.get("messages"), 0) >= 2:
        name = _text(streak.get("conversation")).strip() or "未命名会话"
        can_link = bool(streak.get("reader_ref")) and streak.get("reader_range_unambiguous") is True
        reader_link = (
            _reader_url(
                p, conversation_ref__exact=streak.get("reader_ref"),
                timestamp__gte=streak.get("start_timestamp"), timestamp__lte=streak.get("end_timestamp"),
                kind__exact="sticker", _sort="timestamp",
            )
            if can_link else ""
        )
        name_html = (
            f'<a class="contact__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">{_esc(name)}</a>'
            if reader_link else _esc(name)
        )
        cards.append(f"""
        <article class="speaker-card fun-card">
          <p class="speaker-card__index">STICKER STREAK</p><h4 class="speaker-card__title">最长表情连发</h4>
          <p class="fun-card__value"><strong>{_fmt_int(streak.get('messages'))}</strong><span>条连续表情消息</span></p>
          <p class="time-fact__sub">{name_html}</p>
          <p class="time-fact__note">{_esc(_moment_label(streak.get('start')))} 至 {_esc(_moment_label(streak.get('end')))}；发出 {_fmt_int(streak.get('sent'))} · 收到 {_fmt_int(streak.get('received'))}。</p>
          {'<p class="time-fact__note">同秒存在其他表情片段，为避免混查不提供范围链接。</p>' if streak.get('reader_range_unambiguous') is False else ''}
          {f'<a class="session-card__reader" href="{_esc(reader_link)}" target="_blank" rel="noopener">查看这段表情</a>' if reader_link else ''}
        </article>""")

    same_day = _dict(small.get("same_calendar_day"))
    if same_day:
        cards.append(f"""
        <article class="speaker-card fun-card">
          <p class="speaker-card__index">SAME MONTH &amp; DAY</p><h4 class="speaker-card__title">同为 {_fmt_int(same_day.get('month'))} 月 {_fmt_int(same_day.get('day'))} 日</h4>
          <p class="fun-card__value"><strong>{_fmt_int(same_day.get('years_with_messages'))}</strong><span>个年份有消息</span></p>
          <p class="time-fact__sub">这些同月同日合计 {_fmt_int(same_day.get('messages'))} 条。</p>
          <p class="time-fact__note">其中 {_fmt_int(same_day.get('peak_year'))} 年最多，为 {_fmt_int(same_day.get('peak_year_messages'))} 条；按报告生成日匹配。</p>
        </article>""")

    if not cards:
        return ""
    return f"""
    <section class="small-counts" aria-labelledby="small-counts-title">
      <header class="subhead">
        <div><h3 id="small-counts-title">一些小数据</h3><p class="subhead__en">SMALL COUNTS</p></div>
        <p class="subhead__note">只看明确的字符、时间与消息类型；不把字符频率解释成情绪或关系</p>
      </header>
      <div class="small-counts__grid">{"".join(cards)}</div>
    </section>
    """


def _emoji_html(p: dict) -> str:
    emojis = _emoji_rows(p)
    if not emojis:
        return ""
    max_count = max(row["count"] for row in emojis) or 1
    tiles: list[str] = []
    for row in emojis:
        size = 15.0 + 22.0 * math.sqrt(row["count"] / max_count)
        tip = f"{row['name']} · {_fmt_int(row['count'])} 次"
        tiles.append(
            f'<li class="emoji" data-tip="{_esc(tip)}" style="--emoji-size:{size:.1f}px">'
            f'<span class="emoji__name" style="font-size:{size:.1f}px">{_esc(row["name"])}</span>'
            f'<span class="emoji__count">{_fmt_int(row["count"])}</span>'
            "</li>"
        )
    return f"""
    <figure class="figure figure--emoji" id="emoji-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">EMOJI IN WORDS</p>
          <h3 class="figure__title" id="emoji-title">常用方括号表情</h3>
          <p class="figure__lede">按文字消息中的方括号表情统计出现次数；字号随次数增加。</p>
        </div>
      </header>
      <ul class="emoji-wall" aria-label="最常用的方括号表情">{"".join(tiles)}</ul>
    </figure>
"""


def _stickers_html(p: dict) -> str:
    stickers = _sticker_rows(p)
    content = _dict(p.get("content"))
    sticker_count = _num(content.get("sticker_count"))
    if not stickers:
        if sticker_count is not None and sticker_count > 0:
            return f"""
    <figure class="figure figure--stickers figure--stickers-empty" id="stickers-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">STICKERS</p>
          <h3 class="figure__title" id="stickers-title">表情包</h3>
          <p class="figure__lede">按消息中的可用描述统计出现次数；无描述时仅显示总数。</p>
        </div>
      </header>
      <p class="empty-note">这份导出没有可读的表情包名称，因此不做排行；共 {_fmt_int(sticker_count)} 条表情包消息。</p>
    </figure>
"""
        return ""
    max_count = max(row["count"] for row in stickers) or 1
    rows: list[str] = []
    for index, row in enumerate(stickers):
        tip = f"{row['name']} · {_fmt_int(row['count'])} 次"
        rows.append(
            f'<li class="sticker" data-tip="{_esc(tip)}">'
            f'<span class="sticker__no" aria-hidden="true">{index + 1:02d}</span>'
            f'<span class="sticker__name">{_esc(row["name"])}</span>'
            f'<span class="sticker__track" aria-hidden="true"><i style="width:{_bar(row["count"], max_count):.2f}%"></i></span>'
            f'<span class="sticker__count">{_fmt_int(row["count"])}</span>'
            "</li>"
        )
    total_line = (f"{_scope_label(p)}共有 {_fmt_int(sticker_count)} 条表情包消息（含发出、收到及方向未知）。"
                  if sticker_count is not None else "")
    return f"""
    <figure class="figure figure--stickers" id="stickers-figure">
      <header class="figure__head">
        <div class="figure__heading">
          <p class="figure__kicker">STICKERS</p>
          <h3 class="figure__title" id="stickers-title">表情包 Top</h3>
          <p class="figure__lede">按消息中的可用描述统计出现次数；无描述时仅显示总数。</p>
        </div>
      </header>
      <ol class="sticker-list" aria-label="最常用的表情包">{"".join(rows)}</ol>
      <figcaption class="figure__caption">{_esc(total_line)}</figcaption>
    </figure>
"""


def _content_html(p: dict) -> str:
    emojis = _emoji_html(p)
    stickers = _stickers_html(p)
    duo_class = "content__duo" if emojis and stickers else "content__duo content__duo--single"
    duo = f'<div class="{duo_class}">{emojis}{stickers}</div>' if (emojis or stickers) else ""
    return f"""
<section class="chapter chapter--content" id="content" aria-labelledby="content-title">
  <div class="wrap">
    {_chapter_head("content", "04", "CONTENT", "内容", "我们聊了些什么", _content_lede(p))}
    {_types_figure_html(p)}
    {_words_figure_html(p)}
    {_personal_text_html(p)}
    {duo}
    {_small_counts_html(p)}
  </div>
</section>
"""


# ---------------------------------------------------------------------------
# Chapter 05 — method, source, privacy
# ---------------------------------------------------------------------------


def _method_html(p: dict) -> str:
    meta = _dict(p.get("meta"))
    source = _dict(meta.get("source"))
    methodology = _dict(p.get("methodology"))
    raw_notes = _list(methodology.get("notes"))
    notes = [_text(note).strip() for note in raw_notes if _text(note).strip()]
    warnings = [_text(item).strip() for item in _list(p.get("warnings")) if _text(item).strip()]

    notes_html = (
        "".join(
            f'<li class="notes-list__item"><span class="notes-list__no" aria-hidden="true">{index + 1:02d}</span>'
            f"<p>{_esc(note)}</p></li>"
            for index, note in enumerate(notes)
        )
        or '<p class="empty-note">本次报告没有提供额外的口径说明。</p>'
    )

    source_label = _text(source.get("label")).strip() or _text(source.get("format")).strip() or "未注明来源"
    source_note = _text(source.get("note")).strip()
    source_format = _text(source.get("format")).strip() or "—"
    timezone = _text(meta.get("timezone")).strip() or "—"
    generated_at = _text(meta.get("generated_at")).strip() or "—"
    generator = _text(meta.get("generator")).strip() or f"WeAnalyse {__version__}"
    schema_version = _text(p.get("schema_version")).strip() or "1"
    anonymized = meta.get("anonymized") is True
    reader = _dict(meta.get("reader"))
    privacy_text = _text(meta.get("privacy")).strip() or (
        "本报告完全在本地生成：你的聊天记录不会被上传，报告也不会发起任何网络请求。"
        "这份 HTML 文件本身包含聊天统计，请妥善保管。"
    )

    if anonymized:
        privacy_state = (
            '<p class="privacy-state privacy-state--anon"><span aria-hidden="true">◆</span> '
            "已启用匿名化：识别到的联系人、群名与发言人名称使用匿名代号。正文中的个人信息不会被完整清除，公开分享前仍需人工检查。</p>"
        )
    else:
        privacy_state = (
            '<p class="privacy-state"><span aria-hidden="true">◆</span> '
            "未启用匿名化：报告保留了导出中的会话与联系人名称。请妥善保管，公开分享前可用 "
            "<code>weanalyse report … --anonymize</code> 重新生成。</p>"
        )

    warning_items = "".join(
        f'<li class="warning-list__item"><span class="warning-list__no" aria-hidden="true">W-{index + 1:02d}</span>'
        f"<p>{_esc(item)}</p></li>"
        for index, item in enumerate(warnings[:30])
    )
    warnings_html = (
        f'<ul class="warning-list" aria-label="数据质量提示">{warning_items}</ul>'
        if warnings
        else '<p class="warnings__ok">本次解析没有报告数据警告。</p>'
    )
    warning_count = f"{len(warnings)} 条" if warnings else "无"

    return f"""
<section class="chapter chapter--method" id="method" aria-labelledby="method-title">
  <div class="wrap">
    {_chapter_head("method", "05", "METHOD", "方法与隐私", "统计口径与隐私边界", "本章说明统计口径、数据来源、本地处理方式与分享注意事项。")}
    <div class="method-grid">
      <article class="method-notes" aria-labelledby="notes-title">
        <header class="subhead">
          <div><h3 id="notes-title">口径说明</h3><p class="subhead__en">METHODOLOGY</p></div>
          <p class="subhead__note">{len(notes)} 条 · 与本报告数字一一对应</p>
        </header>
        <ol class="notes-list">{notes_html}</ol>
      </article>
      <aside class="method-side" aria-label="数据来源与隐私">
        <section class="source-card" aria-labelledby="source-title">
          <p class="side-kicker">SOURCE · 数据来源</p>
          <h3 class="source-card__label" id="source-title">{_esc(source_label)}</h3>
          {f'<p class="source-card__note">{_esc(source_note)}</p>' if source_note else ""}
          <dl class="meta-list">
            <div><dt>来源格式</dt><dd><code>{_esc(source_format)}</code></dd></div>
            <div><dt>时区</dt><dd>{_esc(timezone)}</dd></div>
            <div><dt>生成时间</dt><dd>{_esc(generated_at)}</dd></div>
            <div><dt>生成器</dt><dd>{_esc(generator)}</dd></div>
            <div><dt>数据契约</dt><dd>schema v{_esc(schema_version)}</dd></div>
          </dl>
        </section>
        <section class="privacy-card" aria-labelledby="privacy-title">
          <div class="privacy-card__mark" aria-hidden="true">私</div>
          <p class="side-kicker">PRIVACY · 隐私</p>
          <h3 id="privacy-title">隐私与分享注意事项</h3>
          <p class="privacy-card__text">{_esc(privacy_text)}</p>
          <p class="privacy-card__text">本文件的样式、脚本、数据与图表库全部内联：不加载外部资源，不发起网络请求，也不含遥测。断网、离线，依然可以打开。</p>
          {f'<p class="privacy-card__text">本报告关联本机消息库 {_esc(_text(reader.get("archive")))}。联系人和热词链接需要本机工作台正在运行；移动、转发或重启服务后链接可能失效。完整正文只保存在本机 SQLite 中，未内嵌到本 HTML。</p>' if reader else ''}
          {privacy_state}
        </section>
      </aside>
    </div>
    <section class="warnings" aria-labelledby="warnings-title">
      <header class="subhead">
        <div><h3 id="warnings-title">数据质量提示</h3><p class="subhead__en">WARNINGS</p></div>
        <p class="subhead__note">{warning_count}</p>
      </header>
      {warnings_html}
    </section>
    <div class="colophon">
      <span class="colophon__mark" aria-hidden="true">终</span>
      <p class="colophon__text">以上统计仅描述所选消息，不用于评价情绪、人格、关系或生活。</p>
      <p class="colophon__meta">WeAnalyse 2.0 · 本地统计报告</p>
      <p class="colophon__fine">图表由 Apache ECharts 6.1.0（Apache-2.0）驱动，已内联于本文件。</p>
    </div>
  </div>
</section>
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def render_report(
    payload: dict,
    *,
    sections: list[str] | tuple[str, ...] | set[str] | None = None,
) -> str:
    """Render an AnalyticsPayload dict into a complete offline HTML document.

    The returned string is self-contained: CSS, JavaScript, the payload JSON
    and a local copy of Apache ECharts are inlined.  Missing or empty payload
    fields are tolerated; user text is HTML-escaped and the JSON script
    payload is protected against script-element break-out.  ``sections``
    optionally selects logical chapters; by default every chapter is rendered.
    """
    if not isinstance(payload, dict):
        raise TypeError("payload 必须是 dict（AnalyticsPayload），例如 analyze() 的返回值。")
    selected = _normalize_sections(sections)

    safe = _sanitize(payload)
    if not isinstance(safe, dict):
        safe = {}

    template = _read_asset(TEMPLATE_PATH, "template.html")
    edition = "年度" if _is_annual_scope(safe) else "数据"
    template = template.replace("WeAnalyse 年度特刊", f"WeAnalyse {edition}特刊")
    template = template.replace('<span class="brand__sub">数据特刊</span>', f'<span class="brand__sub">{edition}特刊</span>')
    if "cover" not in selected:
        template = template.replace('class="brand" href="#cover"', 'class="brand" href="#main"')
        template = template.replace("回到封面", "回到正文")
    css = _read_asset(CSS_PATH, "report.css")
    js = _read_asset(JS_PATH, "report.js")
    echarts = _read_asset(ECHARTS_PATH, "echarts.min.js")
    third_party_notices = _read_asset(NOTICES_PATH, "第三方许可")
    if len(echarts.strip()) < 1000:
        raise ValueError(f"ECharts 资源异常（{ECHARTS_PATH}）：文件过小，无法内嵌。请重新获取 echarts.min.js。")

    meta = _dict(safe.get("meta"))
    title = _text(meta.get("title")).strip() or "我的微信数据报告"
    doc_title = f"{title} · WeAnalyse {edition}特刊"

    mapping = {
        "DOC_TITLE": _esc(doc_title),
        "DESCRIPTION": _esc(_summary_sentence(safe)),
        "THIRD_PARTY_NOTICES": _esc(third_party_notices),
        "CSS": css,
        "NAV": _nav_html(safe, selected),
        "READER_BUTTON": (
            f'<a class="print-btn" href="{_esc(_reader_url(safe))}" target="_blank" rel="noopener">查看 / 搜索消息</a>'
            if _reader_url(safe) else ""
        ),
        "COVER": _cover_html(safe, selected) if "cover" in selected else "",
        "HIGHLIGHTS": _highlights_html(safe) if "highlights" in selected else "",
        "OVERVIEW": _overview_html(safe) if "overview" in selected else "",
        "TIME": _time_html(safe) if "time" in selected else "",
        "RELATIONS": _relations_html(safe) if "relations" in selected else "",
        "CONTENT": _content_html(safe) if "content" in selected else "",
        "METHOD": _method_html(safe) if "method" in selected else "",
        "FOOTER": _footer_html(safe, selected),
        "ECHARTS": echarts,
        "DATA": _json_for_script(safe),
        "JS": js,
    }

    def _replace(match: re.Match) -> str:
        key = match.group(1)
        if key in mapping:
            return mapping[key]
        return match.group(0)

    return _TOKEN_RE.sub(_replace, template)


def write_report(
    payload: dict,
    out_path: str | Path,
    *,
    sections: list[str] | tuple[str, ...] | set[str] | None = None,
) -> Path:
    """Write the rendered report as UTF-8 and return the resolved output Path.

    Parent directories are created when missing.  ``sections`` is forwarded
    to :func:`render_report` unchanged.
    """
    path = Path(out_path).expanduser()
    if path.exists() and path.is_dir():
        raise IsADirectoryError(f"报告输出路径是一个目录，请指定 HTML 文件路径：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    document = render_report(payload, sections=sections)
    path.write_text(document, encoding="utf-8", newline="\n")
    try:
        return path.resolve()
    except OSError:
        return path
