"""One-time Google login with your own account.

    python -m untis_gcal_sync.login client_secret_XXXX.json

Opens the Google sign-in page in your browser and saves a refresh token as
GOOGLE_CREDENTIALS_JSON (base64-encoded) in .env, which both local runs and Docker read.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path

from .gcal import SCOPES


def token_info(creds) -> dict:
    """Only what is needed to get new access tokens later."""
    return {
        "type": "authorized_user",
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "refresh_token": creds.refresh_token,
    }


def set_env_value(path: str | os.PathLike, key: str, value: str) -> None:
    """Set KEY=value in a .env file, replacing an existing line. A new file is readable only by you."""
    p = Path(path)
    lines = p.read_text().splitlines() if p.exists() else []
    line = f"{key}={value}"
    for i, old in enumerate(lines):
        if old.strip().removeprefix("export ").split("=", 1)[0].strip() == key:
            lines[i] = line
            break
    else:
        lines.append(line)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)  # it holds passwords and tokens; tighten an existing file before writing
    with os.fdopen(fd, "w") as fh:
        fh.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m untis_gcal_sync.login",
                                     description="Log in with your Google account and save a refresh token.")
    parser.add_argument("client_secrets", help="OAuth client JSON downloaded from Google Cloud (type: Desktop app)")
    parser.add_argument("--env-file", default=".env", help="where to save the login (default: %(default)s)")
    args = parser.parse_args(argv)

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("Missing package: pip install -r requirements.txt", file=sys.stderr)
        return 2

    try:
        flow = InstalledAppFlow.from_client_secrets_file(args.client_secrets, scopes=SCOPES)
    except (OSError, ValueError) as exc:
        print(f"Cannot use {args.client_secrets}: {exc}\n"
              "Download it under Google Auth Platform -> Clients -> your Desktop app client -> Download JSON.",
              file=sys.stderr)
        return 2

    # prompt=consent makes Google return a refresh token even if you logged in before.
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline",
                                  success_message="Login complete. You can close this tab.")
    if not creds.refresh_token:
        print("Google did not return a refresh token. Run the command again.", file=sys.stderr)
        return 1

    encoded = base64.b64encode(json.dumps(token_info(creds)).encode()).decode()
    set_env_value(args.env_file, "GOOGLE_CREDENTIALS_JSON", encoded)
    print(f"""
Saved your Google login as GOOGLE_CREDENTIALS_JSON in {args.env_file}. Keep that file private:
it gives access to your calendar events.

Make sure the OAuth app's publishing status is "In production" (Google Auth Platform -> Audience).
In "Testing" the login expires after 7 days.""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
