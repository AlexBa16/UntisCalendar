"""Minimal client for the WebUntis JSON-RPC API."""

from __future__ import annotations

import itertools
import logging
from datetime import date

import requests

log = logging.getLogger(__name__)

# Element types used by getTimetable.
ELEMENT_CLASS = 1
ELEMENT_TEACHER = 2
ELEMENT_SUBJECT = 3
ELEMENT_ROOM = 4
ELEMENT_STUDENT = 5


class UntisError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(f"WebUntis error {code}: {message}")
        self.code = code


def _untis_date(d: date) -> int:
    return int(d.strftime("%Y%m%d"))


def _parse_untis_date(value: int) -> date:
    return date(value // 10000, value // 100 % 100, value % 100)


class UntisClient:
    def __init__(self, server: str, school: str, username: str, password: str,
                 client_name: str = "untis-gcal-sync", timeout: float = 30):
        self.url = f"https://{server}/WebUntis/jsonrpc.do"
        self.school = school
        self.username = username
        self.password = password
        self.client_name = client_name
        self.timeout = timeout
        self.http = requests.Session()
        self.http.headers["User-Agent"] = client_name
        self._ids = itertools.count(1)
        self.auth: dict | None = None

    def __enter__(self):
        self.login()
        return self

    def __exit__(self, *exc):
        self.logout()

    def _call(self, method: str, params=None):
        payload = {"id": str(next(self._ids)), "method": method,
                   "params": params if params is not None else {}, "jsonrpc": "2.0"}
        resp = self.http.post(self.url, params={"school": self.school}, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            err = data["error"]
            raise UntisError(err.get("code"), err.get("message"))
        return data.get("result")

    def login(self) -> dict:
        try:
            self.auth = self._call("authenticate", {
                "user": self.username, "password": self.password, "client": self.client_name,
            })
        except UntisError as exc:
            if exc.code == -8500:
                raise UntisError(exc.code, f"school {self.school!r} not found on {self.url.split('/')[2]} (set "
                                 "UNTIS_SCHOOL to your school's login name, the 'school=' value in its old "
                                 "WebUntis login URL)") from None
            if exc.code == -8504:
                raise UntisError(exc.code, "bad username or password (check UNTIS_USERNAME / "
                                 "UNTIS_PASSWORD; school SSO-only accounts are not supported)") from None
            raise
        log.debug("Logged in to WebUntis: %s", {k: v for k, v in self.auth.items() if k != "sessionId"})
        return self.auth

    def logout(self) -> None:
        if self.auth is None:
            return
        try:
            self._call("logout")
        except Exception:  # best effort
            pass
        self.auth = None

    def schoolyears(self) -> list[tuple[date, date]]:
        years = self._call("getSchoolyears") or []
        return [(_parse_untis_date(y["startDate"]), _parse_untis_date(y["endDate"])) for y in years]

    def timetable(self, element_type: int, element_id: int, start: date, end: date) -> list[dict]:
        fields = ["id", "name", "longname"]
        options = {
            "element": {"id": element_id, "type": element_type},
            "startDate": _untis_date(start),
            "endDate": _untis_date(end),
            "showInfo": True,
            "showSubstText": True,
            "showLsText": True,
            "showLsNumber": True,
            "showStudentgroup": True,
            "klasseFields": fields,
            "roomFields": fields,
            "subjectFields": fields,
            "teacherFields": fields,
        }
        return self._call("getTimetable", {"options": options}) or []
