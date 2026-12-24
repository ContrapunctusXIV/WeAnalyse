"""WeAnalyse 2.0 analytics engine.

Turns a normalized :class:`~weanalyse.models.Dataset` into the JSON-serialisable
``AnalyticsPayload`` described in docs/CONTRACT.md section 3.

Design notes
------------
* One pass over the messages with builtin counters; no per-message queries.
* Every date/hour/weekday bucket is derived in the requested IANA timezone
  through ``zoneinfo`` (Monday = 0, Sunday = 6).
* All ratios are rounded to 4 decimal places; no NaN or Infinity is emitted.
* Ranking ties are deterministic: peak day, longest streak and busiest
  hour/weekday take the earlier bucket; name rankings break ties by name;
  word rankings by the word code point order.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import __version__
from .models import (
    CONVERSATION_KINDS,
    HIGHLIGHT_TONES,
    MESSAGE_KIND_LABELS,
    MESSAGE_KINDS,
    Dataset,
    get_zoneinfo,
)
from .text import WordCountResult, count_words, extract_emojis

__all__ = ["AnalyticsError", "analyze"]

SCHEMA_VERSION = 1
GENERATOR = f"WeAnalyse {__version__}"
DEFAULT_TITLE = "我的微信数据报告"
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
SESSION_GAP_SECONDS = 6 * 3600

_PRIVACY_TEXT = "本报告完全在本地生成：所有统计均在本机完成，数据不会上传，也不含任何网络请求或遥测。"
_PRIVACY_TEXT_ANONYMIZED = "本报告完全在本地生成：所有统计均在本机完成，数据不会上传，也不含任何网络请求或遥测。已启用匿名化，报告中的联系人、群聊与公众号名称均为匿名代号。"

_ANON_LABEL_WORDS = frozenset({"成员", "好友", "群聊", "公众号", "未知会话"})

_STICKER_PLACEHOLDERS = frozenset({
    "", "动画表情", "表情", "表情包", "sticker", "emoji", "表情图片",
    "[动画表情]", "[表情]", "[表情包]", "[动画表情图片]", "[sticker]",
})

_INVISIBLE_RE = re.compile(r"[\ue000-\uf8ff\u200b-\u200f\u202a-\u202e\ufeff]")
_XML_HINT_RE = re.compile(r"^\s*<|fromusername\s*=|md5\s*=|<msg|<emoji", re.I)
_HA_RUN_RE = re.compile(r"哈+")


def _clean_display(value: str) -> str:
    """Strip private-use / zero-width characters that render as tofu boxes."""
    return _INVISIBLE_RE.sub("", value).strip()


class AnalyticsError(ValueError):
    """Raised when a dataset cannot be analysed (empty, no valid dates, only system messages)."""


@dataclass
class _Conversation:
    conversation_id: str
    name: str
    kind: str
    messages: int = 0
    sent: int = 0
    received: int = 0
    dates: set[date] = field(default_factory=set)
    last_date: date | None = None
    speakers: Counter = field(default_factory=Counter)
    unknown_sender_messages: int = 0


@dataclass
class _SessionTrack:
    """Running state for one observed conversation segment."""

    start: int
    last: int
    messages: int = 0
    sent: int = 0
    received: int = 0
    left_censored: bool = False
    last_direction: int = 0


def _ratio(numerator: int, denominator: int) -> float:
    """Return a 4-decimal ratio, or 0.0 for an empty denominator (never NaN)."""
    if not denominator:
        return 0.0
    value = numerator / denominator
    if value != value or value in (float("inf"), float("-inf")):
        return 0.0
    return round(value, 4)


def _pct(numerator: int, denominator: int) -> str:
    """Format a percentage with one decimal place for narrative copy."""
    if not denominator:
        return "0.0%"
    return f"{numerator / denominator * 100:.1f}%"


def _numeric_distribution(values: list[int], unit: str) -> dict:
    """Exact count/median/nearest-rank-p90 for non-negative integer values."""
    if not values:
        return {"samples": 0, f"median_{unit}": None, f"p90_{unit}": None}
    ordered = sorted(values)
    middle = len(ordered) // 2
    median = ordered[middle] if len(ordered) % 2 else round((ordered[middle - 1] + ordered[middle]) / 2)
    p90 = ordered[min(len(ordered) - 1, max(0, math.ceil(len(ordered) * 0.9) - 1))]
    return {"samples": len(ordered), f"median_{unit}": median, f"p90_{unit}": p90}


def _duration_distribution(values: list[int]) -> dict:
    """Exact count/median/nearest-rank-p90 for non-negative second intervals."""
    return _numeric_distribution(values, "seconds")


def _session_details(timeline: list[tuple[int, int]]) -> list[tuple[int, int, int, int, int]]:
    """Return (start, end, messages, sent, received) for sorted message directions."""
    details: list[tuple[int, int, int, int, int]] = []
    start = last = count = sent_count = received_count = None
    for timestamp, direction in timeline:
        if start is None or timestamp - last > SESSION_GAP_SECONDS:
            if start is not None:
                details.append((start, last, count, sent_count, received_count))
            start, count, sent_count, received_count = timestamp, 0, 0, 0
        last = timestamp
        count += 1
        sent_count += direction == 1
        received_count += direction == 2
    if start is not None:
        details.append((start, last, count, sent_count, received_count))
    return details


def _ha_summary(runs: Counter, messages: int) -> dict:
    """Summarise literal 哈 runs without interpreting them as emotions."""
    common = sorted(runs.items(), key=lambda item: (-item[1], item[0]))[:3]
    return {
        "characters": sum(length * count for length, count in runs.items()),
        "messages": messages,
        "runs": sum(runs.values()),
        "longest_run": max(runs, default=0),
        "common_runs": [{"length": length, "count": count} for length, count in common],
    }


def _md(value: date) -> str:
    return f"{value.month} 月 {value.day} 日"


def _date_span(start: date, end: date, separator: str = " – ") -> str:
    if start.year == end.year:
        return f"{_md(start)}{separator}{_md(end)}"
    return f"{start.year} 年 {_md(start)}{separator}{end.year} 年 {_md(end)}"


def _streak_from_to(start: date, end: date) -> str:
    """'1 月 6 日到 1 月 8 日' style span used inside narrative copy."""
    if start.year == end.year:
        return f"{_md(start)}到 {_md(end)}"
    return f"{start.year} 年 {_md(start)}到 {end.year} 年 {_md(end)}"


def _period_label(start: date, end: date) -> str:
    if start == end:
        return f"{start.year} 年 {_md(start)}"
    if start.year == end.year:
        return f"{start.year} 年"
    return f"{start.year}–{end.year} 年"


def _iter_months(start: date, end: date):
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1


def _bump(bucket: list[int], direction: int) -> None:
    """Increment a [total, sent, received] bucket; direction 1=sent, 2=received."""
    bucket[0] += 1
    if direction == 1:
        bucket[1] += 1
    elif direction == 2:
        bucket[2] += 1


def _sticker_description(text) -> str:
    """Return a short description for a sticker message, or "" when absent."""
    if not isinstance(text, str):
        return ""
    value = " ".join(text.split())
    if _XML_HINT_RE.search(value[:300]):
        return ""
    value = _clean_display(value)
    if not value or value.lower() in _STICKER_PLACEHOLDERS:
        return ""
    return value[:40]


def _highlight(highlight_id: str, kicker: str, title: str, value: str, body: str, tone: str) -> dict:
    return {
        "id": highlight_id,
        "kicker": kicker,
        "title": title,
        "value": value,
        "body": body,
        "tone": tone if tone in HIGHLIGHT_TONES else "ink",
    }


def analyze(
    dataset: Dataset,
    *,
    timezone: str = "Asia/Shanghai",
    title: str = DEFAULT_TITLE,
    top_n: int = 10,
    max_words: int = 60,
    generated_at: str | None = None,
    anonymized: bool = False,
) -> dict:
    """Compute the WeAnalyse AnalyticsPayload for *dataset*.

    Raises :class:`AnalyticsError` (a ``ValueError`` subclass) with a Chinese,
    user-readable message when the dataset is empty, has no valid timestamp,
    or contains only system messages.
    """
    if dataset is None:
        raise AnalyticsError("没有可分析的消息：数据集为空。请确认导出的聊天记录包含消息后重试。")
    messages = list(getattr(dataset, "messages", None) or [])
    if not messages:
        raise AnalyticsError("没有可分析的消息：数据集为空。请确认导出的聊天记录包含消息后重试。")

    try:
        tz = get_zoneinfo(timezone)
    except ValueError as exc:
        raise AnalyticsError(str(exc)) from exc

    generated_date: date | None
    if generated_at is None:
        generated_moment = datetime.now(tz)
        generated_at_value = generated_moment.isoformat(timespec="seconds")
        generated_date = generated_moment.date()
    else:
        generated_at_value = str(generated_at)
        try:
            generated_moment = datetime.fromisoformat(generated_at_value.replace("Z", "+00:00"))
            if generated_moment.tzinfo is None:
                generated_moment = generated_moment.replace(tzinfo=tz)
            generated_date = generated_moment.astimezone(tz).date()
        except ValueError:
            generated_date = None

    try:
        top_n = max(0, int(top_n))
        max_words = max(0, int(max_words))
    except (TypeError, ValueError) as exc:
        raise AnalyticsError("top_n 与 max_words 必须是整数。") from exc

    # Keep only message references. Materializing a datetime and a tuple for
    # every row adds hundreds of MB at million-message scale; timestamps are
    # converted once during validation and again in the aggregation loop.
    rows: list = []
    invalid_timestamps = 0
    for message in messages:
        timestamp = getattr(message, "timestamp", None)
        try:
            if timestamp is None or isinstance(timestamp, bool):
                raise TypeError("invalid timestamp")
            datetime.fromtimestamp(timestamp, tz)
        except (OverflowError, OSError, ValueError, TypeError):
            invalid_timestamps += 1
            continue
        rows.append(message)

    # Sort by absolute time, not ZoneInfo wall-clock fields: DST folds can have
    # 01:30 -04:00 before 01:00 -05:00. Same-second rows retain source order.
    rows.sort(key=lambda message: message.timestamp)

    if not rows:
        raise AnalyticsError("没有可分析的消息：所有消息的时间戳都无效。请检查导出文件中的时间字段后重试。")

    total_messages = 0
    sent = 0
    received = 0
    unknown_direction = 0
    system_messages = 0
    sent_dates: set[date] = set()
    received_dates: set[date] = set()

    window_start: date | None = None
    window_end: date | None = None

    daily: dict[date, list[int]] = {}
    monthly: dict[tuple[int, int], list[int]] = {}
    hourly: list[list[int]] = [[0, 0, 0] for _ in range(24)]
    weekday_stats: list[list[int]] = [[0, 0, 0] for _ in range(7)]
    hour_weekday: list[list[int]] = [[0] * 24 for _ in range(7)]

    type_counts: Counter = Counter()
    texts: list[str] = []
    self_texts: list[str] = []
    self_text_lengths: list[int] = []
    other_text_lengths: list[int] = []
    self_question_messages = 0
    other_question_messages = 0
    self_ha_runs: Counter = Counter()
    other_ha_runs: Counter = Counter()
    self_ha_messages = 0
    other_ha_messages = 0
    text_messages = 0
    total_text_chars = 0
    late_night_messages = 0
    late_night_sent = 0
    late_night_received = 0
    late_night_unknown = 0
    emoji_counter: Counter = Counter()
    sticker_counter: Counter = Counter()
    sticker_count = 0
    day_conv: dict[date, Counter] = defaultdict(Counter)
    convs: dict[str, _Conversation] = {}
    friend_timelines: dict[str, list[tuple[int, int]]] = {}
    yearly_late: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    session_tracks: dict[str, _SessionTrack] = {}
    session_message_counts: list[int] = []
    session_spans: list[int] = []
    most_active_session: dict | None = None
    most_active_key: tuple | None = None
    friend_response_samples = [0, 0]
    friend_quick_responses = [0, 0]
    sticker_tracks: dict[str, _SessionTrack] = {}
    sticker_segments: dict[str, list[tuple[int, int]]] = {}
    longest_sticker_streak: dict | None = None
    longest_sticker_key: tuple | None = None
    longest_sticker_cid: str | None = None

    def finish_session(conv: _Conversation, track: _SessionTrack) -> None:
        nonlocal most_active_session, most_active_key
        session_message_counts.append(track.messages)
        session_spans.append(max(0, track.last - track.start))
        key = (-track.messages, track.start, conv.name, conv.conversation_id)
        if most_active_key is None or key < most_active_key:
            most_active_key = key
            most_active_session = {
                "conversation": conv.name,
                "kind": conv.kind,
                "messages": track.messages,
                "sent": track.sent,
                "received": track.received,
                "start_timestamp": track.start,
                "end_timestamp": track.last,
                "start": datetime.fromtimestamp(track.start, tz).isoformat(timespec="seconds"),
                "end": datetime.fromtimestamp(track.last, tz).isoformat(timespec="seconds"),
                "span_seconds": max(0, track.last - track.start),
                "left_censored": track.left_censored,
            }

    def finish_sticker_streak(conv: _Conversation, track: _SessionTrack) -> None:
        nonlocal longest_sticker_streak, longest_sticker_key, longest_sticker_cid
        sticker_segments.setdefault(conv.conversation_id, []).append((track.start, track.last))
        if track.messages < 2:
            return
        key = (-track.messages, track.start, conv.name, conv.conversation_id)
        if longest_sticker_key is None or key < longest_sticker_key:
            longest_sticker_key = key
            longest_sticker_cid = conv.conversation_id
            longest_sticker_streak = {
                "conversation": conv.name,
                "kind": conv.kind,
                "messages": track.messages,
                "sent": track.sent,
                "received": track.received,
                "start_timestamp": track.start,
                "end_timestamp": track.last,
                "start": datetime.fromtimestamp(track.start, tz).isoformat(timespec="seconds"),
                "end": datetime.fromtimestamp(track.last, tz).isoformat(timespec="seconds"),
                "span_seconds": max(0, track.last - track.start),
            }

    for message in rows:
        moment = datetime.fromtimestamp(message.timestamp, tz)
        current_date = moment.date()
        if window_start is None or current_date < window_start:
            window_start = current_date
        if window_end is None or current_date > window_end:
            window_end = current_date

        raw_kind = getattr(message, "kind", None)
        kind = raw_kind.strip().lower() if isinstance(raw_kind, str) else raw_kind
        kind = kind if kind in MESSAGE_KIND_LABELS else "other"
        if kind == "system":
            system_messages += 1
            continue

        total_messages += 1
        if message.is_self is True:
            direction = 1
            sent += 1
            sent_dates.add(current_date)
        elif message.is_self is False:
            direction = 2
            received += 1
            received_dates.add(current_date)
        else:
            direction = 0
            unknown_direction += 1

        week = moment.weekday()
        hour = moment.hour

        bucket = daily.get(current_date)
        if bucket is None:
            bucket = [0, 0, 0]
            daily[current_date] = bucket
        _bump(bucket, direction)

        month_key = (current_date.year, current_date.month)
        mbucket = monthly.get(month_key)
        if mbucket is None:
            mbucket = [0, 0, 0]
            monthly[month_key] = mbucket
        _bump(mbucket, direction)

        _bump(hourly[hour], direction)
        _bump(weekday_stats[week], direction)
        hour_weekday[week][hour] += 1

        type_counts[kind] += 1
        if kind == "text":
            text_messages += 1
            raw_text = message.text
            text = raw_text if isinstance(raw_text, str) else ("" if raw_text is None else str(raw_text))
            total_text_chars += len(text)
            texts.append(text)
            has_question_mark = "?" in text or "？" in text
            if direction == 1:
                self_texts.append(text)
                self_text_lengths.append(len(text))
                self_question_messages += has_question_mark
            elif direction == 2:
                other_text_lengths.append(len(text))
                other_question_messages += has_question_mark
            if direction in (1, 2):
                ha_runs = [len(match.group(0)) for match in _HA_RUN_RE.finditer(text)]
                if ha_runs:
                    if direction == 1:
                        self_ha_runs.update(ha_runs)
                        self_ha_messages += 1
                    else:
                        other_ha_runs.update(ha_runs)
                        other_ha_messages += 1
            found_emojis = extract_emojis(text)
            if found_emojis:
                emoji_counter.update(found_emojis)
        elif kind == "sticker":
            sticker_count += 1
            description = _sticker_description(message.text)
            if description:
                sticker_counter[description] += 1

        if 0 <= hour <= 5:
            late_night_messages += 1
            yearly_late[current_date.year][0] += 1
            if direction == 1:
                late_night_sent += 1
                yearly_late[current_date.year][1] += 1
            elif direction == 2:
                late_night_received += 1
            else:
                late_night_unknown += 1

        cid = message.conversation_id
        conv = convs.get(cid)
        if conv is None:
            raw_name = getattr(message, "conversation_name", None)
            name = raw_name if isinstance(raw_name, str) and raw_name.strip() else "未命名会话"
            raw_conv_kind = getattr(message, "conversation_kind", None)
            conv_kind = raw_conv_kind.strip().lower() if isinstance(raw_conv_kind, str) else raw_conv_kind
            conv_kind = conv_kind if conv_kind in CONVERSATION_KINDS else "unknown"
            conv = _Conversation(conversation_id=cid, name=name, kind=conv_kind)
            convs[cid] = conv
        timestamp = int(moment.timestamp())
        track = session_tracks.get(cid)
        if track is None:
            track = _SessionTrack(start=timestamp, last=timestamp, left_censored=True)
            session_tracks[cid] = track
        elif timestamp - track.last > SESSION_GAP_SECONDS:
            finish_session(conv, track)
            track = _SessionTrack(start=timestamp, last=timestamp)
            session_tracks[cid] = track
        interval = timestamp - track.last
        if (
            track.messages and conv.kind == "friend" and direction in (1, 2)
            and track.last_direction in (1, 2) and direction != track.last_direction and interval > 0
        ):
            response_index = 0 if direction == 1 else 1
            friend_response_samples[response_index] += 1
            friend_quick_responses[response_index] += interval <= 10
        track.last = timestamp
        track.messages += 1
        track.sent += direction == 1
        track.received += direction == 2
        track.last_direction = direction
        conv.messages += 1
        if direction == 1:
            conv.sent += 1
        elif direction == 2:
            conv.received += 1
        conv.dates.add(current_date)
        if conv.last_date is None or current_date > conv.last_date:
            conv.last_date = current_date
        raw_sender = message.sender if isinstance(message.sender, str) else ""
        sender = "我" if direction == 1 else _clean_display(raw_sender).strip()
        if not sender or sender == "未知":
            conv.unknown_sender_messages += 1
        else:
            conv.speakers[sender] += 1
        if conv.kind == "friend":
            friend_timelines.setdefault(cid, []).append((timestamp, direction))
        if kind == "sticker":
            sticker_track = sticker_tracks.get(cid)
            if sticker_track is not None and timestamp - sticker_track.last > SESSION_GAP_SECONDS:
                finish_sticker_streak(conv, sticker_track)
                sticker_track = None
            if sticker_track is None:
                sticker_track = _SessionTrack(start=timestamp, last=timestamp)
                sticker_tracks[cid] = sticker_track
            sticker_track.last = timestamp
            sticker_track.messages += 1
            sticker_track.sent += direction == 1
            sticker_track.received += direction == 2
        else:
            sticker_track = sticker_tracks.pop(cid, None)
            if sticker_track is not None:
                finish_sticker_streak(conv, sticker_track)
        day_conv[current_date][cid] += 1

    if total_messages == 0:
        raise AnalyticsError("没有可分析的消息：数据集中只有系统消息，没有可统计的聊天内容。")

    for conv in convs.values():
        track = session_tracks.get(conv.conversation_id)
        if track is not None:
            finish_session(conv, track)
        sticker_track = sticker_tracks.get(conv.conversation_id)
        if sticker_track is not None:
            finish_sticker_streak(conv, sticker_track)
    if longest_sticker_streak is not None and longest_sticker_cid is not None:
        start = longest_sticker_streak["start_timestamp"]
        end = longest_sticker_streak["end_timestamp"]
        overlapping = sum(
            other_start <= end and other_end >= start
            for other_start, other_end in sticker_segments[longest_sticker_cid]
        )
        longest_sticker_streak["reader_range_unambiguous"] = overlapping == 1
    conversation_sessions = {
        "gap_seconds": SESSION_GAP_SECONDS,
        "count": len(session_message_counts),
        "messages_per_session": _numeric_distribution(session_message_counts, "messages"),
        "span": _duration_distribution(session_spans),
        "single_message_sessions": sum(count == 1 for count in session_message_counts),
        "single_message_session_share": _ratio(
            sum(count == 1 for count in session_message_counts), len(session_message_counts)
        ),
        "most_active": most_active_session or {},
    }

    assert window_start is not None and window_end is not None
    days = (window_end - window_start).days + 1
    active_dates = sorted(day for day, bucket in daily.items() if bucket[0] > 0)
    active_days = len(active_dates)


    daily_out: list[dict] = []
    cursor = window_start
    while cursor <= window_end:
        bucket = daily.get(cursor) or [0, 0, 0]
        daily_out.append({
            "date": cursor.isoformat(),
            "total": bucket[0],
            "sent": bucket[1],
            "received": bucket[2],
        })
        cursor += timedelta(days=1)

    monthly_out: list[dict] = []
    for year, month in _iter_months(window_start, window_end):
        bucket = monthly.get((year, month)) or [0, 0, 0]
        monthly_out.append({
            "month": f"{year:04d}-{month:02d}",
            "total": bucket[0],
            "sent": bucket[1],
            "received": bucket[2],
        })

    yearly_out: list[dict] = []
    for year in range(window_start.year, window_end.year + 1):
        year_days = [day for day in active_dates if day.year == year]
        bucket = [0, 0, 0]
        for day in year_days:
            current = daily[day]
            bucket[0] += current[0]
            bucket[1] += current[1]
            bucket[2] += current[2]
        late_total, late_sent = yearly_late[year]
        yearly_out.append({
            "year": year,
            "total": bucket[0],
            "sent": bucket[1],
            "received": bucket[2],
            "unknown_direction": bucket[0] - bucket[1] - bucket[2],
            "active_days": len(year_days),
            "sent_active_days": sum(1 for day in year_days if daily[day][1] > 0),
            "late_night_messages": late_total,
            "late_night_sent": late_sent,
        })

    hourly_out = [
        {"hour": hour, "total": hourly[hour][0], "sent": hourly[hour][1], "received": hourly[hour][2]}
        for hour in range(24)
    ]
    weekday_out = [
        {
            "weekday": index,
            "label": WEEKDAY_LABELS[index],
            "total": weekday_stats[index][0],
            "sent": weekday_stats[index][1],
            "received": weekday_stats[index][2],
        }
        for index in range(7)
    ]

    # Python max() keeps the first maximal item, which is the "earlier" bucket.
    busiest_hour = max(range(24), key=lambda hour: hourly[hour][0])
    busiest_weekday = max(range(7), key=lambda index: weekday_stats[index][0])
    peak_entry = max(daily_out, key=lambda item: item["total"])
    peak_day = {"date": peak_entry["date"], "count": peak_entry["total"]}

    streak_start = streak_end = active_dates[0]
    streak_length = 1
    run_start = run_end = active_dates[0]
    run_length = 1
    for current in active_dates[1:]:
        if current == run_end + timedelta(days=1):
            run_end = current
            run_length += 1
        else:
            run_start = run_end = current
            run_length = 1
        if run_length > streak_length:
            streak_start, streak_end, streak_length = run_start, run_end, run_length
    longest_streak = {
        "start": streak_start.isoformat(),
        "end": streak_end.isoformat(),
        "days": streak_length,
    }
    streak_messages = sum(bucket[0] for day, bucket in daily.items() if streak_start <= day <= streak_end)

    # Dict insertion order is the first appearance in the time-sorted message
    # stream. Unlike names and IDs, it survives anonymization without changing
    # which equally long streak wins.
    conversation_order = {conversation_id: index for index, conversation_id in enumerate(convs)}
    ordered_convs = sorted(convs.values(), key=lambda conv: (-conv.messages, conv.name, conv.conversation_id))
    friend_convs = [conv for conv in ordered_convs if conv.kind == "friend"]
    group_convs = [conv for conv in ordered_convs if conv.kind == "group"]
    official_count = sum(1 for conv in ordered_convs if conv.kind == "official")

    longest_chat_streak: dict = {}
    longest_chat_key: tuple | None = None
    for conv in friend_convs:
        friend_dates = sorted(conv.dates)
        chat_run_start = chat_run_end = friend_dates[0]
        chat_run_days = 1
        chat_run_messages = day_conv[chat_run_start][conv.conversation_id]
        chat_best_start = chat_best_end = chat_run_start
        chat_best_days = chat_run_days
        chat_best_messages = chat_run_messages
        for current in friend_dates[1:]:
            if current == chat_run_end + timedelta(days=1):
                chat_run_end = current
                chat_run_days += 1
                chat_run_messages += day_conv[current][conv.conversation_id]
            else:
                chat_run_start = chat_run_end = current
                chat_run_days = 1
                chat_run_messages = day_conv[current][conv.conversation_id]
            if chat_run_days > chat_best_days:
                chat_best_start, chat_best_end = chat_run_start, chat_run_end
                chat_best_days = chat_run_days
                chat_best_messages = chat_run_messages
        candidate_key = (-chat_best_days, chat_best_start, conversation_order[conv.conversation_id])
        if longest_chat_key is None or candidate_key < longest_chat_key:
            longest_chat_key = candidate_key
            longest_chat_streak = {
                "name": conv.name,
                "kind": "friend",
                "conversation_id": conv.conversation_id,
                "start": chat_best_start.isoformat(),
                "end": chat_best_end.isoformat(),
                "days": chat_best_days,
                "messages": chat_best_messages,
            }

    def _relation_entry(conv: _Conversation) -> dict:
        return {
            "name": conv.name,
            "messages": conv.messages,
            "sent": conv.sent,
            "received": conv.received,
            "share": _ratio(conv.messages, total_messages),
            "active_days": len(conv.dates),
            "last_active": conv.last_date.isoformat() if conv.last_date else "",
        }

    top_contacts = [_relation_entry(conv) for conv in friend_convs[:top_n]]
    contact_insights = []
    for conv in friend_convs[:(0 if top_n == 0 else max(20, top_n))]:
        # rows were sorted by absolute time with a stable sort, so timelines keep
        # source order for same-second messages instead of sorting by direction.
        timeline = friend_timelines.get(conv.conversation_id, [])
        session_details = _session_details(timeline)
        two_sided_sessions = sum(
            sent_count > 0 and received_count > 0
            for _start, _end, _count, sent_count, received_count in session_details
        )
        sessions = self_initiated = other_initiated = unknown_initiated = 0
        left_censored_sessions = 0
        ambiguous_order_switches = 0
        self_responses: list[int] = []
        other_responses: list[int] = []
        previous_timestamp: int | None = None
        previous_direction = 0
        for timestamp, direction in timeline:
            new_session = previous_timestamp is None or timestamp - previous_timestamp > 6 * 3600
            if new_session:
                sessions += 1
                if sessions == 1:
                    # The import/filter window may start in the middle of a
                    # conversation.  Never turn that artificial first message
                    # into a claimed initiation.
                    left_censored_sessions = 1
                elif direction == 1:
                    self_initiated += 1
                elif direction == 2:
                    other_initiated += 1
                else:
                    unknown_initiated += 1
            elif direction in (1, 2) and previous_direction in (1, 2) and direction != previous_direction:
                interval = max(0, timestamp - previous_timestamp)
                if interval == 0:
                    ambiguous_order_switches += 1
                elif direction == 1:
                    self_responses.append(interval)
                else:
                    other_responses.append(interval)
            previous_timestamp, previous_direction = timestamp, direction
        known_initiations = self_initiated + other_initiated
        contact_insights.append({
            "name": conv.name,
            "messages": conv.messages,
            "sessions": sessions,
            "left_censored_sessions": left_censored_sessions,
            "ambiguous_order_switches": ambiguous_order_switches,
            "self_initiated_sessions": self_initiated,
            "other_initiated_sessions": other_initiated,
            "unknown_initiated_sessions": unknown_initiated,
            "self_initiation_share": _ratio(self_initiated, known_initiations),
            "self_response": _duration_distribution(self_responses),
            "other_response": _duration_distribution(other_responses),
            "messages_per_session": _numeric_distribution([item[2] for item in session_details], "messages"),
            "session_span": _duration_distribution([item[1] - item[0] for item in session_details]),
            "two_sided_sessions": two_sided_sessions,
            "two_sided_session_share": _ratio(two_sided_sessions, len(session_details)),
        })
    top_groups = []
    for conv in group_convs[:top_n]:
        entry = _relation_entry(conv)
        entry["participants"] = len(conv.speakers)
        entry["self_share"] = _ratio(conv.sent, conv.messages)
        top_speakers = sorted(conv.speakers.items(), key=lambda item: (-item[1], item[0]))[:5]
        entry["top_speakers_count"] = len(top_speakers)
        entry["top_speakers_share"] = _ratio(sum(count for _name, count in top_speakers), conv.messages)
        if conv.unknown_sender_messages:
            entry["unknown_sender_messages"] = conv.unknown_sender_messages
        top_groups.append(entry)

    group_speakers = []
    for conv in group_convs[:3]:
        speakers = sorted(conv.speakers.items(), key=lambda item: (-item[1], item[0]))[:8]
        group_entry = {
            "conversation": conv.name,
            "total": conv.messages,
            "speakers": [
                {"name": _clean_display(name) or "未知", "messages": count, "share": _ratio(count, conv.messages)}
                for name, count in speakers
            ],
        }
        if conv.unknown_sender_messages:
            group_entry["unknown_sender_messages"] = conv.unknown_sender_messages
        group_speakers.append(group_entry)

    conversations_out = [
        {
            "name": conv.name,
            "kind": conv.kind,
            "messages": conv.messages,
            "sent": conv.sent,
            "received": conv.received,
            "share": _ratio(conv.messages, total_messages),
            "active_days": len(conv.dates),
            "last_active": conv.last_date.isoformat() if conv.last_date else "",
        }
        for conv in ordered_convs
    ]

    kind_rank = {kind: index for index, kind in enumerate(MESSAGE_KINDS)}
    types_out = [
        {
            "kind": kind,
            "label": MESSAGE_KIND_LABELS.get(kind, MESSAGE_KIND_LABELS["other"]),
            "count": count,
            "share": _ratio(count, total_messages),
        }
        for kind, count in sorted(
            type_counts.items(), key=lambda item: (-item[1], kind_rank.get(item[0], len(kind_rank)))
        )
    ]

    if texts:
        word_result = count_words(
            texts, max_words=max_words, extra_stopwords=_ANON_LABEL_WORDS if anonymized else None
        )
    else:
        word_result = WordCountResult()
    if self_texts:
        self_word_result = count_words(
            self_texts, max_words=max_words, extra_stopwords=_ANON_LABEL_WORDS if anonymized else None
        )
    else:
        self_word_result = WordCountResult()
    word_tokens_total = word_result.total_tokens
    top_words_out = [
        {"word": word, "count": count, "share": _ratio(count, word_tokens_total)}
        for word, count in word_result.top_words
    ]
    self_top_words_out = [
        {"word": word, "count": count, "share": _ratio(count, self_word_result.total_tokens)}
        for word, count in self_word_result.top_words
    ]
    emoji_total = sum(emoji_counter.values())
    top_emojis = [
        {"name": name, "count": count}
        for name, count in sorted(emoji_counter.items(), key=lambda item: (-item[1], item[0]))[:10]
    ]
    top_stickers = [
        {"name": name, "count": count}
        for name, count in sorted(sticker_counter.items(), key=lambda item: (-item[1], item[0]))[:10]
    ]

    same_calendar_day: dict = {}
    if generated_date is not None:
        matching_dates = [
            day for day in active_dates
            if day.month == generated_date.month and day.day == generated_date.day
        ]
        if matching_dates:
            year_counts = {year: sum(daily[day][0] for day in matching_dates if day.year == year)
                           for year in {day.year for day in matching_dates}}
            peak_year, peak_year_messages = sorted(year_counts.items(), key=lambda item: (-item[1], item[0]))[0]
            same_calendar_day = {
                "month": generated_date.month,
                "day": generated_date.day,
                "years_with_messages": len(matching_dates),
                "messages": sum(year_counts.values()),
                "peak_year": peak_year,
                "peak_year_messages": peak_year_messages,
            }
    small_counts = {
        "laughter": {
            "self": _ha_summary(self_ha_runs, self_ha_messages),
            "other": _ha_summary(other_ha_runs, other_ha_messages),
        },
        "sticker_streak": longest_sticker_streak or {},
        "same_calendar_day": same_calendar_day,
    }
    quick_responses = {
        "threshold_seconds": 10,
        "self": {
            "samples": friend_response_samples[0],
            "within_threshold": friend_quick_responses[0],
            "share": _ratio(friend_quick_responses[0], friend_response_samples[0]),
        },
        "other": {
            "samples": friend_response_samples[1],
            "within_threshold": friend_quick_responses[1],
            "share": _ratio(friend_quick_responses[1], friend_response_samples[1]),
        },
    }


    media_messages = total_messages - text_messages
    avg_text_length = _ratio(total_text_chars, text_messages)
    avg_per_day = _ratio(total_messages, days)
    avg_per_active_day = _ratio(total_messages, active_days)
    all_messages = total_messages + system_messages
    friends_count = sum(1 for conv in ordered_convs if conv.kind == "friend")
    unknown_conversations = sum(1 for conv in ordered_convs if conv.kind == "unknown")

    summary = {
        "total_messages": total_messages,
        "sent": sent,
        "received": received,
        "unknown_direction": unknown_direction,
        "sent_ratio": _ratio(sent, total_messages),
        "system_messages": system_messages,
        "all_messages": all_messages,
        "active_days": active_days,
        "sent_active_days": len(sent_dates),
        "received_active_days": len(received_dates),
        "days": days,
        "active_days_ratio": _ratio(active_days, days),
        "conversations": len(conversations_out),
        "friends": friends_count,
        "groups": len(group_convs),
        "official": official_count,
        "unknown_conversations": unknown_conversations,
        "avg_per_day": avg_per_day,
        "avg_per_active_day": avg_per_active_day,
        "text_messages": text_messages,
        "avg_text_length": avg_text_length,
        "total_text_chars": total_text_chars,
        "media_messages": media_messages,
        "media_ratio": _ratio(media_messages, total_messages),
        "late_night_messages": late_night_messages,
        "late_night_sent": late_night_sent,
        "late_night_received": late_night_received,
        "late_night_unknown": late_night_unknown,
        "late_night_ratio": _ratio(late_night_messages, total_messages),
        "busiest_hour": busiest_hour,
        "busiest_weekday": busiest_weekday,
        "busiest_weekday_label": WEEKDAY_LABELS[busiest_weekday],
        "peak_day": peak_day,
        "longest_streak": longest_streak,
    }

    # --- highlights (0..7, only generated when the underlying data exists) ---
    highlights: list[dict] = []

    peak_date = date.fromisoformat(peak_day["date"])
    peak_count = peak_day["count"]
    peak_top_cid, peak_top_count = max(day_conv[peak_date].items(), key=lambda item: item[1])
    peak_top_name = convs[peak_top_cid].name
    peak_avg = total_messages / days
    peak_multiple = peak_count / peak_avg if peak_avg else 0.0
    if abs(peak_multiple - 1.0) < 0.05:
        peak_body = (
            f"当天共 {peak_count:,} 条消息，与日均 {peak_avg:.1f} 条持平；"
            f"最活跃的会话是「{peak_top_name}」（{peak_top_count:,} 条）。"
        )
    else:
        peak_body = (
            f"当天共 {peak_count:,} 条消息，是日均 {peak_avg:.1f} 条的 {peak_multiple:.1f} 倍；"
            f"最活跃的会话是「{peak_top_name}」（{peak_top_count} 条）。"
        )
    peak_title = f"{peak_date.year} 年 {_md(peak_date)}" if window_start.year != window_end.year else _md(peak_date)
    highlights.append(_highlight("peak-day", "消息最多的一天", peak_title, f"{peak_count:,} 条", peak_body, "coral"))

    golden_count = hourly[busiest_hour][0]
    golden_title = f"{busiest_hour:02d}:00 – {busiest_hour + 1:02d}:00"
    golden_body = (
        f"这一小时共 {golden_count:,} 条消息，占全部消息的 {_pct(golden_count, total_messages)}，"
        "为全天消息量最高的一小时。"
    )
    highlights.append(_highlight("golden-hour", "消息最多的一小时", golden_title, f"{golden_count:,} 条", golden_body, "gold"))

    if top_contacts:
        contact = top_contacts[0]
        contact_body = (
            f"和「{contact['name']}」的消息量占全部消息的 {_pct(contact['messages'], total_messages)}，"
            f"在 {contact['active_days']} 个自然日里有过对话。"
        )
        highlights.append(
            _highlight("top-contact", "最常聊天的人", contact["name"], f"{contact['messages']:,} 条", contact_body, "jade")
        )

    if longest_chat_streak:
        chat_streak_body = (
            f"{longest_chat_streak['start']} 至 {longest_chat_streak['end']}，"
            f"连续 {longest_chat_streak['days']} 天每天都有该好友会话的非系统消息；"
            f"段内共 {longest_chat_streak['messages']:,} 条。"
        )
        highlights.append(_highlight(
            "longest-chat-streak",
            "最长连续聊天的人",
            longest_chat_streak["name"],
            f"{longest_chat_streak['days']} 天",
            chat_streak_body,
            "jade",
        ))

    if streak_length == 1:
        streak_body = f"{_md(streak_start)} 这一天有消息，是统计窗口内最长的连续活跃段。"
    else:
        streak_body = (
            f"从 {_streak_from_to(streak_start, streak_end)}，连续 {streak_length} 天每天都有消息，"
            f"共 {streak_messages:,} 条。"
        )
    highlights.append(
        _highlight(
            "longest-streak",
            "最长连续消息活跃",
            f"{streak_length} 天",
            _date_span(streak_start, streak_end),
            streak_body,
            "sky",
        )
    )

    if top_words_out:
        word = top_words_out[0]
        full_year = (
            window_start.month == 1 and window_start.day == 1
            and window_end.month == 12 and window_end.day == 31
            and window_start.year == window_end.year
        )
        ytd_scope = (
            window_start.month == 1 and window_start.day == 1
            and window_start.year == window_end.year and not full_year
            and generated_date == window_end
        )
        annual_scope = full_year or ytd_scope
        word_body = (
            f"「{word['word']}」共出现 {word['count']:,} 次，"
            f"占全部有效词频的 {_pct(word['count'], word_tokens_total)}；语料含保留会话中的他人与群聊消息。"
        )
        word_kicker = "年度热词" if annual_scope else "统计期热词"
        highlights.append(
            _highlight("top-word", word_kicker, f"「{word['word']}」", f"{word['count']:,} 次", word_body, "ink")
        )

    if top_emojis:
        top_emoji = top_emojis[0]
        emoji_body = (
            f"在文字消息里出现 {top_emoji['count']:,} 次，"
            f"占所有方括号表情的 {_pct(top_emoji['count'], emoji_total)}。"
        )
        highlights.append(
            _highlight("top-emoji", "最常用的表情", top_emoji["name"], f"{top_emoji['count']:,} 次", emoji_body, "coral")
        )


    # --- meta / period ---
    source_obj = getattr(dataset, "source", None)
    source_payload = {
        "format": str(getattr(source_obj, "format", "") or ""),
        "label": str(getattr(source_obj, "label", "") or ""),
        "note": str(getattr(source_obj, "note", "") or ""),
    }
    period = {
        "start": window_start.isoformat(),
        "end": window_end.isoformat(),
        "days": days,
        "active_days": active_days,
        "label": _period_label(window_start, window_end),
    }
    title_value = str(title) if title else DEFAULT_TITLE
    meta = {
        "title": title_value,
        "generator": GENERATOR,
        "generated_at": generated_at_value,
        "timezone": str(timezone),
        "source": source_payload,
        "period": period,
        "anonymized": bool(anonymized),
        "privacy": _PRIVACY_TEXT_ANONYMIZED if anonymized else _PRIVACY_TEXT,
    }

    # --- methodology notes, all consistent with the formulas above ---
    notes = [
        f"统计窗口为 {window_start.isoformat()} 至 {window_end.isoformat()}（{days} 个自然日），取数据集中最早与最晚消息（含系统消息）所在的本地自然日。所有日期、小时与星期均按 {timezone} 时区划分，周一为 0（周日为 6）。",
        f"总消息数只统计非系统消息（{total_messages} 条）；系统消息 {system_messages} 条单独计数，不计入时间、关系与内容统计；all_messages（{all_messages} 条）= total_messages + system_messages。",
        f"收发口径：sent = is_self 为 True（{sent} 条），received = is_self 为 False（{received} 条），unknown_direction = is_self 为 None 的 non_system 消息（{unknown_direction} 条）；sent_ratio = sent / total_messages。",
        f"活跃天数 = 统计窗口内至少含 1 条 non_system 消息的自然日数（{active_days} 天，包含收到、群聊与机器人消息，不等于本人主动活跃）；sent_active_days = 至少发出 1 条消息的天数（{len(sent_dates)} 天），received_active_days = 至少收到 1 条消息的天数（{len(received_dates)} 天）；active_days_ratio = active_days / days；avg_per_day = total_messages / days；avg_per_active_day = total_messages / active_days；media_ratio 与 late_night_ratio 的分母均为 total_messages。",
        "daily 为窗口内每个自然日（无消息的日子补 0），monthly 为窗口覆盖的连续月份（补 0），hourly 固定 24 个时段，weekday 固定 7 天；hour_weekday[weekday][hour] 为 7 行 × 24 列矩阵（周一=0）。peak_day 取 daily total 最大的日期，并列取更早；longest_streak 取最长连续活跃段，并列取更早；busiest_hour 与 busiest_weekday 取对应分桶 total 最大者，并列取更早。",
        f"late_night_messages 指本地时间 00:00–05:59（小时 0–5）的全部保留会话 non_system 消息（{late_night_messages} 条，含群聊与机器人，不等于本人发言）；其中发出 {late_night_sent} 条、收到 {late_night_received} 条、方向未知 {late_night_unknown} 条。late_night_ratio = late_night_messages / total_messages；media_messages 指 kind 不是 text 的 non_system 消息（{media_messages} 条，包含链接、转账等非媒体类型，报告展示为“非文字消息”）；avg_text_length 按文字消息 text 的 Python len 求平均（{text_messages} 条），total_text_chars 为这些文本的字符数之和。",
        f"关系榜：share 的分母统一为 total_messages；top_contacts 只取 friend 会话，top_groups 只取 group 会话，均按 messages 降序、并列按名称排序，最多 {top_n} 条；conversations 为全量会话，按 messages 降序（含 official 与 unknown），unknown_conversations 单列未分类会话数。"
        "relations.longest_chat_streak 仅统计 friend 会话的 non_system 消息：某会话在本地自然日至少有 1 条即为活跃，先计算各会话最长连续自然日段，再选全局 days 最大者；messages 为获胜段内该好友会话的 non_system 消息数。单会话内并列取 start 更早，全局并列先取 start 更早，再按时间排序消息流中的会话首次出现顺序决胜，不使用匿名化后会变化的名称或 ID；没有好友 non_system 消息时为 {}。该指标只描述记录中的连续活跃，不推断人际关系或情绪。",
        "group_speakers 取 non_system 消息量前 3 的群，各取消息量前 8 的已知发言人（含「我」）；发言人的 share 分母为该群 non_system 消息总数；participants 为出现过且可识别的不同 sender 数（含「我」），发送者为空或「未知」的消息合并为 unknown_sender_messages，不冒充一个人，也不计入 participants。群聊 self_share = 本人发出数 / 该群全部非系统消息数；top_speakers_share 为最多 5 位已知发言人合计消息数 / 该群全部非系统消息数，分母含未知方向与未知发送者；group_overview.self_participation_share = 有本人发言记录的群数 / 含非系统消息的群数。这些只描述当前筛选记录，不代表群地位或亲密度。",
        f"内容：types 只统计 non_system，按 count 降序（并列按 MESSAGE_KINDS 顺序），share 分母 total_messages；top_words 使用 {word_result.method} 分词并过滤长度 <2、含数字、纯标点、URL、方括号表情与停用词（含单字中文），语料为全部保留会话的文字消息（含他人、群聊与机器人，不等于本人用词），share 分母 word_tokens_total（{word_tokens_total}，并列按词排序）；top_emojis 从文字消息 text 中提取 [..] 方括号表情（top 10）；top_stickers 取 sticker 消息 text 的描述（top 10），sticker_count 为 sticker 消息总数（含发出、收到与方向未知）。self_text / other_text 分别给出本人与他人文字消息的字符数中位数/P90（Python len，包含空文字）；question_messages 只表示文字含 ? 或 ？，链接参数也可能命中，不等于语义提问。self_top_words 仅用本人文字，share 分母 self_word_tokens_total（{self_word_result.total_tokens}），与包含所有人的 top_words 分开。small_counts.laughter 用正则 哈+ 统计连续字符，self / other 分别对应 is_self=True / False，characters 为“哈”字总数、messages 为至少含一个“哈”的文字消息数、common_runs 按次数降序且并列取较短；不作情绪判断。sticker_streak 为同一会话中相邻非系统消息均为 sticker、且相邻间隔不超过 6 小时的最长段，其他非系统消息会切断，系统消息不计也不切断；仅当该会话没有时间范围重叠的其他表情段时才提供精确链接，同秒重叠会禁链；same_calendar_day 按报告生成日的月日汇总各年 active day，年份并列时取消息较多、再取较早。",
        "匿名化与舍入：启用 anonymize 时，好友 / 群聊 / 公众号按出现顺序映射为「好友 NN」「群聊 NN」「公众号 NN」，非自己发送人按会话内出现顺序映射为「成员 NN」，「我」与「系统」保持不变；text 与 warnings 中的原名按单遍最长匹配替换为代号（仅长度 ≥2、非保留词且非纯数字的名字；纯数字名的 sender / 会话名仍会匿名），source.path 与 source.note 置空。长非文本消息（>800 字符）仅保留前 200 字符并清洗，text 与 system 消息全文清洗。匿名模式下词频榜额外过滤代号词（成员 / 好友 / 群聊 / 公众号 / 未知会话）后再计 word_tokens_total。所有比例与平均值四舍五入保留 4 位小数；全部数字均由本数据集直接计算，无采样、无补值、无 NaN/Inf。",
        "time.yearly 在 daily 基础上按自然年汇总 total / sent / received / active_days / sent_active_days，深夜字段按消息本地年份累计；首年、末年可能不是完整自然年，不计算同比或趋势因果。conversation_sessions 统计所有保留会话的观察片段：同一 conversation_id 内相邻非系统消息超过 6 小时才切段，跨会话不串段。messages_per_session 给出段内消息量中位数/P90；span 是首末消息的观察跨度，不是持续聊天时长；most_active 取段内消息数最多者，并列按开始更早、会话名与 ID 排序；left_censored 表示该会话首个观察片段，起点可能被窗口截断。方向或消息类型筛选后由工作台关闭该指标。",
        "contact_insights 仅取消息量前 20 的 friend 会话（top_n=0 时不生成）：按时间排序，超过 6 小时无消息才切分新会话片段（恰好 6 小时仍属同段）；每个联系人的首个观察片段标为 left-censored，不把导入/筛选起点冒充主动发起，后续片段首条方向决定本人/对方发起，未知方向单列。响应间隔仅在同一片段内、相邻消息方向由对方→本人或本人→对方时计算，连续同方向自然形成 turn，取前一 turn 末条到后一 turn 首条；同秒反向切换记为顺序不明确而不记 0 秒。给出样本数、中位数与 nearest-rank P90；它不是已读回执，不覆盖群聊，也不用于评价关系或态度。quick_responses 对全部 friend 会话使用同一响应口径，within_threshold 为间隔 ≤10 秒，share 分母为各方向全部有效响应样本，不受 top_n 限制。contact_insights 另给出每段消息量、首末观察跨度，以及 two_sided_sessions：片段内同时存在本人与他人消息的数量；其占比不是回复率，未知方向不冒充任一方。方向/消息类型筛选会删除响应基线，工作台此时关闭这些指标。",
    ]

    warnings: list[str] = []
    for item in getattr(dataset, "warnings", None) or []:
        text = str(item).strip()
        if text:
            warnings.append(text)
    if invalid_timestamps:
        warnings.append(f"有 {invalid_timestamps} 条消息的时间戳无效，已从统计中忽略。")
    if unknown_direction:
        warnings.append(
            f"有 {unknown_direction} 条 non_system 消息的 is_self 为空（无法判断收发方向），"
            "已计入消息总数与时间分桶，但不计入 sent / received。"
        )
    warnings.extend(word_result.warnings)
    warnings.extend(self_word_result.warnings)
    warnings = list(dict.fromkeys(warnings))

    payload = {
        "schema_version": SCHEMA_VERSION,
        "meta": meta,
        "summary": summary,
        "highlights": highlights,
        "time": {
            "daily": daily_out,
            "monthly": monthly_out,
            "yearly": yearly_out,
            "hourly": hourly_out,
            "weekday": weekday_out,
            "hour_weekday": hour_weekday,
            "conversation_sessions": conversation_sessions,
        },
        "relations": {
            "top_contacts": top_contacts,
            "top_groups": top_groups,
            "group_speakers": group_speakers,
            "contact_insights": contact_insights,
            "longest_chat_streak": longest_chat_streak,
            "group_overview": {
                "groups": len(group_convs),
                "groups_with_self_messages": sum(conv.sent > 0 for conv in group_convs),
                "self_participation_share": _ratio(sum(conv.sent > 0 for conv in group_convs), len(group_convs)),
            },
            "quick_responses": quick_responses,
        },
        "content": {
            "types": types_out,
            "top_words": top_words_out,
            "word_tokens_total": word_tokens_total,
            "word_method": word_result.method,
            "top_emojis": top_emojis,
            "top_stickers": top_stickers,
            "sticker_count": sticker_count,
            "self_text": {
                "messages": len(self_texts),
                "length": _numeric_distribution(self_text_lengths, "characters"),
                "question_messages": self_question_messages,
                "question_share": _ratio(self_question_messages, len(self_texts)),
            },
            "other_text": {
                "messages": len(other_text_lengths),
                "length": _numeric_distribution(other_text_lengths, "characters"),
                "question_messages": other_question_messages,
                "question_share": _ratio(other_question_messages, len(other_text_lengths)),
            },
            "self_top_words": self_top_words_out,
            "self_word_tokens_total": self_word_result.total_tokens,
            "self_word_method": self_word_result.method,
            "small_counts": small_counts,
        },
        "conversations": conversations_out,
        "methodology": {"notes": notes},
        "warnings": warnings,
    }
    return payload
