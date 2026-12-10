# WebUntis → Google Calendar sync

Copies your WebUntis timetable into a Google Calendar and keeps it up to date.
It runs in a small Docker container on your own machine or server and syncs every 30 minutes.

- **Lessons** appear as events: the subject is the title, the room is the location, and teacher, class and notes go in the description.
- **Double periods** are joined into one event.
- **Parallel lessons** with the same subject at the same time (e.g. a course split across teachers or rooms) become one event that lists all teachers and rooms.
- **Cancelled lessons** turn red with a ❌ prefix and show as "free" (or set them to be removed instead).
- **Substitutions and room changes** turn yellow with a 🔄 prefix, and the description says what changed (`Room: R202 → R101`).
- **Changes in WebUntis** update or delete the matching events, and unchanged events are left alone.
- **Your own events are never touched.** The tool only edits events it created, which it tags with a hidden private property.

## How it works

```
WebUntis JSON-RPC API ──► lessons ──► combine parallel lessons ──► merge double periods ──► desired events
                                                                                            │ diff by lesson id + content hash
Google Calendar (events tagged untisSync=1) ◄── create / update / delete
```

Each run looks at the window from `DAYS_PAST` days ago to `DAYS_AHEAD` days ahead (7 and 28 by default). Older events stay in the calendar as history.

## Setup (about 15 minutes)

### 1. Find your WebUntis server and school

Log in to WebUntis in a browser and look at the URL, for example
`https://nessa.webuntis.com/WebUntis/?school=gym-musterstadt#/basic/login`:

- `UNTIS_SERVER` is the host, here `nessa.webuntis.com`. You can also paste the whole URL.
- `UNTIS_SCHOOL` is the value after `school=`, here `gym-musterstadt`.

With the new WebUntis interface the URL looks like `https://myschool.webuntis.com/timetable/my-student` and has no `school=`. Set `UNTIS_SERVER` to the host (`myschool.webuntis.com`). If `UNTIS_SCHOOL` is empty, the subdomain (`myschool`) is used as the school name, which is right for most schools with their own subdomain. If login then fails with "school not found", search for your school at <https://webuntis.com> and use the `school=` value from the login page it opens.

Use your normal WebUntis username and password. If your school only offers "Login with Microsoft/Office 365", set a WebUntis password under *Profile* if your school allows it. Accounts that require two-factor authentication are not supported.

### 2. Create a Google OAuth client

The tool signs in to Google Calendar as you, using a one-time login. You don't need a service account key.

1. Go to <https://console.cloud.google.com/> with your personal Google account. Create a project (any name) and select it.
2. Under **APIs & Services → Library**, search for **Google Calendar API** and click **Enable**.
3. Open **Google Auth Platform** (APIs & Services → OAuth consent screen) and click **Get started**:
   - App name: anything, e.g. "Untis Sync". Support and contact email: your address.
   - Audience: **External**.
4. Under **Audience**, click **Publish app** so the publishing status is **In production**.
   **Don't skip this.** In "Testing" mode, Google expires the login after 7 days and the sync stops.
   Google's app review is not needed for personal use. You will see an "unverified app" warning once during login.
5. Under **Clients**, click **Create client**, choose **Desktop app**, and **download the JSON**
   (`client_secret_….json`). Put it in this folder; `*.json` files are git-ignored.

### 3. Create the calendar and log in

1. In Google Calendar, go to **Other calendars → + → Create new calendar** (for example "Timetable").
   A dedicated calendar is recommended, so you can hide or recolour it with one click.
   Under its **Settings → Integrate calendar**, copy the **Calendar ID**. That is `GOOGLE_CALENDAR_ID`.
   (`primary`, your main calendar, works too. The tool only touches events it created.)
2. Fill in the settings and log in once. Do this on a computer with a browser; you can copy `.env` to your server afterwards.

   ```bash
   cp .env.example .env              # fill in the WebUntis values and GOOGLE_CALENDAR_ID
   python3 -m venv .venv && . .venv/bin/activate
   pip install -r requirements.txt
   python -m untis_gcal_sync.login client_secret_XXXX.json
   ```

   Your browser opens. Choose your account, click **Advanced → Go to … (unsafe)** on the "unverified app" page (it's your own app), and allow calendar access.
   The login is saved as `GOOGLE_CREDENTIALS_JSON` in `.env`. Keep `.env` private: it holds your WebUntis password and access to your calendar events.

### 4. Try it once (optional, recommended)

```bash
python -m untis_gcal_sync --dry-run   # shows what would be created, writes nothing
python -m untis_gcal_sync             # real sync
```

### 5. Run it with Docker

On the machine that should run the sync, put this folder together with your `.env` and start the container:

```bash
docker compose up -d --build
docker compose logs -f                # watch the first sync
```

The container syncs right away, then every 30 minutes (`SYNC_INTERVAL_MINUTES`). It restarts by itself after a reboot or crash.

- **After changing `.env`**, run `docker compose up -d` again. `docker compose restart` does not reload `.env`.
- **To update** after pulling new code, run `docker compose up -d --build`.
- **To stop**, run `docker compose down`.
- `docker-compose.yml` lists every setting on its own under `environment:` and fills it from `.env` (or from the shell / your Docker UI). Settings you leave out use their defaults; a missing required one stops `docker compose` with a message. A new setting has to be added there as well, not only in `.env`.
- If a value contains `$` (e.g. your password), put it in single quotes in `.env`: `UNTIS_PASSWORD='pa$$word'`.
- The values are only passed to the container at runtime. `.dockerignore` keeps `.env` and other secrets out of the image.

### Alternative: cron without Docker

Add a cron entry (`crontab -e`):

```
*/30 6-22 * * * cd /path/to/untis-gcal-sync && .venv/bin/python -m untis_gcal_sync >> sync.log 2>&1
```

## Options

| Variable | Default | Meaning |
|---|---|---|
| `TIMEZONE` | `Europe/Berlin` | Your school's time zone |
| `DAYS_PAST` | `7` | Days back to keep in sync |
| `DAYS_AHEAD` | `28` | Days ahead to sync |
| `MERGE_LESSONS` | `true` | Join double periods into one event |
| `MERGE_MAX_GAP_MINUTES` | `10` | Longest break that still counts as one double period |
| `COMBINE_PARALLEL_LESSONS` | `true` | Show same-subject lessons at the same time (different teacher or room) as one event |
| `ONE_EVENT_PER_DAY` | `false` | One event per school day, from the first to the last lesson that takes place; the lessons are listed in its description |
| `DAY_EVENT_TITLE` | `School` | Title of that daily event |
| `CANCELLED_LESSONS` | `mark` | `mark` keeps them (red, ❌, shown as free). `delete` removes them |
| `SUBJECT_STYLE` | `long` | `long` gives "Mathematik", `short` gives "M" |
| `REMINDER_MINUTES` | none | Popup reminder before every lesson |
| `UNTIS_ELEMENT_TYPE` / `UNTIS_ELEMENT_ID` | auto | Sync a different timetable: `1` class, `2` teacher, `4` room, `5` student. Useful for parent accounts |
| `SYNC_INTERVAL_MINUTES` | `30` | How often the Docker container (or `--loop`) syncs |

## Troubleshooting

- **`bad username or password`**: check the credentials and school name. Try logging in on the website.
- **`Calendar not found` / `Not allowed to write`**: check `GOOGLE_CALENDAR_ID`, and that the account you logged in with owns the calendar or has "Make changes to events" on it.
- **`Google login expired or was revoked`**: run `python -m untis_gcal_sync.login client_secret_XXXX.json` again, then `docker compose up -d`. If it happens every 7 days, the OAuth app is still in "Testing": publish it (step 2.4).
- **`Access blocked: … has not completed the Google verification process`** during login: the app is in "Testing" and your account isn't a test user. Publish the app (step 2.4).
- **`could not determine whose timetable`**: you are probably using a parent account. Set `UNTIS_ELEMENT_TYPE=1` and `UNTIS_ELEMENT_ID` to the class id. You can see the id in the browser's network tab when you open the class timetable.
- **Start over**: delete the calendar, create a new one, share it, and update `GOOGLE_CALENDAR_ID`.
- **Using a service account instead**: if your organization allows service account keys, you can set `GOOGLE_SERVICE_ACCOUNT_JSON` to the key (base64-encoded for Docker) and share the calendar with the service account email ("Make changes to events").
- Add `-v` for debug output: `python -m untis_gcal_sync --dry-run -v`, or in Docker: `docker compose run --rm untis-gcal-sync python -m untis_gcal_sync --dry-run -v`

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
