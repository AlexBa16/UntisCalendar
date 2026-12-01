# Privacy Policy

*Last updated: 1 December 2026*

WebUntis → Google Calendar sync ("the tool") is a small open-source script that copies your own WebUntis timetable into your own Google Calendar. This policy explains what data it handles.

## Who runs the tool

You run the tool yourself, on your own computer or server (for example in Docker). The author doesn't run a server for it. The author never receives your data, credentials or calendar contents. The tool has no analytics, tracking or advertising.

## Data the tool reads

**From WebUntis**, using the username and password you configure:
- your timetable for the configured period (by default 7 days back to 28 days ahead): dates, times, subjects, teachers, rooms, classes, cancellations, substitutions and lesson notes
- the school years, to keep requests within the current school year

**From Google Calendar**, with the permission `https://www.googleapis.com/auth/calendar.events`:
- only the events the tool created itself, which it finds by a hidden private tag (`untisSync=1`). It doesn't request or read your other events.

## Data the tool writes

The tool creates, updates and deletes events **only in the calendar you configure**, and only events it created. Each event holds the subject, time, room, teachers, class, status and lesson notes from WebUntis.

## Where data is stored

- **Credentials** (your WebUntis password and Google login token) are stored only where you put them: in the `.env` file on your own computer or server. They are never part of the source code or the Docker image.
- **Timetable data** is held in memory while the tool runs and is then discarded. The only permanent copy is the calendar events in your Google account.
- **Logs**: each run prints a summary with event times and titles. The title is usually the subject; for entries without a subject (events, exams etc.) it is the WebUntis note text. Logs stay on your machine (for Docker: the container logs, limited to 3 MB). Teacher names, rooms and passwords are not logged.

## Third parties

When it runs, the tool talks only to:
- your school's WebUntis server (operated by Untis GmbH or your school)
- Google (Google Calendar API and Google sign-in)

Each of these handles data under its own privacy policy. The tool doesn't send your data anywhere else. The source code is hosted on GitHub, but no personal data goes there.

## Google API data

The tool's use of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements. Google user data is used only to keep your timetable events in your calendar up to date. It is not transferred to anyone, used for advertising or used to train AI models.

## Removing access and data

- Revoke the tool's Google access at <https://myaccount.google.com/permissions>, and delete `GOOGLE_CREDENTIALS_JSON` from `.env`.
- Delete the WebUntis password from `.env`.
- Delete the synced events by deleting the calendar, or by deleting the events marked "Synced automatically from WebUntis".

## Contact

Questions about this policy: open an issue in this project's repository.
