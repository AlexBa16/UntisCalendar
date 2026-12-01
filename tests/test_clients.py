import pytest

from untis_gcal_sync import gcal as gcal_mod
from untis_gcal_sync.gcal import GoogleCalendar, GoogleCalendarError
from untis_gcal_sync.untis import UntisClient, UntisError


class Resp:
    def __init__(self, status, payload=None):
        self.status_code, self._payload = status, payload
        self.content = b"x" if payload is not None else b""
        self.text = str(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class StubHttp:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return self.responses.pop(0)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)


def make_calendar(responses):
    cal = GoogleCalendar.__new__(GoogleCalendar)
    cal.http = StubHttp(responses)
    cal.base = "https://example/calendars/c/events"
    cal.max_attempts = 3
    cal.service_account_email = "bot@example"
    return cal


def test_gcal_retries_rate_limit_then_succeeds(monkeypatch):
    monkeypatch.setattr(gcal_mod.time, "sleep", lambda s: None)
    limited = Resp(403, {"error": {"errors": [{"reason": "rateLimitExceeded"}]}})
    cal = make_calendar([limited, Resp(503, {}), Resp(200, {"id": "new"})])
    assert cal.insert({"summary": "x"}) == {"id": "new"}
    assert len(cal.http.calls) == 3


def test_gcal_permission_error_is_explained():
    cal = make_calendar([Resp(403, {"error": {"errors": [{"reason": "forbidden"}]}})])
    with pytest.raises(GoogleCalendarError, match="Make changes to events"):
        cal.insert({})


def test_gcal_delete_ignores_already_gone():
    make_calendar([Resp(410, {"error": {}})]).delete("abc")


def test_gcal_list_paginates():
    cal = make_calendar([Resp(200, {"items": [{"id": 1}], "nextPageToken": "t"}), Resp(200, {"items": [{"id": 2}]})])
    assert [e["id"] for e in cal.list_synced("a", "b")] == [1, 2]
    assert cal.http.calls[1][2]["params"]["pageToken"] == "t"
    assert cal.http.calls[0][2]["params"]["privateExtendedProperty"] == "untisSync=1"


def test_untis_login_and_timetable_request():
    client = UntisClient("nessa.webuntis.com", "school", "u", "p")
    client.http = StubHttp([Resp(200, {"result": {"sessionId": "s", "personType": 5, "personId": 9}}),
                            Resp(200, {"result": [{"id": 1}]})])
    assert client.login()["personId"] == 9
    from datetime import date
    assert client.timetable(5, 9, date(2026, 12, 1), date(2026, 12, 5)) == [{"id": 1}]
    _, url, kw = client.http.calls[1]
    assert url == "https://nessa.webuntis.com/WebUntis/jsonrpc.do" and kw["params"] == {"school": "school"}
    opts = kw["json"]["params"]["options"]
    assert opts["element"] == {"id": 9, "type": 5}
    assert (opts["startDate"], opts["endDate"]) == (20261201, 20261205)


def test_untis_bad_credentials_message():
    client = UntisClient("h", "s", "u", "p")
    client.http = StubHttp([Resp(200, {"error": {"code": -8504, "message": "bad credentials"}})])
    with pytest.raises(UntisError, match="bad username or password"):
        client.login()


def test_untis_unknown_school_message():
    client = UntisClient("myschool.webuntis.com", "wrong", "u", "p")
    client.http = StubHttp([Resp(200, {"error": {"code": -8500, "message": "invalid schoolname"}})])
    with pytest.raises(UntisError, match="school 'wrong' not found on myschool.webuntis.com"):
        client.login()


def test_gcal_permission_error_for_personal_login_does_not_mention_sharing():
    cal = make_calendar([Resp(403, {"error": {"errors": [{"reason": "forbidden"}]}})])
    cal.service_account_email = None
    with pytest.raises(GoogleCalendarError, match="account you logged in with"):
        cal.insert({})


def test_gcal_expired_login_is_explained():
    from google.auth.exceptions import RefreshError

    class Failing:
        def request(self, *a, **kw):
            raise RefreshError("invalid_grant: Token has been expired or revoked.")

    cal = make_calendar([])
    cal.http, cal.service_account_email = Failing(), None
    with pytest.raises(GoogleCalendarError, match="untis_gcal_sync.login"):
        cal.list_synced("a", "b")


def test_gcal_builds_user_credentials_from_saved_login():
    info = {"type": "authorized_user", "client_id": "id", "client_secret": "s", "refresh_token": "r"}
    cal = GoogleCalendar("c@group.calendar.google.com", info)
    assert cal.service_account_email is None
    assert cal.http.credentials.refresh_token == "r"


def test_login_token_info_keeps_only_refresh_fields():
    from types import SimpleNamespace
    from untis_gcal_sync.login import token_info

    creds = SimpleNamespace(client_id="id", client_secret="s", refresh_token="r", token="short-lived")
    assert token_info(creds) == {"type": "authorized_user", "client_id": "id",
                                 "client_secret": "s", "refresh_token": "r"}


def test_login_writes_token_into_env_file(tmp_path):
    import os
    from untis_gcal_sync.login import set_env_value

    env = tmp_path / ".env"
    env.write_text("UNTIS_USERNAME=me\n# GOOGLE_CREDENTIALS_JSON=old comment\nGOOGLE_CREDENTIALS_JSON=\n")
    set_env_value(env, "GOOGLE_CREDENTIALS_JSON", "abc")
    assert env.read_text() == "UNTIS_USERNAME=me\n# GOOGLE_CREDENTIALS_JSON=old comment\nGOOGLE_CREDENTIALS_JSON=abc\n"
    assert os.stat(env).st_mode & 0o777 == 0o600

    new = tmp_path / "new.env"
    set_env_value(new, "GOOGLE_CREDENTIALS_JSON", "xyz")
    assert new.read_text() == "GOOGLE_CREDENTIALS_JSON=xyz\n"


def test_loop_keeps_going_after_a_failed_run_and_stops_on_signal():
    import threading
    from untis_gcal_sync.__main__ import sync_forever

    stop, calls = threading.Event(), []

    def fake_run(cfg, dry_run):
        calls.append(dry_run)
        if len(calls) == 1:
            raise RuntimeError("WebUntis down")
        stop.set()

    sync_forever(object(), 0, stop, dry_run=True, run_sync=fake_run)
    assert calls == [True, True]
