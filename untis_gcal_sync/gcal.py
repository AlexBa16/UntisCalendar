"""Thin Google Calendar REST client, logged in as you (OAuth) or as a service account."""

from __future__ import annotations

import logging
import random
import time
from urllib.parse import quote

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import credentials as user_credentials
from google.oauth2 import service_account

from .config import is_user_credentials
from .events import MARKER

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
API = "https://www.googleapis.com/calendar/v3"
RETRY_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}


class GoogleCalendarError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GoogleCalendar:
    def __init__(self, calendar_id: str, credentials_info: dict, max_attempts: int = 6):
        if is_user_credentials(credentials_info):
            creds = user_credentials.Credentials.from_authorized_user_info(credentials_info, scopes=SCOPES)
            self.service_account_email = None
        else:
            creds = service_account.Credentials.from_service_account_info(credentials_info, scopes=SCOPES)
            self.service_account_email = credentials_info.get("client_email", "the service account")
        self.http = AuthorizedSession(creds)
        self.base = f"{API}/calendars/{quote(calendar_id, safe='')}/events"
        self.max_attempts = max_attempts

    def _send(self, method: str, url: str, **kwargs):
        try:
            return self.http.request(method, url, timeout=30, **kwargs)
        except RefreshError as exc:
            if self.service_account_email:
                raise GoogleCalendarError(f"Google rejected the service account key: {exc}") from None
            raise GoogleCalendarError(
                "Google login expired or was revoked. Run 'python -m untis_gcal_sync.login' again and update "
                "GOOGLE_CREDENTIALS_JSON. If this happens every 7 days, set the OAuth app's publishing status to "
                f"'In production' (Google Auth Platform -> Audience). ({exc})"
            ) from None

    def _request(self, method: str, url: str, **kwargs):
        for attempt in range(1, self.max_attempts + 1):
            resp = self._send(method, url, **kwargs)
            if resp.status_code < 400:
                return resp.json() if resp.content else None
            if self._should_retry(resp) and attempt < self.max_attempts:
                delay = min(2 ** attempt, 60) + random.random()
                log.info("Google API %s, retrying in %.1fs", resp.status_code, delay)
                time.sleep(delay)
                continue
            if resp.status_code == 404 and method == "GET":
                raise GoogleCalendarError(f"Calendar not found. Check GOOGLE_CALENDAR_ID and {self._access_hint()}.", 404)
            if resp.status_code == 403 and method != "GET":
                raise GoogleCalendarError(
                    f"Not allowed to write to the calendar: {self._access_hint()}. ({resp.text[:300]})", 403
                )
            raise GoogleCalendarError(f"Google API {method} failed: {resp.status_code} {resp.text[:500]}",
                                      resp.status_code)
        raise AssertionError("unreachable")

    def _access_hint(self) -> str:
        if self.service_account_email:
            return f"that the calendar is shared with {self.service_account_email} ('Make changes to events')"
        return ("that the Google account you logged in with owns the calendar or has "
                "'Make changes to events' permission on it")

    @staticmethod
    def _should_retry(resp) -> bool:
        if resp.status_code == 429 or resp.status_code >= 500:
            return True
        if resp.status_code == 403:
            try:
                errors = resp.json()["error"].get("errors", [])
            except Exception:
                return False
            return any(e.get("reason") in RETRY_REASONS for e in errors)
        return False

    def list_synced(self, time_min: str, time_max: str) -> list[dict]:
        """All events created by this tool that overlap [time_min, time_max)."""
        events, page_token = [], None
        while True:
            params = {
                "privateExtendedProperty": f"{MARKER}=1",
                "timeMin": time_min,
                "timeMax": time_max,
                "singleEvents": "true",
                "showDeleted": "false",
                "maxResults": 2500,
            }
            if page_token:
                params["pageToken"] = page_token
            data = self._request("GET", self.base, params=params)
            events.extend(data.get("items", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                return events

    def insert(self, body: dict) -> dict:
        return self._request("POST", self.base, json=body)

    def update(self, event_id: str, body: dict) -> dict:
        return self._request("PUT", f"{self.base}/{quote(event_id, safe='')}", json=body)

    def delete(self, event_id: str) -> None:
        try:
            self._request("DELETE", f"{self.base}/{quote(event_id, safe='')}")
        except GoogleCalendarError as exc:
            if exc.status in (404, 410):  # already gone
                return
            raise
