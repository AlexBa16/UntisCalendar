"""Compare the WebUntis timetable with the calendar and apply the difference."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import Config
from .events import combine_parallel, merge_lessons, parse_period, summarize_days, to_event
from .untis import ELEMENT_CLASS, ELEMENT_STUDENT, ELEMENT_TEACHER, UntisClient, UntisError

log = logging.getLogger(__name__)


@dataclass
class SyncPlan:
    create: list[dict] = field(default_factory=list)
    update: list[tuple[str, dict]] = field(default_factory=list)
    delete: list[tuple[str, str]] = field(default_factory=list)  # (event id, summary)
    unchanged: int = 0


def _props(event: dict) -> dict:
    return (event.get("extendedProperties") or {}).get("private") or {}


def plan_sync(desired: dict[str, dict], existing: list[dict]) -> SyncPlan:
    plan = SyncPlan()
    by_key: dict[str, dict] = {}
    for event in existing:
        key = _props(event).get("untisKey")
        if not key or key in by_key:  # malformed or duplicate
            plan.delete.append((event["id"], event.get("summary", "")))
            continue
        by_key[key] = event

    for key, body in desired.items():
        event = by_key.pop(key, None)
        if event is None:
            plan.create.append(body)
        elif _props(event).get("untisHash") != _props(body).get("untisHash"):
            plan.update.append((event["id"], body))
        else:
            plan.unchanged += 1

    plan.delete.extend((e["id"], e.get("summary", "")) for e in by_key.values())
    return plan


def resolve_element(cfg: Config, auth: dict) -> tuple[int, int]:
    if cfg.element_type is not None:
        return cfg.element_type, cfg.element_id
    person_type, person_id = auth.get("personType"), auth.get("personId")
    if person_type in (ELEMENT_STUDENT, ELEMENT_TEACHER) and person_id:
        return person_type, person_id
    if auth.get("klasseId"):
        return ELEMENT_CLASS, auth["klasseId"]
    raise UntisError(None, "could not determine whose timetable to sync; set UNTIS_ELEMENT_TYPE "
                           "and UNTIS_ELEMENT_ID (e.g. type 1 + class id, or type 5 + student id)")


def fetch_periods(untis: UntisClient, element: tuple[int, int], start: date, end: date) -> list[dict]:
    """Fetch the timetable, split at school-year boundaries (WebUntis rejects
    ranges that leave the school year)."""
    try:
        years = untis.schoolyears()
    except UntisError as exc:
        log.debug("getSchoolyears failed (%s); fetching the whole range", exc)
        years = []

    if years:
        ranges = [(max(start, ys), min(end, ye)) for ys, ye in years if max(start, ys) <= min(end, ye)]
    else:
        ranges = [(start, end)]

    periods: list[dict] = []
    for s, e in ranges:
        periods.extend(untis.timetable(element[0], element[1], s, e))
    return periods


def build_events(cfg: Config, periods: list[dict]) -> dict[str, dict]:
    tz = ZoneInfo(cfg.timezone)
    lessons = [parse_period(p, tz, cfg.subject_style) for p in periods]
    if cfg.cancelled_mode == "delete":
        lessons = [l for l in lessons if l.status != "cancelled"]
    if cfg.combine_parallel:
        lessons = combine_parallel(lessons)
    lessons = merge_lessons(lessons, cfg.merge_max_gap_minutes if cfg.merge_lessons else None)
    if cfg.one_event_per_day:
        return {key: to_event(block, cfg.timezone, cfg.reminder_minutes, key=key)
                for key, block in summarize_days(lessons, cfg.day_event_title)}
    return {l.key: to_event(l, cfg.timezone, cfg.reminder_minutes) for l in lessons}


def run(cfg: Config, dry_run: bool = False, *, untis_factory=None, calendar_factory=None,
        today: date | None = None) -> SyncPlan:
    tz = ZoneInfo(cfg.timezone)
    today = today or datetime.now(tz).date()
    start, end = today - timedelta(days=cfg.days_past), today + timedelta(days=cfg.days_ahead)

    untis_factory = untis_factory or (lambda: UntisClient(
        cfg.untis_server, cfg.untis_school, cfg.untis_username, cfg.untis_password))
    if calendar_factory is None:
        from .gcal import GoogleCalendar
        calendar_factory = lambda: GoogleCalendar(cfg.calendar_id, cfg.google_credentials)  # noqa: E731

    with untis_factory() as untis:
        element = resolve_element(cfg, untis.auth)
        log.info("Fetching WebUntis timetable %s to %s (element type %s, id %s)", start, end, *element)
        periods = fetch_periods(untis, element, start, end)

    desired = build_events(cfg, periods)

    calendar = calendar_factory()
    time_min = datetime.combine(start, time.min, tz).isoformat()
    time_max = datetime.combine(end + timedelta(days=1), time.min, tz).isoformat()
    existing = calendar.list_synced(time_min, time_max)

    plan = plan_sync(desired, existing)
    if not periods and plan.delete:
        log.warning("WebUntis returned no lessons at all; not deleting %d existing events to be safe",
                    len(plan.delete))
        plan.delete = []

    log.info("%d lessons -> %d events; calendar has %d. Create %d, update %d, delete %d, unchanged %d.",
             len(periods), len(desired), len(existing),
             len(plan.create), len(plan.update), len(plan.delete), plan.unchanged)

    prefix = "[dry run] " if dry_run else ""
    for body in plan.create:
        log.info("%screate  %s  %s", prefix, body["start"]["dateTime"], body["summary"])
        if not dry_run:
            calendar.insert(body)
    for event_id, body in plan.update:
        log.info("%supdate  %s  %s", prefix, body["start"]["dateTime"], body["summary"])
        if not dry_run:
            calendar.update(event_id, body)
    for event_id, summary in plan.delete:
        log.info("%sdelete  %s", prefix, summary)
        if not dry_run:
            calendar.delete(event_id)
    return plan
