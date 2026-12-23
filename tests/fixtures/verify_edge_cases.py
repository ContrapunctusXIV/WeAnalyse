"""Edge-case browser verification for the WeAnalyse report renderer.

Builds synthetic payloads (single day, multi-year with 120 months, large 2026-scale
data with 944 conversations, empty payload) and checks in Chrome via Playwright:
no JS exceptions, no console errors, no external requests, no horizontal overflow.
Some illustrative screenshots are saved under examples/screenshots/edge/.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from weanalyse.report import write_report  # noqa: E402

CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
SAMPLE = ROOT / "tests" / "fixtures" / "sample_payload.json"
OUT = ROOT / "examples" / "screenshots" / "edge"


def r4(x: float) -> float:
    return round(x, 4)


def shift_year(iso: str) -> str:
    if isinstance(iso, str) and len(iso) >= 4 and iso[:4].isdigit():
        return str(int(iso[:4]) + 1) + iso[4:]
    return iso


def make_single_day(sample: dict) -> dict:
    p = copy.deepcopy(sample)
    p["meta"]["title"] = "我的微信 单日小样"
    p["meta"]["period"] = {
        "start": "2025-05-20",
        "end": "2025-05-20",
        "days": 1,
        "active_days": 1,
        "label": "2025 年 5 月 20 日",
    }
    p["meta"]["source"] = {"format": "weanalyse", "label": "单日样本", "note": "只覆盖一天 · 合成数据"}
    p["meta"]["generated_at"] = "2025-05-21T09:00:00+08:00"
    p["summary"] = {
        "total_messages": 380,
        "sent": 194,
        "received": 186,
        "unknown_direction": 0,
        "sent_ratio": r4(194 / 380),
        "system_messages": 0,
        "all_messages": 380,
        "active_days": 1,
        "days": 1,
        "active_days_ratio": 1.0,
        "conversations": 1,
        "friends": 1,
        "groups": 0,
        "official": 0,
        "avg_per_day": 380.0,
        "avg_per_active_day": 380.0,
        "text_messages": 260,
        "avg_text_length": 12.6,
        "total_text_chars": 3276,
        "media_messages": 120,
        "media_ratio": r4(120 / 380),
        "late_night_messages": 0,
        "late_night_ratio": 0.0,
        "busiest_hour": 22,
        "busiest_weekday": 1,
        "busiest_weekday_label": "周二",
        "peak_day": {"date": "2025-05-20", "count": 380},
        "longest_streak": {"start": "2025-05-20", "end": "2025-05-20", "days": 1},
    }
    p["highlights"] = [
        {
            "id": "peak-day",
            "kicker": "唯一的一天",
            "title": "5 月 20 日",
            "value": "380 条",
            "body": "只有一天的数据，也可以读出一段时光。",
            "tone": "coral",
        }
    ]
    hw = [[0] * 24 for _ in range(7)]
    hw[1][22] = 380
    p["time"] = {
        "daily": [{"date": "2025-05-20", "total": 380, "sent": 194, "received": 186}],
        "monthly": [{"month": "2025-05", "total": 380, "sent": 194, "received": 186}],
        "hourly": [
            {
                "hour": h,
                "total": (380 if h == 22 else 0),
                "sent": (194 if h == 22 else 0),
                "received": (186 if h == 22 else 0),
            }
            for h in range(24)
        ],
        "weekday": [
            {
                "weekday": w,
                "label": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][w],
                "total": (380 if w == 1 else 0),
                "sent": (194 if w == 1 else 0),
                "received": (186 if w == 1 else 0),
            }
            for w in range(7)
        ],
        "hour_weekday": hw,
    }
    p["relations"] = {
        "top_contacts": [
            {
                "name": "林夏",
                "messages": 380,
                "sent": 194,
                "received": 186,
                "share": 1.0,
                "active_days": 1,
                "last_active": "2025-05-20",
            }
        ],
        "top_groups": [],
        "group_speakers": [],
    }
    p["content"] = {
        "types": [
            {"kind": "text", "label": "文字", "count": 260, "share": r4(260 / 380)},
            {"kind": "sticker", "label": "表情", "count": 60, "share": r4(60 / 380)},
            {"kind": "image", "label": "图片", "count": 60, "share": r4(60 / 380)},
        ],
        "top_words": [{"word": "哈哈", "count": 20, "share": 0.1}, {"word": "好的", "count": 10, "share": 0.05}],
        "word_tokens_total": 200,
        "top_emojis": [{"name": "[捂脸]", "count": 12}, {"name": "[强]", "count": 6}],
        "top_stickers": [{"name": "猫猫探头", "count": 8}],
        "sticker_count": 60,
    }
    p["conversations"] = [
        {
            "name": "林夏",
            "kind": "friend",
            "messages": 380,
            "sent": 194,
            "received": 186,
            "share": 1.0,
            "active_days": 1,
            "last_active": "2025-05-20",
        }
    ]
    p["methodology"] = {"notes": ["单日样本：days = 1，活跃天数 = 1，日均 = 总消息数。"]}
    p["warnings"] = []
    return p


def make_multiyear(sample: dict) -> dict:
    p = copy.deepcopy(sample)
    p["meta"]["title"] = "我的微信 2016–2025 十年档案"
    p["meta"]["period"] = {
        "start": "2016-01-01",
        "end": "2025-12-31",
        "days": 3653,
        "active_days": 3000,
        "label": "2016 – 2025",
    }
    p["summary"]["days"] = 3653
    p["summary"]["active_days"] = 3000
    p["summary"]["active_days_ratio"] = r4(3000 / 3653)
    months = []
    for i in range(120):
        y, m = 2016 + i // 12, i % 12 + 1
        total = 500 + (i * 37) % 900
        sent = int(total * 0.46)
        months.append({"month": "%04d-%02d" % (y, m), "total": total, "sent": sent, "received": total - sent})
    p["time"]["monthly"] = months
    # Flat triples are accepted by both Python and JS matrix readers (margin-based detection).
    wd = p["time"]["weekday"]
    hw = p["time"]["hour_weekday"]
    p["time"]["hour_weekday"] = [[w, h, hw[w][h]] for w in range(7) for h in range(24)]
    # Make weekday labels purely data driven, but stable.
    assert wd
    return p


def make_large(sample: dict) -> dict:
    p = copy.deepcopy(sample)
    total = 237549
    f = total / 24318.0
    def s(v):
        return max(1, int(round(v * f)))
    p["meta"]["title"] = "我的微信 2026 年度报告"
    p["meta"]["period"] = {
        "start": "2026-01-01",
        "end": "2026-12-31",
        "days": 365,
        "active_days": 342,
        "label": "2026 年",
    }
    p["meta"]["generated_at"] = "2026-12-31T23:30:00+08:00"
    p["meta"]["source"] = {
        "format": "wechat4-local",
        "label": "本机微信 4.x · 压力样本",
        "note": "合成压力数据：237,549 条、944 个会话，仅用于验证大数与排版",
    }
    p["summary"] = {
        "total_messages": total,
        "sent": s(11206),
        "received": total - s(11206),
        "unknown_direction": 0,
        "sent_ratio": r4(s(11206) / total),
        "system_messages": s(642),
        "all_messages": total + s(642),
        "active_days": 342,
        "days": 365,
        "active_days_ratio": r4(342 / 365),
        "conversations": 944,
        "friends": 800,
        "groups": 130,
        "official": 14,
        "avg_per_day": r4(total / 365),
        "avg_per_active_day": r4(total / 342),
        "text_messages": s(15802),
        "avg_text_length": 12.6,
        "total_text_chars": s(199105),
        "media_messages": total - s(15802),
        "media_ratio": r4((total - s(15802)) / total),
        "late_night_messages": s(1708),
        "late_night_ratio": r4(s(1708) / total),
        "busiest_hour": 22,
        "busiest_weekday": 1,
        "busiest_weekday_label": "周二",
        "peak_day": {"date": "2026-05-20", "count": s(380)},
        "longest_streak": {"start": "2026-03-01", "end": "2026-03-21", "days": 21},
    }
    p["highlights"] = [
        {
            "id": "big",
            "kicker": "六位数的压力样本",
            "title": "237,549 条",
            "value": "944 个会话",
            "body": "用于验证七位数以内的排版、944 个会话的大 payload、以及 2026 年文案。",
            "tone": "coral",
        }
    ]
    for row in p["time"]["daily"]:
        row["date"] = shift_year(row["date"])
        row["total"] = s(row["total"])
        row["sent"] = s(row["sent"])
        row["received"] = max(0, row["total"] - row["sent"])
    for row in p["time"]["monthly"]:
        row["month"] = shift_year(row["month"])
        row["total"] = s(row["total"])
        row["sent"] = s(row["sent"])
        row["received"] = max(0, row["total"] - row["sent"])
    for row in p["time"]["hourly"]:
        row["total"] = s(row["total"])
        row["sent"] = s(row["sent"])
        row["received"] = max(0, row["total"] - row["sent"])
    for row in p["time"]["weekday"]:
        row["total"] = s(row["total"])
        row["sent"] = s(row["sent"])
        row["received"] = max(0, row["total"] - row["sent"])
    p["time"]["hour_weekday"] = [[s(cell) for cell in row] for row in p["time"]["hour_weekday"]]
    for row in p["relations"]["top_contacts"]:
        row["messages"] = s(row["messages"])
        row["sent"] = s(row["sent"])
        row["received"] = s(row["received"])
        row["share"] = r4(row["messages"] / total)
        row["last_active"] = shift_year(row["last_active"])
    for row in p["relations"]["top_groups"]:
        row["messages"] = s(row["messages"])
        row["sent"] = s(row["sent"])
        row["received"] = s(row["received"])
        row["share"] = r4(row["messages"] / total)
        row["last_active"] = shift_year(row["last_active"])
    for g in p["relations"]["group_speakers"]:
        g["total"] = s(g["total"])
        for sp in g["speakers"]:
            sp["messages"] = s(sp["messages"])
            sp["share"] = r4(sp["messages"] / g["total"])
    types = p["content"]["types"]
    for t in types:
        t["count"] = s(t["count"])
    diff = total - sum(t["count"] for t in types)
    types[0]["count"] += diff
    for t in types:
        t["share"] = r4(t["count"] / total)
    p["content"]["word_tokens_total"] = s(62150)
    for w in p["content"]["top_words"]:
        w["count"] = s(w["count"])
        w["share"] = r4(w["count"] / p["content"]["word_tokens_total"])
    for e in p["content"]["top_emojis"]:
        e["count"] = s(e["count"])
    for st in p["content"]["top_stickers"]:
        st["count"] = s(st["count"])
    p["content"]["sticker_count"] = s(1626)
    convs = []
    for i, c in enumerate(p["conversations"]):
        c = copy.deepcopy(c)
        c["messages"] = s(c["messages"])
        c["sent"] = s(c["sent"])
        c["received"] = s(c["received"])
        c["share"] = r4(c["messages"] / total)
        c["last_active"] = shift_year(c["last_active"])
        convs.append(c)
    for i in range(len(convs), 944):
        convs.append(
            {
                "name": "会话 %03d" % (i + 1),
                "kind": ("group" if i % 7 == 0 else "friend"),
                "messages": 100 + (i % 50),
                "sent": 46,
                "received": 54,
                "share": 0.0004,
                "active_days": 10,
                "last_active": "2026-12-20",
            }
        )
    p["conversations"] = convs
    p["methodology"] = {
        "notes": ["压力样本：237,549 条消息、944 个会话、2026 年数据。仅用于验证大数排版与性能，不是真实聊天。"]
    }
    p["warnings"] = ["这是合成压力样本，不是真实聊天数据。"]
    return p


def check_page(page, url: str, expect_charts: int, expect_hidden_highlights: bool) -> dict:
    errors: list[str] = []
    console_errors: list[str] = []
    requests: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: requests.append(r.url))
    page.goto(url, wait_until="load")
    page.wait_for_timeout(1500)
    got = page.evaluate(
        """(expectCharts) => {
            const report = window.__weanalyseReport || {errors: ['missing report object']};
            return {
                reportErrors: report.errors || [],
                charts: document.querySelectorAll('[data-chart-ready]').length,
                scrollWidth: document.documentElement.scrollWidth,
                clientWidth: document.documentElement.clientWidth,
                highlightsHidden: document.getElementById('highlights') ? document.getElementById('highlights').hidden : null,
                words: document.querySelectorAll('.word-cloud__word').length,
                calendarDays: document.querySelectorAll('.cal-cell:not(.cal-cell--empty)').length,
                bodyText: document.body.innerText.length,
                chartLabels: Array.from(document.querySelectorAll('.kpi__value')).slice(0, 3).map((el) => el.textContent.trim())
            };
        }""",
        expect_charts,
    )
    got["pageErrors"] = errors
    got["consoleErrors"] = console_errors
    got["externalRequests"] = sorted(
        {u for u in requests if not (u.startswith("file:") or u.startswith("data:") or u.startswith("about:"))}
    )
    got["ok"] = (
        not got["reportErrors"]
        and not errors
        and not console_errors
        and not got["externalRequests"]
        and got["scrollWidth"] <= got["clientWidth"] + 1
        and got["charts"] == expect_charts
        and got["highlightsHidden"] == expect_hidden_highlights
    )
    return got


def main() -> int:
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
    tmp = Path(tempfile.mkdtemp(prefix="weanalyse-edge-"))
    payloads = {
        "empty": {},
        "single": make_single_day(sample),
        "multiyear": make_multiyear(sample),
        "large": make_large(sample),
    }
    results = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROME), headless=True)
        for name, payload in payloads.items():
            report_path = write_report(payload, tmp / name / "report.html")
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            expect_charts = 0 if name == "empty" else 5
            got = check_page(page, report_path.as_uri(), expect_charts, name in ("empty",))
            results[name] = got
            print(
                name,
                "ok=",
                got["ok"],
                "charts=",
                got["charts"],
                "scroll=",
                got["scrollWidth"],
                "/",
                got["clientWidth"],
                "words=",
                got["words"],
                "cal=",
                got["calendarDays"],
                "reportErrors=",
                got["reportErrors"],
                "pageErrors=",
                got["pageErrors"],
                "consoleErrors=",
                got["consoleErrors"],
                "external=",
                got["externalRequests"],
            )
            if name == "large":
                page.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
                page.wait_for_timeout(200)
                page.screenshot(path=str(out / "large-hero.png"), animations="disabled")
            if name == "multiyear":
                page.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
                page.wait_for_timeout(200)
                page.screenshot(path=str(out / "multiyear-hero.png"), animations="disabled")
                page.evaluate(
                    "() => { const el = document.getElementById('time'); window.scrollTo({top: el.getBoundingClientRect().top + window.scrollY - 80, left: 0, behavior: 'instant'}); }"
                )
                page.wait_for_timeout(300)
                page.screenshot(path=str(out / "multiyear-time.png"), animations="disabled")
            if name == "single":
                page.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
                page.wait_for_timeout(200)
                page.screenshot(path=str(out / "single-day-hero.png"), animations="disabled")
            ctx.close()
        browser.close()
    (out / "verification.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    all_ok = all(r["ok"] for r in results.values())
    print("ALL OK:", all_ok)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
