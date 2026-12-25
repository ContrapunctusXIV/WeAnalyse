/* WeAnalyse 2.0 — offline annual report interactions.
   No external requests, no telemetry. All user-provided text is written with
   textContent; the few tooltip HTML strings escape every dynamic value. */
(function () {
  'use strict';

  var reports = { errors: [] };
  window.__weanalyseReport = reports;

  var dataNode = document.getElementById('weanalyse-data');
  var RAW = {};
  try {
    RAW = JSON.parse((dataNode && dataNode.textContent) || '{}') || {};
  } catch (err) {
    RAW = {};
    reports.errors.push('parse: ' + (err && err.message ? err.message : String(err)));
  }

  function obj(v) { return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
  function arr(v) { return Array.isArray(v) ? v : []; }
  function num(v) {
    if (typeof v === 'number') return isFinite(v) ? v : 0;
    if (typeof v === 'string') { var n = parseFloat(v.replace(/,/g, '')); return isFinite(n) ? n : 0; }
    return 0;
  }
  function str(v) { return v === null || v === undefined ? '' : String(v); }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  function run(label, fn) {
    try { fn(); } catch (err) {
      reports.errors.push(label + ': ' + (err && err.message ? err.message : String(err)));
    }
  }

  var COLORS = {
    coral: '#bf4b32', coralDeep: '#963923', jade: '#3f6f60', jadeDeep: '#2d5548',
    gold: '#a67c3a', sky: '#406a86', ink: '#211d17', ink2: '#3a342b',
    muted: '#6d6454', faint: '#8c8270', paper: '#f2ecdf', paper2: '#faf6ec',
    line: 'rgba(33,29,23,.14)', line2: 'rgba(33,29,23,.27)'
  };
  var FONT_BODY = '"Noto Sans SC","Microsoft YaHei","PingFang SC","Hiragino Sans GB",sans-serif';
  var FONT_LATIN = 'Georgia,"Times New Roman","Noto Serif SC","Songti SC",serif';
  var FONT_DISPLAY = '"Noto Serif SC","Source Han Serif SC","Songti SC","STSong","SimSun",Georgia,serif';
  var reducedMotion = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  var ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  function escHtml(value) { return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) { return ESC_MAP[ch]; }); }
  function fmtInt(value) { return String(Math.round(num(value))).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function pct(value, digits) {
    var d = digits == null ? 1 : digits;
    return (num(value) * 100).toFixed(d) + '%';
  }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function hourRange(hour) { return hour >= 23 ? '23:00–24:00' : pad2(hour) + ':00–' + pad2(hour + 1) + ':00'; }

  var DAY_MS = 86400000;
  function parseISODate(value) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(str(value));
    if (!m) return null;
    var y = +m[1], mo = +m[2], d = +m[3];
    var dt = new Date(Date.UTC(y, mo - 1, d));
    if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null;
    return dt;
  }
  function isoOfDate(dt) { return dt.toISOString().slice(0, 10); }
  function addDays(dt, n) { return new Date(dt.getTime() + n * DAY_MS); }
  function dateLabel(iso, withYear) {
    var dt = parseISODate(iso);
    if (!dt) return str(iso);
    if (withYear) return dt.getUTCFullYear() + ' 年 ' + (dt.getUTCMonth() + 1) + ' 月 ' + dt.getUTCDate() + ' 日';
    return (dt.getUTCMonth() + 1) + ' 月 ' + dt.getUTCDate() + ' 日';
  }
  function monthLabel(key, longForm) {
    var m = /^(\d{4})-(\d{2})$/.exec(str(key));
    if (!m) return str(key);
    if (longForm) return m[1] + ' 年 ' + (+m[2]) + ' 月';
    return (+m[2]) + ' 月';
  }
  function monthAxisLabel(key, multi) {
    var m = /^(\d{4})-(\d{2})$/.exec(str(key));
    if (!m) return str(key);
    if (multi) return m[1].slice(2) + '.' + m[2];
    return (+m[2]) + ' 月';
  }
  function isMultiYear() {
    var period = obj(obj(RAW.meta).period);
    var s = str(period.start).slice(0, 4), e = str(period.end).slice(0, 4);
    if (/^\d{4}$/.test(s) && /^\d{4}$/.test(e)) return s !== e;
    var d = getDaily();
    return !!(d.length && d[0].date.slice(0, 4) !== d[d.length - 1].date.slice(0, 4));
  }

  function isYearScope() {
    var period = obj(obj(RAW.meta).period);
    var start = parseISODate(period.start), end = parseISODate(period.end);
    return !!(start && end && start.getUTCFullYear() === end.getUTCFullYear()
      && start.getUTCMonth() === 0 && start.getUTCDate() === 1
      && end.getUTCMonth() === 11 && end.getUTCDate() === 31);
  }

  /* ------------------------------ data readers ------------------------------ */

  function getDaily() {
    var map = {};
    arr(obj(RAW.time).daily).forEach(function (it) {
      if (!it || typeof it !== 'object') return;
      var dt = parseISODate(it.date);
      if (!dt) return;
      var key = isoOfDate(dt);
      map[key] = { date: key, total: Math.round(num(it.total)), sent: Math.round(num(it.sent)), received: Math.round(num(it.received)) };
    });
    return Object.keys(map).sort().map(function (k) { return map[k]; });
  }

  function getMonthly() {
    var map = {};
    arr(obj(RAW.time).monthly).forEach(function (it) {
      if (!it || typeof it !== 'object') return;
      var m = /^(\d{4})-(\d{1,2})/.exec(str(it.month));
      if (!m) return;
      var mo = +m[2];
      if (mo < 1 || mo > 12) return;
      var key = m[1] + '-' + pad2(mo);
      map[key] = { month: key, total: Math.round(num(it.total)), sent: Math.round(num(it.sent)), received: Math.round(num(it.received)) };
    });
    if (!Object.keys(map).length) {
      getDaily().forEach(function (day) {
        var key = day.date.slice(0, 7);
        if (!map[key]) map[key] = { month: key, total: 0, sent: 0, received: 0 };
        map[key].total += day.total; map[key].sent += day.sent; map[key].received += day.received;
      });
    }
    return Object.keys(map).sort().map(function (k) { return map[k]; });
  }

  function getHourly() {
    var raw = arr(obj(RAW.time).hourly);
    if (!raw.length) return [];
    var map = {};
    raw.forEach(function (it) {
      if (!it || typeof it !== 'object') return;
      var h = Math.round(num(it.hour));
      if (h < 0 || h > 23) return;
      map[h] = { hour: h, total: Math.round(num(it.total)), sent: Math.round(num(it.sent)), received: Math.round(num(it.received)) };
    });
    var out = [];
    for (var h = 0; h < 24; h++) out.push(map[h] || { hour: h, total: 0, sent: 0, received: 0 });
    return out;
  }

  function getWeekday() {
    var raw = arr(obj(RAW.time).weekday);
    if (!raw.length) return [];
    var fallback = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
    var map = {};
    raw.forEach(function (it) {
      if (!it || typeof it !== 'object') return;
      var w = Math.round(num(it.weekday));
      if (w < 0 || w > 6) return;
      map[w] = { weekday: w, label: str(it.label).trim() || fallback[w], total: Math.round(num(it.total)), sent: Math.round(num(it.sent)), received: Math.round(num(it.received)) };
    });
    var out = [];
    for (var w = 0; w < 7; w++) out.push(map[w] || { weekday: w, label: fallback[w], total: 0, sent: 0, received: 0 });
    return out;
  }

  function getHourWeekday() {
    var time = obj(RAW.time);
    var zeros = []; for (var z = 0; z < 7; z++) zeros.push([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
    var raw = time.hour_weekday;
    if (!Array.isArray(raw) || !raw.length) return zeros;
    function isNum(v) { return typeof v === 'number' ? isFinite(v) : (typeof v === 'string' && v.trim() !== '' && isFinite(Number(v))); }
    if (raw.length === 7 && raw.every(function (r) { return Array.isArray(r) && r.length === 24 && r.every(isNum); })) {
      return raw.map(function (r) { return r.map(function (v) { return Math.round(num(v)); }); });
    }
    if (raw.length === 24 && raw.every(function (r) { return Array.isArray(r) && r.length === 7 && r.every(isNum); })) {
      var transposed = []; for (var tw = 0; tw < 7; tw++) { transposed.push([]); for (var th = 0; th < 24; th++) transposed[tw].push(Math.round(num(raw[th][tw]))); }
      return transposed;
    }
    var a = zeros.map(function (r) { return r.slice(); });
    var b = zeros.map(function (r) { return r.slice(); });
    raw.forEach(function (it) {
      if (!Array.isArray(it) || it.length < 3) return;
      var first = num(it[0]), second = num(it[1]), value = num(it[2]);
      var fi = Math.round(first), si = Math.round(second);
      if (fi >= 0 && fi <= 6 && si >= 0 && si <= 23) a[fi][si] += value;
      if (fi >= 0 && fi <= 23 && si >= 0 && si <= 6) b[si][fi] += value;
    });
    var hourly = getHourly(), weekday = getWeekday();
    var wdTarget = weekday.length ? weekday.map(function (r) { return r.total; }) : [];
    var hrTarget = hourly.length ? hourly.map(function (r) { return r.total; }) : [];
    function score(matrix) {
      var s = 0;
      if (wdTarget.length) for (var w = 0; w < 7; w++) { var rs = 0; for (var h = 0; h < 24; h++) rs += matrix[w][h]; s += Math.abs(rs - wdTarget[w]); }
      if (hrTarget.length) for (var h2 = 0; h2 < 24; h2++) { var cs = 0; for (var w2 = 0; w2 < 7; w2++) cs += matrix[w2][h2]; s += Math.abs(cs - hrTarget[h2]); }
      return s;
    }
    var chosen = score(a) <= score(b) ? a : b;
    return chosen.map(function (r) { return r.map(function (v) { return Math.round(v); }); });
  }

  function getTypes() {
    var map = {};
    arr(obj(RAW.content).types).forEach(function (it) {
      if (!it || typeof it !== 'object') return;
      var kind = str(it.kind).trim() || 'other';
      var count = Math.round(num(it.count));
      var share = num(it.share);
      map[kind] = map[kind] || { kind: kind, label: str(it.label).trim() || kind, count: 0, share: 0, sawShare: false };
      map[kind].count += count;
      if (it.share !== undefined && it.share !== null) { map[kind].share = share; map[kind].sawShare = true; }
      if (str(it.label).trim()) map[kind].label = str(it.label).trim();
    });
    return Object.keys(map).map(function (k) { return map[k]; }).sort(function (x, y) { return y.count - x.count; });
  }

  function getWords() {
    var raw = arr(obj(RAW.content).top_words);
    var totalTokens = num(obj(RAW.content).word_tokens_total);
    var out = [];
    raw.forEach(function (it) {
      if (!it || typeof it !== 'object') return;
      var word = str(it.word).trim();
      if (!word) return;
      out.push({ word: word, count: Math.round(num(it.count)), share: num(it.share) || (totalTokens ? num(it.count) / totalTokens : 0) });
    });
    out.sort(function (a, b) { return b.count - a.count || a.word.localeCompare(b.word); });
    return out;
  }

  function getTotal() {
    var total = num(obj(RAW.summary).total_messages);
    if (total) return total;
    var daily = getDaily();
    return daily.reduce(function (s, r) { return s + r.total; }, 0);
  }

  /* -------------------------------- helpers --------------------------------- */

  function setText(id, text) { var el = document.getElementById(id); if (el) el.textContent = text; }

  function chartUnavailable(elId, emptyId) {
    var el = document.getElementById(elId);
    if (el) el.hidden = true;
    var empty = emptyId ? document.getElementById(emptyId) : null;
    if (empty) empty.hidden = false;
  }

  function applyCommonTooltip(extra) {
    var base = {
      backgroundColor: COLORS.ink,
      borderWidth: 0,
      padding: [8, 11],
      confine: true,
      textStyle: { color: COLORS.paper2, fontSize: 12, fontFamily: FONT_BODY },
      extraCssText: 'border-radius:3px;box-shadow:0 8px 28px rgba(20,16,10,.26);'
    };
    if (extra) for (var k in extra) base[k] = extra[k];
    return base;
  }

  function tipRow(color, label, value) {
    return '<div style="display:flex;align-items:center;gap:7px;line-height:1.8">' +
      '<i style="display:inline-block;width:7px;height:7px;border-radius:50%;background:' + color + ';flex:0 0 auto"></i>' +
      '<span style="opacity:.78;min-width:3em">' + escHtml(label) + '</span>' +
      '<span style="margin-left:auto;font-family:Georgia,serif">' + escHtml(value) + '</span></div>';
  }

  /* ----------------------------- reading chrome ----------------------------- */

  var tipEl = document.getElementById('weanalyse-tip');
  var tipTimer = null;
  function hideTip() {
    if (!tipEl) return;
    tipEl.classList.remove('is-visible');
    tipEl.setAttribute('aria-hidden', 'true');
  }
  function positionTip(x, y) {
    if (!tipEl) return;
    var rect = tipEl.getBoundingClientRect();
    var pad = 10;
    var left = x + 14, top = y + 18;
    if (left + rect.width + pad > window.innerWidth) left = x - rect.width - 14;
    if (top + rect.height + pad > window.innerHeight) top = y - rect.height - 12;
    left = clamp(left, pad, Math.max(pad, window.innerWidth - rect.width - pad));
    top = clamp(top, pad, Math.max(pad, window.innerHeight - rect.height - pad));
    tipEl.style.transform = 'translate3d(' + Math.round(left) + 'px,' + Math.round(top) + 'px,0)';
  }
  function showTipFor(target, clientX, clientY) {
    if (!tipEl || !target) return;
    var text = target.getAttribute('data-tip');
    if (!text) return;
    tipEl.textContent = text;
    tipEl.classList.add('is-visible');
    tipEl.setAttribute('aria-hidden', 'false');
    positionTip(typeof clientX === 'number' ? clientX : window.innerWidth / 2, typeof clientY === 'number' ? clientY : window.innerHeight / 2);
  }

  function setupChrome() {
    var btn = document.getElementById('btn-print');
    if (btn) btn.addEventListener('click', function () { hideTip(); window.print(); });

    var bar = document.getElementById('reading-progress-bar');
    var nav = document.getElementById('nav');
    var navLinks = nav ? Array.prototype.slice.call(nav.querySelectorAll('.nav__link')) : [];
    var scrollScheduled = false;

    function updateReading() {
      var doc = document.documentElement;
      var max = (doc.scrollHeight || 0) - (window.innerHeight || 0);
      var top = window.pageYOffset || doc.scrollTop || 0;
      if (bar) bar.style.transform = 'scaleX(' + (max > 0 ? clamp(top / max, 0, 1) : 0).toFixed(4) + ')';
      var current = null;
      for (var i = 0; i < navLinks.length; i++) {
        var href = navLinks[i].getAttribute('href') || '';
        if (href.charAt(0) !== '#') continue;
        var section = document.getElementById(href.slice(1));
        if (!section || section.hidden) continue;
        var rect = section.getBoundingClientRect();
        if (rect.top <= (window.innerHeight || 800) * 0.42) current = navLinks[i];
      }
      for (var j = 0; j < navLinks.length; j++) {
        if (navLinks[j] === current) navLinks[j].setAttribute('aria-current', 'true');
        else navLinks[j].removeAttribute('aria-current');
      }
    }
    function scheduleReading() {
      if (scrollScheduled) return;
      scrollScheduled = true;
      window.requestAnimationFrame(function () { scrollScheduled = false; updateReading(); });
    }
    window.addEventListener('scroll', function () { hideTip(); scheduleReading(); }, { passive: true });
    window.addEventListener('resize', scheduleReading);

    document.addEventListener('pointerover', function (e) {
      var t = e.target && e.target.closest ? e.target.closest('[data-tip]') : null;
      if (t) showTipFor(t, e.clientX, e.clientY);
    });
    document.addEventListener('pointerout', function (e) {
      var t = e.target && e.target.closest ? e.target.closest('[data-tip]') : null;
      if (!t) return;
      if (e.relatedTarget && t.contains(e.relatedTarget)) return;
      hideTip();
    });
    document.addEventListener('pointermove', function (e) {
      if (tipEl && tipEl.classList.contains('is-visible')) positionTip(e.clientX, e.clientY);
    }, { passive: true });
    document.addEventListener('pointerdown', function (e) {
      var t = e.target && e.target.closest ? e.target.closest('[data-tip]') : null;
      if (t && e.pointerType === 'touch') {
        showTipFor(t, e.clientX, e.clientY);
        window.clearTimeout(tipTimer);
        tipTimer = window.setTimeout(hideTip, 2800);
      }
    }, { passive: true });
    document.addEventListener('focusin', function (e) {
      var t = e.target && e.target.closest ? e.target.closest('[data-tip]') : null;
      if (t && t.tabIndex >= 0) showTipFor(t, window.innerWidth / 2, window.innerHeight / 2);
    });
    document.addEventListener('focusout', function () { hideTip(); });

    updateReading();
    window.addEventListener('load', updateReading);
  }

  /* ------------------------------- year ring ------------------------------- */

  function buildYearRing() {
    var host = document.getElementById('year-ring');
    if (!host) return;
    var rows = getMonthly();
    if (!rows.length) return;
    var trimmed = rows.length > 36;
    var use = trimmed ? rows.slice(rows.length - 36) : rows;
    var totals = use.map(function (r) { return r.total; });
    var max = Math.max.apply(null, totals);
    if (!(max > 0)) return;

    var NS = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', '0 0 420 420');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    function node(name, attrs, text) {
      var el = document.createElementNS(NS, name);
      if (attrs) for (var k in attrs) el.setAttribute(k, attrs[k]);
      if (text !== undefined && text !== null) el.textContent = text;
      return el;
    }

    var cx = 210, cy = 210;
    [178, 118, 74].forEach(function (r, i) {
      svg.appendChild(node('circle', { cx: cx, cy: cy, r: r, class: i === 1 ? 'year-ring__orbit year-ring__orbit--inner' : 'year-ring__orbit' }));
    });
    for (var tick = 0; tick < 60; tick++) {
      var ta = -Math.PI / 2 + (Math.PI * 2 * tick) / 60;
      svg.appendChild(node('line', {
        x1: (cx + Math.cos(ta) * 171).toFixed(1), y1: (cy + Math.sin(ta) * 171).toFixed(1),
        x2: (cx + Math.cos(ta) * 175).toFixed(1), y2: (cy + Math.sin(ta) * 175).toFixed(1),
        stroke: 'rgba(33,29,23,.13)', 'stroke-width': tick % 5 === 0 ? 1.2 : .7
      }));
    }

    var n = use.length, step = (Math.PI * 2) / n, start = -Math.PI / 2;
    var r0 = 118, len = 52;
    var peakIndex = totals.indexOf(max);
    var strokeWidth = n > 24 ? 3 : (n > 12 ? 5 : 8);
    for (var i = 0; i < n; i++) {
      var angle = start + step * i;
      var ratio = totals[i] / max;
      var r1 = r0 + Math.max(3, ratio * len);
      var isPeak = i === peakIndex;
      svg.appendChild(node('line', {
        x1: (cx + Math.cos(angle) * r0).toFixed(1), y1: (cy + Math.sin(angle) * r0).toFixed(1),
        x2: (cx + Math.cos(angle) * r1).toFixed(1), y2: (cy + Math.sin(angle) * r1).toFixed(1),
        stroke: isPeak ? COLORS.coral : (i % 2 === 0 ? COLORS.jade : COLORS.gold),
        'stroke-width': strokeWidth, 'stroke-opacity': isPeak ? 1 : .78, 'stroke-linecap': 'round'
      }));
      if (isPeak) {
        svg.appendChild(node('circle', {
          cx: (cx + Math.cos(angle) * (r1 + 6)).toFixed(1), cy: (cy + Math.sin(angle) * (r1 + 6)).toFixed(1),
          r: 3, fill: COLORS.coral
        }));
      }
    }

    var every = n <= 12 ? 1 : (n <= 24 ? 2 : Math.ceil(n / 12));
    for (var li = 0; li < n; li++) {
      if (li % every !== 0 && li !== peakIndex) continue;
      var la = start + step * li;
      var lr = 197;
      var label = monthAxisLabel(use[li].month, isMultiYear());
      svg.appendChild(node('text', {
        x: (cx + Math.cos(la) * lr).toFixed(1), y: (cy + Math.sin(la) * lr).toFixed(1),
        'text-anchor': 'middle', 'dominant-baseline': 'middle', class: 'year-ring__label',
        fill: li === peakIndex ? COLORS.coral : COLORS.muted,
        'font-size': n > 24 ? 8 : 10, 'font-weight': li === peakIndex ? 700 : 400
      }, label));
    }

    var sumTotals = totals.reduce(function (s, v) { return s + v; }, 0);
    var centerValue = sumTotals;
    var centerLabel = trimmed ? '近 36 个 月 消 息' : (isYearScope() ? '全 年 消 息' : '统 计 期 消 息');
    svg.appendChild(node('text', { x: cx, y: 186, 'text-anchor': 'middle', class: 'year-ring__center-small' }, centerLabel));
    svg.appendChild(node('text', { x: cx, y: 232, 'text-anchor': 'middle', class: 'year-ring__center-value' }, fmtInt(centerValue)));
    svg.appendChild(node('text', { x: cx, y: 255, 'text-anchor': 'middle', class: 'year-ring__center-unit' }, '条 消 息'));
    svg.appendChild(node('text', { x: cx, y: 272, 'text-anchor': 'middle', class: 'year-ring__peak' }, monthLabel(use[peakIndex].month, true) + ' 最热闹'));

    host.textContent = '';
    host.appendChild(svg);
    host.setAttribute('aria-label', '年轮图：' + (trimmed ? '最近 36 个月' : '统计窗口') + '按月呈现消息量，合计 ' + fmtInt(centerValue) + ' 条；最多的是' + monthLabel(use[peakIndex].month, true) + '，' + fmtInt(max) + ' 条。');
  }

  /* ------------------------------ calendar heatmap ------------------------------ */

  var calendarState = {
    ready: false, start: null, end: null, years: [], selectedYear: 0,
    dailyMap: {}, rangeText: '', activeDays: 0, peakDate: '', peakValue: 0,
    q25: 0, q50: 0, q75: 0
  };

  function fullCalendarSummary() {
    var summary = '完整统计窗口（' + calendarState.rangeText + '）有 ' + fmtInt(calendarState.activeDays) + ' 个活跃日';
    if (calendarState.peakDate) {
      summary += '；全时段最多的是 ' + dateLabel(calendarState.peakDate, true) +
        '（' + fmtInt(calendarState.peakValue) + ' 条）';
    }
    return summary + '。';
  }

  function calendarHint() {
    var hint = document.getElementById('calendar-hint');
    var scroll = document.getElementById('calendar-scroll');
    if (!hint || !scroll) return;
    if (!calendarState.ready) { hint.hidden = true; return; }
    var scrollable = scroll.scrollWidth > scroll.clientWidth + 4;
    if (calendarState.years.length > 1) {
      hint.textContent = scrollable
        ? '← 左右滑动查看 ' + calendarState.selectedYear + ' 年；上方切换年份，浏览完整时间范围 →'
        : '上方切换年份，浏览 ' + calendarState.rangeText + ' 的完整日历。';
      hint.hidden = false;
    } else if (scrollable) {
      hint.textContent = '← 左右滑动，查看 ' + calendarState.selectedYear + ' 年完整日历 →';
      hint.hidden = false;
    } else {
      hint.hidden = true;
    }
  }

  function renderCalendarYear(year) {
    var host = document.getElementById('calendar');
    if (!host || !calendarState.ready) return;
    year = Math.round(num(year));
    var yearIndex = calendarState.years.indexOf(year);
    if (yearIndex < 0) return;
    calendarState.selectedYear = year;

    var yearStart = parseISODate(year + '-01-01');
    var yearEnd = parseISODate(year + '-12-31');
    var start = calendarState.start.getTime() > yearStart.getTime() ? calendarState.start : yearStart;
    var end = calendarState.end.getTime() < yearEnd.getTime() ? calendarState.end : yearEnd;
    var totalDays = Math.round((end.getTime() - start.getTime()) / DAY_MS) + 1;
    var dates = [];
    for (var i = 0; i < totalDays; i++) {
      var iso = isoOfDate(addDays(start, i));
      dates.push(iso);
    }

    function levelOf(v) {
      if (v <= 0) return 0;
      if (v <= calendarState.q25) return 1;
      if (v <= calendarState.q50) return 2;
      if (v <= calendarState.q75) return 3;
      return 4;
    }

    var startWeek = (start.getUTCDay() + 6) % 7;
    var weeks = Math.ceil((startWeek + totalDays) / 7);
    host.textContent = '';
    host.setAttribute('data-year', String(year));
    host.setAttribute('data-range-start', isoOfDate(calendarState.start));
    host.setAttribute('data-range-end', isoOfDate(calendarState.end));
    host.setAttribute('data-active-days', String(calendarState.activeDays));

    var months = document.createElement('div');
    months.className = 'calendar__months';
    var labeled = {};
    for (var w = 0; w < weeks; w++) {
      var counts = {};
      for (var k = 0; k < 7; k++) {
        var idx = w * 7 + k - startWeek;
        if (idx < 0 || idx >= totalDays) continue;
        var mk = dates[idx].slice(0, 7);
        counts[mk] = (counts[mk] || 0) + 1;
      }
      var best = '', bestN = 0;
      for (var key in counts) { if (counts[key] > bestN) { best = key; bestN = counts[key]; } }
      if (best && !labeled[best]) {
        var sp = document.createElement('span');
        sp.className = 'calendar__month';
        sp.textContent = (+best.slice(5, 7)) + '月';
        sp.style.left = 'calc(' + w + ' * (var(--cal-cell) + var(--cal-gap)))';
        months.appendChild(sp);
        labeled[best] = true;
      }
    }

    var body = document.createElement('div');
    body.className = 'calendar__body';
    var weekdays = document.createElement('div');
    weekdays.className = 'calendar__weekdays';
    ['一', '', '三', '', '五', '', '日'].forEach(function (t) {
      var d = document.createElement('div');
      d.className = 'calendar__weekday';
      d.textContent = t;
      weekdays.appendChild(d);
    });
    body.appendChild(weekdays);

    var grid = document.createElement('div');
    grid.className = 'calendar__grid';
    grid.style.gridTemplateRows = 'repeat(7, var(--cal-cell))';
    grid.style.gridAutoFlow = 'column';
    grid.style.gridAutoColumns = 'var(--cal-cell)';
    grid.style.gap = 'var(--cal-gap)';
    var gridFragment = document.createDocumentFragment();

    for (var w2 = 0; w2 < weeks; w2++) {
      for (var k2 = 0; k2 < 7; k2++) {
        var idx2 = w2 * 7 + k2 - startWeek;
        var cell = document.createElement('div');
        if (idx2 < 0 || idx2 >= totalDays) {
          cell.className = 'cal-cell cal-cell--empty';
          cell.setAttribute('aria-hidden', 'true');
        } else {
          var dayIso = dates[idx2];
          var rec = calendarState.dailyMap[dayIso] || { total: 0, sent: 0, received: 0 };
          var isPeak = dayIso === calendarState.peakDate;
          cell.className = 'cal-cell cal-cell--' + levelOf(rec.total) + (isPeak ? ' cal-cell--peak' : '');
          var tip = dateLabel(dayIso, true) + ' · ' + fmtInt(rec.total) + ' 条';
          if (rec.total > 0) tip += '（发出 ' + fmtInt(rec.sent) + ' · 收到 ' + fmtInt(rec.received) + '）';
          if (isPeak) tip += ' · 全时段最多';
          cell.setAttribute('data-tip', tip);
          cell.setAttribute('data-date', dayIso);
        }
        gridFragment.appendChild(cell);
      }
    }
    grid.appendChild(gridFragment);
    body.appendChild(grid);
    host.appendChild(months);
    host.appendChild(body);

    var select = document.getElementById('calendar-year');
    var prev = document.getElementById('calendar-prev');
    var next = document.getElementById('calendar-next');
    if (select) select.value = String(year);
    if (prev) {
      prev.disabled = yearIndex <= 0;
      prev.setAttribute('aria-label', yearIndex > 0 ? '查看 ' + calendarState.years[yearIndex - 1] + ' 年' : '没有上一年');
    }
    if (next) {
      next.disabled = yearIndex >= calendarState.years.length - 1;
      next.setAttribute('aria-label', yearIndex < calendarState.years.length - 1 ? '查看 ' + calendarState.years[yearIndex + 1] + ' 年' : '没有下一年');
    }
    var viewText = year + ' 年 · ' + dateLabel(isoOfDate(start), true) + ' 至 ' + dateLabel(isoOfDate(end), true) +
      '，共 ' + fmtInt(totalDays) + ' 天';
    setText('calendar-view', viewText);

    var summary = fullCalendarSummary();
    host.setAttribute('aria-label', '日历热力图：' + summary + '当前显示 ' + viewText + '。悬停格子可查看当天详情。');
    var caption = document.querySelector('#calendar-figure .figure__caption');
    if (caption) {
      caption.textContent = summary + (calendarState.years.length > 1
        ? '按年切换可查看完整起止范围内的每一天；当前为 ' + year + ' 年。' : '');
    }
    calendarHint();
  }

  function buildCalendar() {
    var host = document.getElementById('calendar');
    if (!host) return;
    var daily = getDaily();
    if (!daily.length) return;

    calendarState.dailyMap = {};
    daily.forEach(function (r) { calendarState.dailyMap[r.date] = r; });

    var period = obj(obj(RAW.meta).period);
    var start = parseISODate(period.start), end = parseISODate(period.end);
    if (!start || !end || start.getTime() > end.getTime()) {
      start = parseISODate(daily[0].date); end = parseISODate(daily[daily.length - 1].date);
    }
    if (!start || !end) return;
    var startIso = isoOfDate(start), endIso = isoOfDate(end);
    calendarState.start = start;
    calendarState.end = end;
    calendarState.rangeText = dateLabel(isoOfDate(start), true) + ' 至 ' + dateLabel(isoOfDate(end), true);

    var positives = [];
    calendarState.activeDays = 0;
    calendarState.peakDate = '';
    calendarState.peakValue = 0;
    daily.forEach(function (row) {
      if (row.date < startIso || row.date > endIso || row.total <= 0) return;
      positives.push(row.total);
      calendarState.activeDays += 1;
      if (row.total > calendarState.peakValue) {
        calendarState.peakValue = row.total;
        calendarState.peakDate = row.date;
      }
    });
    positives.sort(function (a, b) { return a - b; });
    function quantile(p) {
      if (!positives.length) return 0;
      return positives[Math.min(positives.length - 1, Math.floor((positives.length - 1) * p))];
    }
    calendarState.q25 = quantile(.25);
    calendarState.q50 = quantile(.5);
    calendarState.q75 = quantile(.75);
    calendarState.years = [];
    for (var year = start.getUTCFullYear(); year <= end.getUTCFullYear(); year++) calendarState.years.push(year);
    calendarState.ready = true;

    var select = document.getElementById('calendar-year');
    if (select) {
      select.textContent = '';
      var options = document.createDocumentFragment();
      calendarState.years.forEach(function (item) {
        var option = document.createElement('option');
        option.value = String(item);
        option.textContent = item + ' 年';
        options.appendChild(option);
      });
      select.appendChild(options);
      select.addEventListener('change', function () { renderCalendarYear(select.value); });
    }
    var prev = document.getElementById('calendar-prev');
    var next = document.getElementById('calendar-next');
    if (prev) prev.addEventListener('click', function () {
      var index = calendarState.years.indexOf(calendarState.selectedYear);
      if (index > 0) renderCalendarYear(calendarState.years[index - 1]);
    });
    if (next) next.addEventListener('click', function () {
      var index = calendarState.years.indexOf(calendarState.selectedYear);
      if (index >= 0 && index < calendarState.years.length - 1) renderCalendarYear(calendarState.years[index + 1]);
    });
    renderCalendarYear(end.getUTCFullYear());
  }

  /* -------------------------------- word cloud -------------------------------- */

  function renderWordCloud() {
    var host = document.getElementById('word-cloud');
    if (!host) return;
    var words = getWords();
    if (!words.length) return;
    var W = host.clientWidth, H = host.clientHeight;
    if (W < 30 || H < 30) return;

    var maxWords = W < 420 ? 30 : 48;
    var list = words.slice(0, maxWords);
    var maxCount = list[0].count || 1;
    var maxSize = clamp(W * 0.088, 30, 60);
    var minSize = W < 420 ? 11 : 13;
    var tones = ['var(--coral)', 'var(--ink)', 'var(--jade)', 'var(--ink)', 'var(--gold)', 'var(--sky)', 'var(--ink)', 'var(--coral-deep)', 'var(--jade-deep)'];

    var canvas = document.createElement('canvas');
    var ctx = canvas.getContext && canvas.getContext('2d');
    host.textContent = '';

    var placed = [];
    var gap = 5;
    var cx = W / 2, cy = H / 2;
    var maxAttempts = 1400;

    for (var i = 0; i < list.length; i++) {
      var entry = list[i];
      var t = list.length === 1 ? 1 : Math.sqrt(entry.count / maxCount);
      var size = Math.round(minSize + (maxSize - minSize) * t);
      var attemptSizes = [size, Math.max(10, Math.round(size * 0.8))];
      var chosen = null, chosenSize = size;

      for (var si = 0; si < attemptSizes.length && !chosen; si++) {
        var fsize = attemptSizes[si];
        var width;
        if (ctx) {
          ctx.font = '600 ' + fsize + 'px "Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", Georgia, serif';
          width = ctx.measureText(entry.word).width;
        }
        if (!width || !isFinite(width)) width = entry.word.length * fsize * 1.02;
        var h = fsize * 1.18;
        for (var attempt = 0; attempt < maxAttempts; attempt++) {
          var angle = attempt * 2.399963229728653;
          var rad = Math.sqrt(attempt / maxAttempts);
          var x = cx + Math.cos(angle) * rad * (W * 0.47);
          var y = cy + Math.sin(angle) * rad * (H * 0.47);
          var rect = { x: x - width / 2 - gap, y: y - h / 2 - gap, w: width + gap * 2, h: h + gap * 2 };
          if (rect.x < 1 || rect.y < 1 || rect.x + rect.w > W - 1 || rect.y + rect.h > H - 1) continue;
          var hit = false;
          for (var p = 0; p < placed.length; p++) {
            var pr = placed[p];
            if (!(rect.x + rect.w < pr.x || rect.x > pr.x + pr.w || rect.y + rect.h < pr.y || rect.y > pr.y + pr.h)) { hit = true; break; }
          }
          if (!hit) { chosen = { x: x, y: y, w: width, h: h, rect: rect }; chosenSize = fsize; break; }
        }
      }
      if (!chosen) continue;
      placed.push(chosen.rect);

      var span = document.createElement('span');
      span.className = 'word-cloud__word';
      span.textContent = entry.word;
      span.style.left = chosen.x.toFixed(1) + 'px';
      span.style.top = chosen.y.toFixed(1) + 'px';
      span.style.fontSize = chosenSize + 'px';
      span.style.fontWeight = chosenSize >= 28 ? '700' : '600';
      span.style.color = tones[i % tones.length];
      span.style.opacity = i > 30 ? '0.74' : '1';
      var tip = entry.word + ' · ' + fmtInt(entry.count) + ' 次 · 占有效词 ' + pct(entry.share);
      span.setAttribute('data-tip', tip);
      host.appendChild(span);
    }
  }

  /* --------------------------------- charts --------------------------------- */

  var charts = [];
  function initChart(el, option) {
    if (!window.echarts) { chartUnavailable(el.id, 'empty-' + el.id.replace('chart-', '')); return null; }
    var chart = window.echarts.init(el, null, { renderer: 'canvas' });
    chart.setOption(option);
    charts.push(chart);
    el.setAttribute('data-chart-ready', '1');
    return chart;
  }

  function chartBase() {
    return {
      animation: !reducedMotion,
      animationDuration: 700,
      animationEasing: 'cubicOut',
      textStyle: { fontFamily: FONT_BODY }
    };
  }

  function buildMonthlyChart() {
    var el = document.getElementById('chart-monthly');
    if (!el) return;
    var rows = getMonthly();
    if (!rows.length) { chartUnavailable('chart-monthly', 'empty-monthly'); return; }
    var multi = isMultiYear();
    var labels = rows.map(function (r) { return monthAxisLabel(r.month, multi); });
    var totals = rows.map(function (r) { return r.total; });
    var sent = rows.map(function (r) { return r.sent; });
    var recv = rows.map(function (r) { return r.received; });
    var unknown = rows.map(function (r) { return Math.max(0, r.total - r.sent - r.received); });
    var hasUnknown = unknown.some(function (v) { return v > 0; });
    var startPct = rows.length > 24 ? Math.max(0, 100 - (24 / rows.length) * 100) : 0;
    var showSlider = rows.length >= 4;
    var totalAll = totals.reduce(function (a, b) { return a + b; }, 0);
    var top = rows.reduce(function (a, b) { return b.total > a.total ? b : a; }, rows[0]);

    var series = [
      { name: '发出', type: 'bar', stack: 'messages', data: sent, barMaxWidth: 26,
        itemStyle: { color: COLORS.coral }, emphasis: { focus: 'series' } },
      { name: '收到', type: 'bar', stack: 'messages', data: recv, barMaxWidth: 26,
        itemStyle: { color: COLORS.jade, borderRadius: [3, 3, 0, 0] }, emphasis: { focus: 'series' } }
    ];
    if (hasUnknown) {
      series.push({ name: '未知方向', type: 'bar', stack: 'messages', data: unknown, barMaxWidth: 26,
        itemStyle: { color: '#b7ad99', borderRadius: [3, 3, 0, 0] } });
    }
    series.push({
      name: '总量', type: 'line', data: totals, smooth: 0.32, symbol: 'circle', symbolSize: 5, z: 6,
      lineStyle: { width: 1.8, color: COLORS.gold },
      itemStyle: { color: COLORS.gold, borderColor: COLORS.paper2, borderWidth: 2 },
      emphasis: { scale: 1.6 },
      markPoint: {
        symbol: 'circle', symbolSize: 8, data: [{ type: 'max', name: '峰值' }],
        itemStyle: { color: COLORS.coral, borderColor: COLORS.paper2, borderWidth: 2 },
        label: { show: true, formatter: '峰值', position: 'top', distance: 5, color: COLORS.coral, fontSize: 10, fontFamily: FONT_BODY }
      }
    });

    var legendData = ['发出', '收到'];
    if (hasUnknown) legendData.push('未知方向');
    legendData.push('总量');

    var zoom = [{ type: 'inside', start: startPct, end: 100, zoomOnMouseWheel: true, moveOnMouseMove: true }];
    if (showSlider) {
      zoom.push({
        type: 'slider', start: startPct, end: 100, bottom: 4, height: 14, borderColor: 'transparent',
        backgroundColor: 'rgba(33,29,23,.045)', fillerColor: 'rgba(191,75,50,.16)',
        dataBackground: { lineStyle: { color: 'rgba(33,29,23,.2)' }, areaStyle: { color: 'rgba(33,29,23,.06)' } },
        selectedDataBackground: { lineStyle: { color: COLORS.coral }, areaStyle: { color: 'rgba(191,75,50,.12)' } },
        handleStyle: { color: COLORS.coral, borderColor: COLORS.coral }, moveHandleSize: 4,
        textStyle: { color: COLORS.muted, fontSize: 9 }, brushSelect: false, showDetail: false
      });
    }

    var option = chartBase();
    option.color = [COLORS.coral, COLORS.jade, '#b7ad99', COLORS.gold];
    option.legend = { top: 0, right: 4, itemWidth: 10, itemHeight: 8, itemGap: 12, icon: 'roundRect',
      textStyle: { color: COLORS.muted, fontSize: 10, fontFamily: FONT_BODY }, data: legendData };
    option.grid = { left: 4, right: 14, top: 34, bottom: showSlider ? 58 : 12, containLabel: true };
    option.tooltip = applyCommonTooltip({
      trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(33,29,23,.045)' } },
      formatter: function (params) {
        if (!params || !params.length) return '';
        var i = params[0].dataIndex;
        var r = rows[i];
        if (!r) return '';
        var html = '<div style="font-size:12px;font-weight:600;margin-bottom:4px">' + escHtml(monthLabel(r.month, true)) + '</div>';
        html += tipRow('#e8b5a4', '发出', fmtInt(r.sent) + ' 条');
        html += tipRow('#a8c7b9', '收到', fmtInt(r.received) + ' 条');
        var unk = Math.max(0, r.total - r.sent - r.received);
        if (unk > 0) html += tipRow('#cfc6b4', '方向未知', fmtInt(unk) + ' 条');
        html += '<div style="height:1px;background:rgba(250,246,236,.16);margin:4px 0"></div>';
        html += tipRow('#e6d4b2', '合计', fmtInt(r.total) + ' 条 · ' + pct(totalAll ? r.total / totalAll : 0));
        return html;
      }
    });
    option.xAxis = { type: 'category', data: labels, axisTick: { show: false }, axisLine: { lineStyle: { color: COLORS.line2 } },
      axisLabel: { color: COLORS.muted, fontSize: 10, hideOverlap: true, fontFamily: FONT_LATIN, margin: 10 } };
    option.yAxis = { type: 'value', axisLabel: { color: COLORS.muted, fontSize: 10, fontFamily: FONT_LATIN,
        formatter: function (v) { return v >= 10000 ? (v / 10000).toFixed(1) + '万' : fmtInt(v); } },
      splitLine: { lineStyle: { color: 'rgba(33,29,23,.09)', type: 'dashed' } }, axisLine: { show: false }, axisTick: { show: false } };
    option.dataZoom = zoom;
    option.series = series;

    var chart = initChart(el, option);
    if (chart) {
      el.setAttribute('aria-label', '月度消息趋势图：' + monthLabel(top.month, true) + '最多，' + fmtInt(top.total) + ' 条；柱形为发出与收到，金线为当月总量，可拖动下方滑杆缩放。');
    }
  }

  function buildHeatmap() {
    var el = document.getElementById('chart-heatmap');
    if (!el) return;
    var matrix = getHourWeekday();
    var weekdays = getWeekday();
    var labels = weekdays.length ? weekdays.map(function (r) { return r.label; }) : ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
    var data = [], max = 0, totalAll = 0;
    for (var w = 0; w < 7; w++) for (var h = 0; h < 24; h++) {
      var v = matrix[w][h];
      data.push([h, w, v]);
      if (v > max) max = v;
      totalAll += v;
    }
    if (!(max > 0)) { chartUnavailable('chart-heatmap', 'empty-heatmap'); return; }
    var hours = []; for (var i = 0; i < 24; i++) hours.push(String(i));
    var labelInterval = el.clientWidth < 520 ? 2 : 1;

    var option = chartBase();
    option.grid = { left: 2, right: 8, top: 4, bottom: 2, containLabel: true };
    option.tooltip = applyCommonTooltip({
      trigger: 'item',
      formatter: function (p) {
        if (!p || !p.value) return '';
        var hh = p.value[0], ww = p.value[1], vv = p.value[2];
        return '<div style="font-size:12px;font-weight:600;margin-bottom:3px">' + escHtml(labels[ww] || '') + ' ' + hourRange(hh) + '</div>' +
          '<div>' + fmtInt(vv) + ' 条' + (totalAll ? ' · 占 ' + pct(vv / totalAll) : '') + '</div>';
      }
    });
    option.xAxis = { type: 'category', data: hours, axisTick: { show: false }, axisLine: { lineStyle: { color: COLORS.line } },
      axisLabel: { color: COLORS.muted, fontSize: 9, interval: labelInterval, fontFamily: FONT_LATIN } };
    option.yAxis = { type: 'category', data: labels, inverse: true, axisTick: { show: false }, axisLine: { show: false },
      axisLabel: { color: COLORS.muted, fontSize: 10, fontFamily: FONT_BODY } };
    option.visualMap = { show: false, min: 0, max: max, inRange: { color: ['#f4eee0', '#f0c8b7', '#e1a087', '#ca6d50', '#9d3d27'] } };
    option.series = [{
      name: '消息数', type: 'heatmap', data: data,
      itemStyle: { borderColor: COLORS.paper2, borderWidth: 1, borderRadius: 2 },
      label: { show: false }, emphasis: { itemStyle: { borderColor: COLORS.ink, borderWidth: 1.5 } },
      markArea: { silent: true, itemStyle: { color: 'rgba(33,29,23,.05)' }, data: [[{ xAxis: '0' }, { xAxis: '5' }]] }
    }];
    var chart = initChart(el, option);
    if (chart) {
      el.setAttribute('aria-label', '星期与小时热力图：横轴为 0 至 23 时，纵轴为周一至周日；最密集的时段是' + labels[Math.floor(data.reduce(function (a, b) { return b[2] > a[2] ? b : a; }, data[0])[1])] + ' ' + hourRange(data.reduce(function (a, b) { return b[2] > a[2] ? b : a; }, data[0])[0]) + '，' + fmtInt(max) + ' 条。');
    }
  }

  function buildHourlyChart() {
    var el = document.getElementById('chart-hourly');
    if (!el) return;
    var rows = getHourly();
    if (!rows.length || rows.every(function (r) { return r.total === 0; })) { chartUnavailable('chart-hourly', 'empty-hourly'); return; }
    var sent = rows.map(function (r) { return r.sent; });
    var recv = rows.map(function (r) { return r.received; });
    var unknown = rows.map(function (r) { return Math.max(0, r.total - r.sent - r.received); });
    var hasUnknown = unknown.some(function (v) { return v > 0; });
    var totalAll = rows.reduce(function (a, r) { return a + r.total; }, 0);
    var top = rows.reduce(function (a, b) { return b.total > a.total ? b : a; }, rows[0]);
    var labels = []; for (var i = 0; i < 24; i++) labels.push(String(i));
    var labelInterval = el.clientWidth < 480 ? 2 : 1;

    var series = [
      { name: '发出', type: 'bar', stack: 'hours', data: sent, barMaxWidth: 18,
        itemStyle: { color: COLORS.coral },
        markArea: { silent: true, itemStyle: { color: 'rgba(33,29,23,.045)' }, label: { show: true, position: 'insideTop', color: COLORS.muted, fontSize: 9, formatter: '深夜' }, data: [[{ xAxis: '0' }, { xAxis: '5' }]] } },
      { name: '收到', type: 'bar', stack: 'hours', data: recv, barMaxWidth: 18, itemStyle: { color: COLORS.jade, borderRadius: [3, 3, 0, 0] } }
    ];
    if (hasUnknown) series.push({ name: '未知方向', type: 'bar', stack: 'hours', data: unknown, barMaxWidth: 18, itemStyle: { color: '#b7ad99', borderRadius: [3, 3, 0, 0] } });
    var legendData = ['发出', '收到'];
    if (hasUnknown) legendData.push('未知方向');

    var option = chartBase();
    option.color = [COLORS.coral, COLORS.jade, '#b7ad99'];
    option.legend = { top: 0, left: 4, itemWidth: 10, itemHeight: 8, itemGap: 12, icon: 'roundRect', textStyle: { color: COLORS.muted, fontSize: 10, fontFamily: FONT_BODY }, data: legendData };
    option.grid = { left: 4, right: 10, top: 32, bottom: 2, containLabel: true };
    option.tooltip = applyCommonTooltip({
      trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(33,29,23,.045)' } },
      formatter: function (params) {
        if (!params || !params.length) return '';
        var i = params[0].dataIndex;
        var r = rows[i];
        if (!r) return '';
        var html = '<div style="font-size:12px;font-weight:600;margin-bottom:4px">' + hourRange(i) + '</div>';
        html += tipRow('#e8b5a4', '发出', fmtInt(r.sent) + ' 条');
        html += tipRow('#a8c7b9', '收到', fmtInt(r.received) + ' 条');
        var unk = Math.max(0, r.total - r.sent - r.received);
        if (unk > 0) html += tipRow('#cfc6b4', '方向未知', fmtInt(unk) + ' 条');
        html += '<div style="height:1px;background:rgba(250,246,236,.16);margin:4px 0"></div>';
        html += tipRow('#e6d4b2', '合计', fmtInt(r.total) + ' 条 · ' + pct(totalAll ? r.total / totalAll : 0));
        return html;
      }
    });
    option.xAxis = { type: 'category', data: labels, axisTick: { show: false }, axisLine: { lineStyle: { color: COLORS.line2 } },
      axisLabel: { color: COLORS.muted, fontSize: 9, interval: labelInterval, fontFamily: FONT_LATIN } };
    option.yAxis = { type: 'value', axisLabel: { color: COLORS.muted, fontSize: 10, fontFamily: FONT_LATIN,
        formatter: function (v) { return v >= 10000 ? (v / 10000).toFixed(1) + '万' : fmtInt(v); } },
      splitLine: { lineStyle: { color: 'rgba(33,29,23,.09)', type: 'dashed' } }, axisLine: { show: false }, axisTick: { show: false } };
    option.series = series;

    var chart = initChart(el, option);
    if (chart) el.setAttribute('aria-label', '24 小时消息分布：' + hourRange(top.hour) + ' 最多，' + fmtInt(top.total) + ' 条；00:00 至 05:59 为深夜时段。');
  }

  function buildWeekdayChart() {
    var el = document.getElementById('chart-weekday');
    if (!el) return;
    var rows = getWeekday();
    if (!rows.length || rows.every(function (r) { return r.total === 0; })) { chartUnavailable('chart-weekday', 'empty-weekday'); return; }
    var labels = rows.map(function (r) { return r.label; });
    var values = rows.map(function (r) { return r.total; });
    var totalAll = values.reduce(function (a, b) { return a + b; }, 0);
    var max = Math.max.apply(null, values);
    var topIndex = values.indexOf(max);

    var option = chartBase();
    option.grid = { left: 0, right: 44, top: 4, bottom: 0, containLabel: true };
    option.tooltip = applyCommonTooltip({
      trigger: 'item',
      formatter: function (p) {
        var i = p.dataIndex;
        var r = rows[i];
        if (!r) return '';
        return '<div style="font-size:12px;font-weight:600;margin-bottom:4px">' + escHtml(r.label) + '</div>' +
          '<div>' + fmtInt(r.total) + ' 条' + (totalAll ? ' · 占 ' + pct(r.total / totalAll) : '') + '</div>' +
          '<div style="opacity:.72;margin-top:2px">发出 ' + fmtInt(r.sent) + ' · 收到 ' + fmtInt(r.received) + '</div>';
      }
    });
    option.xAxis = { type: 'value', show: false, max: max > 0 ? max * 1.05 : 1 };
    option.yAxis = { type: 'category', data: labels, inverse: true, axisTick: { show: false }, axisLine: { show: false },
      axisLabel: { color: COLORS.ink2, fontSize: 11, fontFamily: FONT_BODY, margin: 8 } };
    option.series = [{
      name: '消息数', type: 'bar', data: values, barMaxWidth: 16, barCategoryGap: '38%',
      itemStyle: { color: function (p) { return p.dataIndex === topIndex ? COLORS.coral : 'rgba(63,111,96,.64)'; }, borderRadius: [0, 3, 3, 0] },
      label: { show: true, position: 'right', distance: 5, color: COLORS.muted, fontSize: 10, fontFamily: FONT_LATIN, formatter: function (p) { return fmtInt(p.value); } },
      emphasis: { itemStyle: { color: COLORS.coral } }
    }];
    var chart = initChart(el, option);
    if (chart) el.setAttribute('aria-label', '一周消息分布柱状图：' + rows[topIndex].label + '最多，' + fmtInt(max) + ' 条。');
  }

  function buildTypesChart() {
    var el = document.getElementById('chart-types');
    if (!el) return;
    var types = getTypes().filter(function (t) { return t.count > 0; });
    if (!types.length) {
      var layout = el.parentNode ? el.parentNode.parentNode : null;
      if (layout) layout.hidden = true;
      var note = document.createElement('p'); note.className = 'empty-note'; note.textContent = '暂无消息类型数据。';
      el.parentNode && el.parentNode.parentNode && el.parentNode.parentNode.parentNode && el.parentNode.parentNode.parentNode.appendChild(note);
      return;
    }
    var legendColors = {};
    var legends = document.querySelectorAll('.type-legend__item');
    for (var li = 0; li < legends.length; li++) {
      var kind = legends[li].getAttribute('data-kind');
      var dot = legends[li].querySelector('.type-legend__dot');
      if (kind && dot) legendColors[kind] = dot.style.backgroundColor || '';
    }
    var data = types.map(function (t) { return { name: t.label, value: t.count, itemStyle: { color: legendColors[t.kind] || COLORS.coral } }; });
    var totalAll = types.reduce(function (s, t) { return s + t.count; }, 0);
    var top = types[0];

    var option = chartBase();
    option.tooltip = applyCommonTooltip({
      trigger: 'item',
      formatter: function (p) {
        return '<div style="font-size:12px;font-weight:600;margin-bottom:3px">' + escHtml(p.name) + '</div>' +
          '<div>' + fmtInt(p.value) + ' 条 · ' + (p.percent != null ? p.percent.toFixed(1) : (totalAll ? (p.value / totalAll * 100).toFixed(1) : '0.0')) + '%</div>';
      }
    });
    option.series = [{
      name: '消息类型', type: 'pie', radius: ['57%', '82%'], center: ['50%', '50%'], avoidLabelOverlap: true,
      itemStyle: { borderColor: COLORS.paper2, borderWidth: 3, borderRadius: 2 },
      label: { show: false }, labelLine: { show: false }, emphasis: { scale: true, scaleSize: 5 },
      data: data
    }];
    var chart = initChart(el, option);
    if (chart) el.setAttribute('aria-label', '消息类型构成环形图：' + top.label + '最多，' + fmtInt(top.count) + ' 条，占 ' + pct(totalAll ? top.count / totalAll : 0) + '。');
  }

  /* ------------------------------ scheduling ------------------------------- */

  var resizeTimer = null;
  var cloudTimer = null;
  function resizeCharts() { for (var i = 0; i < charts.length; i++) { try { charts[i].resize(); } catch (e) {} } }
  function scheduleResize() {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(function () { resizeCharts(); calendarHint(); }, 90);
    window.clearTimeout(cloudTimer);
    cloudTimer = window.setTimeout(function () { renderWordCloud(); }, 180);
  }

  function setupPrint() {
    function onPrint() {
      hideTip();
      window.setTimeout(function () { resizeCharts(); renderWordCloud(); }, 80);
    }
    window.addEventListener('beforeprint', onPrint);
    window.addEventListener('afterprint', onPrint);
    if (window.matchMedia) {
      var pm = window.matchMedia('print');
      // Re-layout on BOTH entering and leaving print media: ECharts canvases
      // otherwise stay at the wider print layout after the print dialog closes.
      if (pm.addEventListener) pm.addEventListener('change', function () { onPrint(); });
      else if (pm.addListener) pm.addListener(function () { onPrint(); });
    }
  }

  function boot() {
    run('chrome', setupChrome);
    run('year-ring', buildYearRing);
    run('calendar', buildCalendar);
    run('word-cloud', renderWordCloud);
    run('monthly', buildMonthlyChart);
    run('heatmap', buildHeatmap);
    run('hourly', buildHourlyChart);
    run('weekday', buildWeekdayChart);
    run('types', buildTypesChart);
    run('print', setupPrint);

    window.addEventListener('resize', scheduleResize);
    window.addEventListener('load', function () {
      window.setTimeout(function () { resizeCharts(); renderWordCloud(); calendarHint(); }, 120);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
