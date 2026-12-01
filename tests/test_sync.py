from datetime import date
from zoneinfo import ZoneInfo

import pytest

from untis_gcal_sync.config import Config, ConfigError
from untis_gcal_sync.events import combine_parallel, merge_lessons, parse_period, to_event
from untis_gcal_sync.sync import build_events, plan_sync, run

TZ = ZoneInfo("Europe/Berlin")

BASE_ENV = {
    "UNTIS_SERVER": "nessa.webuntis.com",
    "UNTIS_SCHOOL": "demo-school",
    "UNTIS_USERNAME": "student",
    "UNTIS_PASSWORD": "secret",
    "GOOGLE_CALENDAR_ID": "abc@group.calendar.google.com",
    "GOOGLE_SERVICE_ACCOUNT_JSON": '{"client_email": "bot@x.iam.gserviceaccount.com"}',
}


def make_cfg(**overrides):
    env = dict(BASE_ENV)
    env.update({k: str(v) for k, v in overrides.items()})
    return Config.from_env(env)


def period(pid, day, start, end, subject="M", subject_long="Mathematik", teacher="Müller",
           room="R101", code=None, **extra):
    p = {
        "id": pid, "date": day, "startTime": start, "endTime": end,
        "kl": [{"id": 1, "name": "10a", "longname": "Klasse 10a"}],
        "te": [{"id": 2, "name": "MUE", "longname": teacher}],
        "su": [{"id": 3, "name": subject, "longname": subject_long}],
        "ro": [{"id": 4, "name": room, "longname": "Raum " + room}],
    }
    if code:
        p["code"] = code
    p.update(extra)
    return p


# --- config -----------------------------------------------------------------

def test_config_parses_school_from_full_url():
    env = dict(BASE_ENV, UNTIS_SERVER="https://nessa.webuntis.com/WebUntis/?school=my-school#/basic/login")
    del env["UNTIS_SCHOOL"]
    cfg = Config.from_env(env)
    assert cfg.untis_server == "nessa.webuntis.com"
    assert cfg.untis_school == "my-school"


def test_config_new_ui_url_uses_subdomain_as_school():
    env = dict(BASE_ENV, UNTIS_SERVER="https://myschool.webuntis.com/timetable/my-student")
    del env["UNTIS_SCHOOL"]
    cfg = Config.from_env(env)
    assert (cfg.untis_server, cfg.untis_school) == ("myschool.webuntis.com", "myschool")


def test_config_explicit_school_wins_over_subdomain():
    cfg = make_cfg(UNTIS_SERVER="myschool.webuntis.com", UNTIS_SCHOOL="other")
    assert cfg.untis_school == "other"


def test_config_repr_hides_secrets():
    cfg = make_cfg(UNTIS_PASSWORD="hunter2")
    assert "hunter2" not in repr(cfg) and "client_email" not in repr(cfg)


def test_config_blank_optional_values_use_defaults():
    cfg = make_cfg(TIMEZONE="", DAYS_AHEAD="", MERGE_LESSONS="")
    assert cfg.timezone == "Europe/Berlin" and cfg.days_ahead == 28 and cfg.merge_lessons


def test_config_rejects_bad_values():
    with pytest.raises(ConfigError):
        make_cfg(CANCELLED_LESSONS="hide")
    with pytest.raises(ConfigError):
        make_cfg(TIMEZONE="Mars/Olympus")
    with pytest.raises(ConfigError):
        make_cfg(UNTIS_ELEMENT_TYPE="1")


USER_LOGIN = '{"type": "authorized_user", "client_id": "id", "client_secret": "s", "refresh_token": "r"}'


def test_config_accepts_personal_login_json_and_file(tmp_path):
    env = dict(BASE_ENV, GOOGLE_CREDENTIALS_JSON=USER_LOGIN)
    del env["GOOGLE_SERVICE_ACCOUNT_JSON"]
    assert Config.from_env(env).google_credentials["refresh_token"] == "r"

    token = tmp_path / "google-token.json"
    token.write_text(USER_LOGIN)
    del env["GOOGLE_CREDENTIALS_JSON"]
    env["GOOGLE_CREDENTIALS_FILE"] = str(token)
    assert Config.from_env(env).google_credentials["type"] == "authorized_user"


def test_config_accepts_base64_login_as_written_by_login_command():
    import base64
    cfg = make_cfg(GOOGLE_CREDENTIALS_JSON=base64.b64encode(USER_LOGIN.encode()).decode())
    assert cfg.google_credentials["refresh_token"] == "r"


def test_config_personal_login_takes_precedence_over_service_account():
    cfg = make_cfg(GOOGLE_CREDENTIALS_JSON=USER_LOGIN)
    assert cfg.google_credentials["type"] == "authorized_user"


def test_config_rejects_incomplete_personal_login():
    with pytest.raises(ConfigError, match="refresh_token"):
        make_cfg(GOOGLE_CREDENTIALS_JSON='{"type": "authorized_user", "client_id": "id", "client_secret": "s"}')


def test_config_requires_some_google_credentials():
    env = dict(BASE_ENV)
    del env["GOOGLE_SERVICE_ACCOUNT_JSON"]
    with pytest.raises(ConfigError, match="untis_gcal_sync.login"):
        Config.from_env(env)


# --- parsing & merging --------------------------------------------------------

def test_parse_period_basic():
    lesson = parse_period(period(10, 20261201, 755, 840, substText="bring calculator"), TZ)
    assert lesson.subject == "Mathematik"
    assert lesson.start.isoformat() == "2026-12-01T07:55:00+01:00"
    assert lesson.end.isoformat() == "2026-12-01T08:40:00+01:00"
    assert lesson.teachers == ("Müller",)
    assert lesson.rooms == ("R101",)
    assert lesson.notes == ("bring calculator",)
    assert lesson.status == "regular"


def test_parse_period_short_subject_and_room_change():
    p = period(10, 20261201, 755, 840, code="irregular")
    p["ro"][0].update(orgid=9, orgname="R202")
    lesson = parse_period(p, TZ, subject_style="short")
    assert lesson.subject == "M"
    assert lesson.status == "irregular"
    assert lesson.changes == ("Room: R202 → R101",)


def test_parse_period_without_subject_uses_text():
    p = period(11, 20261201, 1000, 1100, lstext="Wandertag")
    p["su"] = []
    assert parse_period(p, TZ).subject == "Wandertag"
    assert parse_period(p, TZ).notes == ()


def test_merge_double_periods_but_not_different_lessons():
    lessons = [parse_period(p, TZ) for p in [
        period(1, 20261201, 755, 840),
        period(2, 20261201, 845, 930),            # same lesson after 5 min break -> merge
        period(3, 20261201, 950, 1035, subject="D", subject_long="Deutsch"),
        period(4, 20261201, 1100, 1145, subject="D", subject_long="Deutsch"),  # 25 min gap -> separate
        period(5, 20261202, 755, 840),            # next day -> separate
    ]]
    merged = merge_lessons(lessons, 10)
    assert [(l.key, l.start.strftime("%H%M"), l.end.strftime("%H%M")) for l in merged] == [
        ("1-2", "0755", "0930"), ("3", "0950", "1035"), ("4", "1100", "1145"), ("5", "0755", "0840"),
    ]


def test_merge_disabled_only_folds_duplicates():
    lessons = [parse_period(p, TZ) for p in [
        period(1, 20261201, 755, 840), period(2, 20261201, 755, 840), period(3, 20261201, 845, 930),
    ]]
    assert [l.key for l in merge_lessons(lessons, None)] == ["1-2", "3"]


def test_cancelled_not_merged_with_regular():
    lessons = [parse_period(p, TZ) for p in [
        period(1, 20261201, 755, 840), period(2, 20261201, 845, 930, code="cancelled"),
    ]]
    assert len(merge_lessons(lessons, 10)) == 2


def test_to_event_cancelled():
    lesson = parse_period(period(1, 20261201, 755, 840, code="cancelled"), TZ)
    ev = to_event(lesson, "Europe/Berlin", reminder_minutes=10)
    assert ev["summary"] == "❌ Mathematik"
    assert ev["colorId"] == "11"
    assert ev["transparency"] == "transparent"
    assert ev["location"] == "R101"
    assert "Status: Cancelled" in ev["description"]
    assert ev["reminders"] == {"useDefault": False, "overrides": [{"method": "popup", "minutes": 10}]}
    assert ev["extendedProperties"]["private"]["untisKey"] == "1"


def test_hash_changes_when_content_changes():
    a = to_event(parse_period(period(1, 20261201, 755, 840), TZ), "Europe/Berlin")
    b = to_event(parse_period(period(1, 20261201, 755, 840, room="R999"), TZ), "Europe/Berlin")
    c = to_event(parse_period(period(1, 20261201, 755, 840), TZ), "Europe/Berlin")
    h = lambda e: e["extendedProperties"]["private"]["untisHash"]  # noqa: E731
    assert h(a) != h(b) and h(a) == h(c)


def test_cancelled_delete_mode_drops_lessons():
    cfg = make_cfg(CANCELLED_LESSONS="delete")
    events = build_events(cfg, [period(1, 20261201, 755, 840, code="cancelled"), period(2, 20261201, 950, 1035)])
    assert list(events) == ["2"]


# --- planning -----------------------------------------------------------------

def existing_event(event_id, body):
    return {"id": event_id, "summary": body["summary"], "extendedProperties": body["extendedProperties"]}


def test_plan_sync():
    cfg = make_cfg()
    old = build_events(cfg, [period(1, 20261201, 755, 840), period(2, 20261202, 755, 840),
                             period(3, 20261203, 755, 840)])
    new = build_events(cfg, [period(1, 20261201, 755, 840),                    # unchanged
                             period(2, 20261202, 755, 840, code="cancelled"),  # changed
                             period(4, 20261204, 755, 840)])                   # new; 3 removed
    existing = [existing_event(f"ev{k}", b) for k, b in old.items()]
    existing.append(existing_event("dup", old["1"]))  # duplicate -> deleted
    plan = plan_sync(new, existing)
    assert plan.unchanged == 1
    assert [e for e, _ in plan.update] == ["ev2"]
    assert [b["extendedProperties"]["private"]["untisKey"] for b in plan.create] == ["4"]
    assert sorted(e for e, _ in plan.delete) == ["dup", "ev3"]


# --- end to end with fakes ------------------------------------------------------

class FakeUntis:
    def __init__(self, periods, years=None):
        self.periods, self.years, self.calls = periods, years, []
        self.auth = {"personType": 5, "personId": 42, "klasseId": 7}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def schoolyears(self):
        return self.years or []

    def timetable(self, etype, eid, start, end):
        self.calls.append((etype, eid, start, end))
        return self.periods


class FakeCalendar:
    def __init__(self):
        self.events, self.next_id = {}, 0

    def list_synced(self, time_min, time_max):
        return [dict(e, id=i) for i, e in self.events.items()]

    def insert(self, body):
        self.next_id += 1
        self.events[f"e{self.next_id}"] = body

    def update(self, event_id, body):
        self.events[event_id] = body

    def delete(self, event_id):
        del self.events[event_id]


def test_run_end_to_end_is_idempotent():
    cfg = make_cfg()
    untis = FakeUntis([period(1, 20261201, 755, 840), period(2, 20261201, 845, 930)])
    cal = FakeCalendar()
    plan = run(cfg, untis_factory=lambda: untis, calendar_factory=lambda: cal, today=date(2026, 12, 1))
    assert len(plan.create) == 1 and len(cal.events) == 1  # double period merged
    assert untis.calls[0][:2] == (5, 42)

    plan = run(cfg, untis_factory=lambda: untis, calendar_factory=lambda: cal, today=date(2026, 12, 1))
    assert (len(plan.create), len(plan.update), len(plan.delete), plan.unchanged) == (0, 0, 0, 1)

    untis.periods = [period(1, 20261201, 755, 840, code="cancelled")]
    run(cfg, untis_factory=lambda: untis, calendar_factory=lambda: cal, today=date(2026, 12, 1))
    assert [e["summary"] for e in cal.events.values()] == ["❌ Mathematik"]


def test_run_dry_run_writes_nothing():
    cal = FakeCalendar()
    run(make_cfg(), dry_run=True, untis_factory=lambda: FakeUntis([period(1, 20261201, 755, 840)]),
        calendar_factory=lambda: cal, today=date(2026, 12, 1))
    assert cal.events == {}


def test_run_keeps_events_when_untis_returns_nothing():
    cfg, cal = make_cfg(), FakeCalendar()
    run(cfg, untis_factory=lambda: FakeUntis([period(1, 20261201, 755, 840)]),
        calendar_factory=lambda: cal, today=date(2026, 12, 1))
    run(cfg, untis_factory=lambda: FakeUntis([]), calendar_factory=lambda: cal, today=date(2026, 12, 1))
    assert len(cal.events) == 1


def test_run_clips_range_to_school_years():
    untis = FakeUntis([], years=[(date(2025, 9, 1), date(2026, 7, 31)), (date(2026, 9, 7), date(2027, 7, 30))])
    run(make_cfg(), untis_factory=lambda: untis, calendar_factory=FakeCalendar, today=date(2026, 9, 1))
    assert [(s, e) for _, _, s, e in untis.calls] == [(date(2026, 9, 7), date(2026, 9, 29))]


# --- parallel lessons -------------------------------------------------------

def test_combine_parallel_lessons_with_different_teacher_or_room():
    lessons = [parse_period(p, TZ) for p in [
        period(1, 20261201, 755, 840, teacher="Müller", room="R101"),
        period(2, 20261201, 755, 840, teacher="Schmidt", room="R102"),
        period(3, 20261201, 755, 840, teacher="Weber", room="R101"),
        period(4, 20261201, 755, 840, subject="D", subject_long="Deutsch"),  # other subject -> separate
        period(5, 20261201, 845, 930, teacher="Schmidt"),                    # other time -> separate
    ]]
    combined = combine_parallel(lessons)
    assert [l.key for l in combined] == ["1-2-3", "4", "5"]
    assert combined[0].teachers == ("Müller", "Schmidt", "Weber")
    assert combined[0].rooms == ("R101", "R102")


def test_combine_parallel_keeps_cancelled_group_separate():
    lessons = [parse_period(p, TZ) for p in [
        period(1, 20261201, 755, 840, teacher="Müller"),
        period(2, 20261201, 755, 840, teacher="Schmidt", code="cancelled"),
    ]]
    assert len(combine_parallel(lessons)) == 2


def test_build_events_combines_parallel_then_merges_double_periods():
    periods = [
        period(1, 20261201, 755, 840, teacher="Weber", room="R102"),
        period(2, 20261201, 755, 840, teacher="Müller", room="R101"),
        period(3, 20261201, 845, 930, teacher="Müller", room="R101"),
        period(4, 20261201, 845, 930, teacher="Weber", room="R102"),
    ]
    events = build_events(make_cfg(), periods)
    assert list(events) == ["1-2-3-4"]
    event = events["1-2-3-4"]
    assert event["location"] == "R101, R102"
    assert "Teacher: Müller, Weber" in event["description"]
    assert len(build_events(make_cfg(COMBINE_PARALLEL_LESSONS="false"), periods)) == 2


# --- one event per day ------------------------------------------------------

def test_one_event_per_day_spans_first_to_last_held_lesson():
    periods = [
        period(1, 20261201, 755, 840, code="cancelled"),                       # cancelled first lesson
        period(2, 20261201, 845, 930, subject="D", subject_long="Deutsch"),
        period(3, 20261201, 1330, 1415, subject="E", subject_long="Englisch"),
        period(4, 20261202, 950, 1035),
        period(5, 20261203, 755, 840, code="cancelled"),                       # whole day cancelled
    ]
    events = build_events(make_cfg(ONE_EVENT_PER_DAY="true"), periods)
    assert list(events) == ["day-20261201", "day-20261202"]
    day = events["day-20261201"]
    assert day["summary"] == "School"
    assert day["start"]["dateTime"].startswith("2026-12-01T08:45")
    assert day["end"]["dateTime"].startswith("2026-12-01T14:15")
    assert "❌ Mathematik" in day["description"] and "Englisch (R101)" in day["description"]
    assert day["extendedProperties"]["private"]["untisKey"] == "day-20261201"


def test_one_event_per_day_custom_title_and_stable_key():
    cfg = make_cfg(ONE_EVENT_PER_DAY="true", DAY_EVENT_TITLE="Schule")
    old = build_events(cfg, [period(1, 20261201, 755, 840)])
    new = build_events(cfg, [period(1, 20261201, 755, 840), period(2, 20261201, 845, 930, subject="D")])
    assert old["day-20261201"]["summary"] == "Schule"
    plan = plan_sync(new, [dict(body, id="ev1") for body in old.values()])
    assert len(plan.update) == 1 and not plan.create and not plan.delete
