"""Turn raw WebUntis periods into Google Calendar event bodies."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo
from typing import Iterable, Optional

# Bump when the event layout changes so every event gets rewritten once.
FORMAT_VERSION = "1"

# Private extended property that marks events owned by this tool.
MARKER = "untisSync"

STATUS_PREFIX = {"cancelled": "❌ ", "irregular": "🔄 "}
STATUS_LABEL = {"cancelled": "Cancelled", "irregular": "Changed / substitution"}
STATUS_COLOR = {"cancelled": "11", "irregular": "5"}  # Tomato, Banana


@dataclass(frozen=True)
class Lesson:
    ids: tuple[int, ...]
    start: datetime
    end: datetime
    subject: str
    teachers: tuple[str, ...] = ()
    rooms: tuple[str, ...] = ()
    classes: tuple[str, ...] = ()
    status: str = "regular"  # regular | cancelled | irregular
    notes: tuple[str, ...] = ()
    changes: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return "-".join(str(i) for i in sorted(self.ids))

    def signature(self) -> tuple:
        return (self.subject, self.teachers, self.rooms, self.classes, self.status)


def _uniq(items: Iterable[str]) -> tuple[str, ...]:
    seen, out = set(), []
    for item in items:
        item = (item or "").strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return tuple(out)


def _pick(item: dict, prefer_long: bool, prefix: str = "") -> str:
    long_, short = item.get(prefix + "longname"), item.get(prefix + "name")
    return (long_ or short or "") if prefer_long else (short or long_ or "")


def _elements(items, label: str, prefer_long: bool) -> tuple[tuple[str, ...], list[str]]:
    """Return display names plus 'Room: A → B' style change notes."""
    names, changes = [], []
    for item in items or ():
        name = _pick(item, prefer_long)
        if name:
            names.append(name)
        original = _pick(item, prefer_long, "org")
        if original and original != name:
            changes.append(f"{label}: {original} → {name or '–'}")
    return _uniq(names), changes


def _datetime(day: int, hhmm: int, tz: tzinfo) -> datetime:
    return datetime(day // 10000, day // 100 % 100, day % 100, hhmm // 100, hhmm % 100, tzinfo=tz)


def parse_period(period: dict, tz: tzinfo, subject_style: str = "long") -> Lesson:
    subjects, subject_changes = _elements(period.get("su"), "Subject", subject_style == "long")
    teachers, teacher_changes = _elements(period.get("te"), "Teacher", True)
    rooms, room_changes = _elements(period.get("ro"), "Room", False)
    classes, _ = _elements(period.get("kl"), "Class", False)

    notes = [period.get("substText"), period.get("lstext"), period.get("info")]
    subject = " / ".join(subjects)
    if not subject:
        # Events, exams, office hours etc. may have no subject.
        subject = next((n for n in notes if n), None) or period.get("activityType") or "Lesson"

    code = period.get("code")
    status = code if code in ("cancelled", "irregular") else "regular"

    return Lesson(
        ids=(int(period["id"]),),
        start=_datetime(period["date"], period["startTime"], tz),
        end=_datetime(period["date"], period["endTime"], tz),
        subject=subject,
        teachers=teachers,
        rooms=rooms,
        classes=classes,
        status=status,
        notes=_uniq(n for n in notes if n != subject),
        changes=_uniq(subject_changes + teacher_changes + room_changes),
    )


def merge_lessons(lessons: Iterable[Lesson], max_gap_minutes: Optional[int]) -> list[Lesson]:
    """Fold identical overlapping lessons together, and - if max_gap_minutes is
    not None - join consecutive identical lessons (double periods) separated by
    at most that many minutes."""
    gap = timedelta(minutes=max_gap_minutes) if max_gap_minutes is not None else None
    result: list[Lesson] = []
    last_by_sig: dict[tuple, int] = {}
    for lesson in sorted(lessons, key=lambda l: (l.start, l.end, l.key)):
        sig = lesson.signature()
        idx = last_by_sig.get(sig)
        if idx is not None:
            prev = result[idx]
            if lesson.start < prev.end or (gap is not None and lesson.start <= prev.end + gap):
                result[idx] = replace(
                    prev,
                    ids=prev.ids + lesson.ids,
                    end=max(prev.end, lesson.end),
                    notes=_uniq(prev.notes + lesson.notes),
                    changes=_uniq(prev.changes + lesson.changes),
                )
                continue
        last_by_sig[sig] = len(result)
        result.append(lesson)
    return result


def to_event(lesson: Lesson, timezone: str, reminder_minutes: Optional[int] = None) -> dict:
    lines = []
    if lesson.status in STATUS_LABEL:
        lines.append(f"Status: {STATUS_LABEL[lesson.status]}")
    lines.extend(lesson.changes)
    if lesson.teachers:
        lines.append("Teacher: " + ", ".join(lesson.teachers))
    if lesson.rooms:
        lines.append("Room: " + ", ".join(lesson.rooms))
    if lesson.classes:
        lines.append("Class: " + ", ".join(lesson.classes))
    lines.extend(lesson.notes)
    lines += ["", "Synced automatically from WebUntis – manual edits may be overwritten."]

    overrides = [{"method": "popup", "minutes": reminder_minutes}] if reminder_minutes is not None else []
    body = {
        "summary": STATUS_PREFIX.get(lesson.status, "") + lesson.subject,
        "location": ", ".join(lesson.rooms),
        "description": "\n".join(lines).strip(),
        "start": {"dateTime": lesson.start.isoformat(), "timeZone": timezone},
        "end": {"dateTime": lesson.end.isoformat(), "timeZone": timezone},
        "transparency": "transparent" if lesson.status == "cancelled" else "opaque",
        "reminders": {"useDefault": False, "overrides": overrides},
    }
    if lesson.status in STATUS_COLOR:
        body["colorId"] = STATUS_COLOR[lesson.status]

    digest = hashlib.sha256(
        (FORMAT_VERSION + json.dumps(body, sort_keys=True, ensure_ascii=False)).encode("utf-8")
    ).hexdigest()[:20]
    body["extendedProperties"] = {"private": {MARKER: "1", "untisKey": lesson.key, "untisHash": digest}}
    return body
