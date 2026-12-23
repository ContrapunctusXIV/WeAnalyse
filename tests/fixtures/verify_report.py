"""Render the sample payload and verify the report with Playwright + system Chrome.

Usage (from the repository root):
    python tests/fixtures/verify_report.py [--payload PATH] [--out DIR]

Produces:
  * examples/screenshots/*.png — 1440x900 desktop section views, 390x844 mobile
    views, and (best-effort) full-page captures.
  * examples/screenshots/verification.json — console errors, failed requests,
    chart counts and layout measurements.

The script only reads the local payload and writes local screenshots.  The
browser is opened at a file:// URL; no server is started.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from weanalyse.report import write_report  # noqa: E402

CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
DEFAULT_PAYLOAD = ROOT / "tests" / "fixtures" / "sample_payload.json"
DEFAULT_OUT = ROOT / "examples" / "screenshots"

DESKTOP_SECTIONS = [
    ("02-overview.png", "#overview"),
    ("03-time.png", "#time"),
    ("04-relations.png", "#relations"),
    ("05-content.png", "#content"),
    ("06-method.png", "#method"),
]
DESKTOP_EXTRAS = [
    ("01b-highlights.png", "#highlights"),
    ("02b-overview-monthly.png", "#monthly-figure"),
    ("03b-time-calendar.png", "#calendar-figure"),
    ("03c-time-heatmap.png", "#heatmap-figure"),
    ("03d-time-rhythm.png", "#hourly-title"),
    ("04b-relations-speakers.png", "#speakers-title"),
    ("05b-content-types.png", "#types-figure"),
    ("05c-content-words.png", "#words-figure"),
    ("05d-content-emoji.png", "#emoji-figure"),
    ("06b-method-notes.png", "#method-title"),
    ("06c-method-warnings.png", ".warnings"),
]
MOBILE_SECTIONS = [
    ("mobile.png", "#cover"),
    ("mobile-overview.png", "#overview"),
    ("mobile-time.png", "#time"),
    ("mobile-relations.png", "#relations"),
    ("mobile-content.png", "#content"),
    ("mobile-method.png", "#method"),
]


def scroll_to(page, selector: str, offset: int) -> None:
    page.evaluate(
        """(sel) => {
            const el = document.querySelector(sel);
            if (!el) return;
            const top = el.getBoundingClientRect().top + window.scrollY - 80;
            window.scrollTo({top: Math.max(0, top), left: 0, behavior: 'instant'});
        }""",
        selector,
    )
    page.wait_for_timeout(260)


def collect(page, console_msgs, page_errors, requests, failed):
    result = page.evaluate(
        """() => {
            const report = window.__weanalyseReport || {errors: []};
            const q = (s) => document.querySelectorAll(s).length;
            const navLinks = Array.from(document.querySelectorAll('.nav__link'));
            const navTargets = navLinks.map((a) => {
                const href = a.getAttribute('href') || '';
                const target = href.charAt(0) === '#' ? document.getElementById(href.slice(1)) : null;
                return {href, exists: !!target, hidden: !!(target && target.hidden)};
            });
            const charts = Array.from(document.querySelectorAll('[data-chart-ready]')).map((el) => el.id);
            const cal = document.querySelectorAll('.cal-cell:not(.cal-cell--empty)').length;
            return {
                title: document.title,
                lang: document.documentElement.lang,
                reportErrors: report.errors || [],
                chartCount: charts.length,
                charts: charts,
                wordCount: q('.word-cloud__word'),
                calendarDays: cal,
                heatmapCells: q('#chart-heatmap canvas'),
                highlights: q('.highlight'),
                contacts: q('.contact'),
                groups: q('.group-item'),
                speakerCards: q('.speaker-card'),
                legendItems: q('.type-legend__item'),
                emojiItems: q('.emoji'),
                stickerItems: q('.sticker'),
                navTargets: navTargets,
                scrollWidth: document.documentElement.scrollWidth,
                clientWidth: document.documentElement.clientWidth,
                scrollHeight: document.documentElement.scrollHeight,
                innerWidth: window.innerWidth,
                bodyTextLength: document.body.innerText.length,
                wordCloudWords: q('.word-cloud__word'),
                hasEcharts: !!window.echarts,
                echartsVersion: window.echarts ? window.echarts.version : null,
                calendarHintHidden: (() => { const h = document.getElementById('calendar-hint'); return h ? h.hidden : null; })(),
                calendarScrollWidth: (() => { const s = document.getElementById('calendar-scroll'); return s ? s.scrollWidth : null; })(),
                calendarClientWidth: (() => { const s = document.getElementById('calendar-scroll'); return s ? s.clientWidth : null; })(),
                monthlyDataZoom: (() => {
                    try {
                        const c = window.echarts && window.echarts.getInstanceByDom(document.getElementById('chart-monthly'));
                        return c ? (c.getOption().dataZoom || []).length : 0;
                    } catch (e) { return -1; }
                })(),
                monthlySeries: (() => {
                    try {
                        const c = window.echarts && window.echarts.getInstanceByDom(document.getElementById('chart-monthly'));
                        return c ? (c.getOption().series || []).length : 0;
                    } catch (e) { return -1; }
                })(),
                headingCounts: (() => {
                    const out = {};
                    document.querySelectorAll('h1,h2,h3,h4').forEach((h) => { out[h.tagName] = (out[h.tagName] || 0) + 1; });
                    return out;
                })(),
                overflowingElements: (() => {
                    const out = [];
                    document.querySelectorAll('body *').forEach((el) => {
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.right > window.innerWidth + 2 && getComputedStyle(el).position !== 'fixed') {
                            const cls = el.className && el.className.baseVal !== undefined ? el.className.baseVal : (el.className || '');
                            out.push({tag: el.tagName, id: el.id || '', cls: String(cls).slice(0, 80), right: Math.round(r.right), width: Math.round(r.width)});
                        }
                    });
                    return out.slice(0, 12);
                })()
            };
        }"""
    )
    result["consoleErrors"] = [m for m in console_msgs if m.get("type") == "error"]
    result["consoleWarnings"] = [m for m in console_msgs if m.get("type") == "warning"]
    result["pageErrors"] = page_errors
    result["failedRequests"] = failed
    result["requests"] = sorted(set(requests))
    result["externalRequests"] = sorted(
        {u for u in requests if not (u.startswith("file:") or u.startswith("data:") or u.startswith("about:"))}
    )
    return result


def run(args) -> int:
    from playwright.sync_api import sync_playwright

    payload = json.loads(Path(args.payload).read_text(encoding="utf-8"))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="weanalyse-report-verify-"))
    report_path = write_report(payload, tmp_dir / "report.html")
    url = report_path.as_uri()

    console_msgs, page_errors, requests, failed = [], [], [], []
    evidence: dict = {"report": str(report_path), "url": url, "payload": str(Path(args.payload).resolve())}

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(CHROME), headless=True)

        # ---- desktop 1440 x 900 ----
        context = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = context.new_page()
        page.on("console", lambda m: console_msgs.append({"type": m.type, "text": m.text}))
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("request", lambda r: requests.append(r.url))
        page.on("requestfailed", lambda r: failed.append({"url": r.url, "failure": r.failure}))
        page.goto(url, wait_until="load")
        try:
            page.wait_for_function(
                "() => window.__weanalyseReport && document.querySelectorAll('[data-chart-ready]').length >= 5",
                timeout=20000,
            )
        except Exception as exc:  # noqa: BLE001
            page_errors.append("wait_for_charts: " + repr(exc))
        page.wait_for_timeout(1400)
        page.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
        page.wait_for_timeout(120)
        page.screenshot(path=str(out_dir / "01-hero.png"), animations="disabled")
        for name, selector in DESKTOP_SECTIONS + DESKTOP_EXTRAS:
            scroll_to(page, selector, 80)
            page.screenshot(path=str(out_dir / name), animations="disabled")
        # best-effort full page capture (can exceed Chromium's texture limits on very tall pages)
        try:
            page.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
            page.wait_for_timeout(200)
            page.screenshot(
                path=str(out_dir / "00-full-desktop.png"), full_page=True, animations="disabled", timeout=30000
            )
            evidence["fullDesktop"] = True
        except Exception as exc:  # noqa: BLE001
            evidence["fullDesktop"] = "failed: " + str(exc)[:200]
        evidence["desktopPrePrint"] = collect(page, console_msgs, page_errors, requests, failed)

        # print-media verification (print stylesheet is part of the contract)
        try:
            page.emulate_media(media="print")
            page.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
            page.wait_for_timeout(350)
            evidence["print"] = page.evaluate(
                """() => {
                    const shown = (sel) => {
                        const el = document.querySelector(sel);
                        if (!el) return false;
                        const cs = getComputedStyle(el);
                        return !el.hidden && cs.display !== 'none' && cs.visibility !== 'hidden' && el.getClientRects().length > 0;
                    };
                    return {
                        mastheadHidden: !shown('.masthead'),
                        navHidden: !shown('.nav'),
                        progressHidden: !shown('.reading-progress'),
                        printButtonHidden: !shown('.print-btn'),
                        footerVisible: shown('.site-footer'),
                        scrollWidth: document.documentElement.scrollWidth,
                        clientWidth: document.documentElement.clientWidth,
                        pageBreakBeforeChapters: (() => {
                            const style = Array.from(document.styleSheets).some((s) => {
                                try { return Array.from(s.cssRules || []).some((r) => r.cssText && r.cssText.includes('break-before') && r.cssText.includes('page')); }
                                catch (e) { return false; }
                            });
                            return style;
                        })()
                    };
                }"""
            )
            page.screenshot(path=str(out_dir / "print-preview.png"), animations="disabled")
            page.emulate_media(media="screen")
            page.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
            page.wait_for_timeout(250)
        except Exception as exc:  # noqa: BLE001
            evidence["print"] = "failed: " + str(exc)[:300]
            try:
                page.emulate_media(media="screen")
            except Exception:  # noqa: BLE001
                pass
        evidence["desktop"] = collect(page, console_msgs, page_errors, requests, failed)
        context.close()

        # ---- mobile 390 x 844 ----
        console_msgs2, page_errors2, requests2, failed2 = [], [], [], []
        context2 = browser.new_context(
            viewport={"width": 390, "height": 844}, device_scale_factor=1, is_mobile=True, has_touch=True
        )
        page2 = context2.new_page()
        page2.on("console", lambda m: console_msgs2.append({"type": m.type, "text": m.text}))
        page2.on("pageerror", lambda e: page_errors2.append(str(e)))
        page2.on("request", lambda r: requests2.append(r.url))
        page2.on("requestfailed", lambda r: failed2.append({"url": r.url, "failure": r.failure}))
        page2.goto(url, wait_until="load")
        try:
            page2.wait_for_function(
                "() => window.__weanalyseReport && document.querySelectorAll('[data-chart-ready]').length >= 5",
                timeout=20000,
            )
        except Exception as exc:  # noqa: BLE001
            page_errors2.append("wait_for_charts: " + repr(exc))
        page2.wait_for_timeout(1400)
        page2.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
        page2.wait_for_timeout(120)
        for name, selector in MOBILE_SECTIONS:
            scroll_to(page2, selector, 64)
            page2.screenshot(path=str(out_dir / name), animations="disabled")
        try:
            page2.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
            page2.wait_for_timeout(200)
            page2.screenshot(
                path=str(out_dir / "mobile-full.png"), full_page=True, animations="disabled", timeout=30000
            )
            evidence["fullMobile"] = True
        except Exception as exc:  # noqa: BLE001
            evidence["fullMobile"] = "failed: " + str(exc)[:200]
        evidence["mobile"] = collect(page2, console_msgs2, page_errors2, requests2, failed2)
        context2.close()

        # ---- 360 px minimum-width smoke ----
        context_tiny = browser.new_context(viewport={"width": 360, "height": 800}, device_scale_factor=1, is_mobile=True, has_touch=True)
        page_tiny = context_tiny.new_page()
        tiny_page_errors: list[str] = []
        tiny_console_errors: list[str] = []
        page_tiny.on("pageerror", lambda e: tiny_page_errors.append(str(e)))
        page_tiny.on("console", lambda m: tiny_console_errors.append(m.text) if m.type == "error" else None)
        page_tiny.goto(url, wait_until="load")
        try:
            page_tiny.wait_for_function(
                "() => window.__weanalyseReport && document.querySelectorAll('[data-chart-ready]').length >= 5",
                timeout=20000,
            )
        except Exception as exc:  # noqa: BLE001
            tiny_page_errors.append("wait_for_charts: " + repr(exc))
        page_tiny.wait_for_timeout(900)
        page_tiny.evaluate("() => window.scrollTo({top: 0, left: 0, behavior: 'instant'})")
        page_tiny.wait_for_timeout(150)
        tiny_metrics = page_tiny.evaluate(
            """() => ({
                scrollWidth: document.documentElement.scrollWidth,
                clientWidth: document.documentElement.clientWidth,
                chartCount: document.querySelectorAll('[data-chart-ready]').length,
                reportErrors: (window.__weanalyseReport || {errors: []}).errors,
                wordCount: document.querySelectorAll('.word-cloud__word').length
            })"""
        )
        tiny_metrics["pageErrors"] = tiny_page_errors
        tiny_metrics["consoleErrors"] = tiny_console_errors
        evidence["tiny"] = tiny_metrics
        page_tiny.screenshot(path=str(out_dir / "mobile-360.png"), animations="disabled")
        context_tiny.close()

        # ---- reduced motion smoke ----
        context3 = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        page3 = context3.new_page()
        errs3: list[str] = []
        page3.on("pageerror", lambda e: errs3.append(str(e)))
        page3.goto(url, wait_until="load")
        page3.wait_for_timeout(900)
        evidence["reducedMotion"] = page3.evaluate(
            "() => ({errors: (window.__weanalyseReport || {errors: []}).errors, charts: document.querySelectorAll('[data-chart-ready]').length})"
        )
        evidence["reducedMotion"]["pageErrors"] = errs3
        context3.close()
        browser.close()

    evidence["ok"] = (
        not evidence["desktop"]["consoleErrors"]
        and not evidence["desktop"]["pageErrors"]
        and not evidence["desktop"]["failedRequests"]
        and not evidence["desktop"]["externalRequests"]
        and not evidence["desktop"]["reportErrors"]
        and not evidence["mobile"]["consoleErrors"]
        and not evidence["mobile"]["pageErrors"]
        and not evidence["mobile"]["failedRequests"]
        and not evidence["mobile"]["externalRequests"]
        and not evidence["mobile"]["reportErrors"]
        and not evidence["tiny"]["pageErrors"]
        and not evidence["tiny"]["consoleErrors"]
        and not evidence["tiny"]["reportErrors"]
        and evidence["tiny"]["scrollWidth"] <= evidence["tiny"]["clientWidth"] + 1
    )
    (out_dir / "verification.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

    d = evidence["desktop"]
    m = evidence["mobile"]
    print(
        "desktop: charts=%s words=%s cal=%s errors=%s pageErrors=%s consoleErrors=%s extRequests=%s"
        % (
            d.get("chartCount"),
            d.get("wordCount"),
            d.get("calendarDays"),
            len(d.get("reportErrors", [])),
            len(d.get("pageErrors", [])),
            len(d.get("consoleErrors", [])),
            len(d.get("externalRequests", [])),
        )
    )
    print(
        "desktop overflow: scrollWidth=%s clientWidth=%s scrollHeight=%s bodyText=%s"
        % (d.get("scrollWidth"), d.get("clientWidth"), d.get("scrollHeight"), d.get("bodyTextLength"))
    )
    print(
        "mobile: charts=%s words=%s cal=%s scrollWidth=%s clientWidth=%s scrollHeight=%s"
        % (
            m.get("chartCount"),
            m.get("wordCount"),
            m.get("calendarDays"),
            m.get("scrollWidth"),
            m.get("clientWidth"),
            m.get("scrollHeight"),
        )
    )
    print(
        "mobile errors: report=%s page=%s console=%s external=%s"
        % (
            len(m.get("reportErrors", [])),
            len(m.get("pageErrors", [])),
            len(m.get("consoleErrors", [])),
            len(m.get("externalRequests", [])),
        )
    )
    print("tiny360: scrollWidth=%s clientWidth=%s charts=%s" % (
        evidence["tiny"].get("scrollWidth"), evidence["tiny"].get("clientWidth"), evidence["tiny"].get("chartCount")))
    print("reducedMotion:", evidence.get("reducedMotion"))
    if d.get("reportErrors"):
        print("REPORT ERRORS:", json.dumps(d["reportErrors"], ensure_ascii=False))
    if d.get("pageErrors"):
        print("PAGE ERRORS:", json.dumps(d["pageErrors"], ensure_ascii=False)[:1500])
    if d.get("consoleErrors"):
        print("CONSOLE ERRORS:", json.dumps(d["consoleErrors"], ensure_ascii=False)[:1500])
    print("screenshots:", str(out_dir))
    print("ok:", evidence["ok"])
    return 0 if evidence["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify WeAnalyse report with Playwright")
    parser.add_argument("--payload", default=str(DEFAULT_PAYLOAD))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
