"""Command line entry point: python -m untis_gcal_sync [--dry-run] [--loop]"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading

from .config import Config, ConfigError, load_env_file
from .sync import run

log = logging.getLogger("untis_gcal_sync")


def sync_once(cfg: Config, dry_run: bool, verbose: bool, run_sync=run) -> bool:
    try:
        run_sync(cfg, dry_run=dry_run)
        return True
    except Exception as exc:
        if verbose:
            log.exception("Sync failed")
        else:
            log.error("Sync failed: %s", exc)
        return False


def sync_forever(cfg: Config, interval_minutes: int, stop: threading.Event, *, dry_run=False, verbose=False,
                 run_sync=run) -> None:
    """Sync every interval_minutes until stop is set. A failed run is logged and retried next time."""
    while not stop.is_set():
        sync_once(cfg, dry_run, verbose, run_sync)
        if stop.wait(interval_minutes * 60):
            break
        log.debug("Next sync")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="untis_gcal_sync",
                                     description="Sync a WebUntis timetable into a Google Calendar.")
    parser.add_argument("--dry-run", action="store_true", help="show what would change without writing")
    parser.add_argument("--loop", action="store_true",
                        help="keep running and sync every SYNC_INTERVAL_MINUTES (default 30), e.g. in Docker")
    parser.add_argument("--env-file", default=".env", help="optional KEY=value file (default: .env)")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    if not args.verbose:
        for noisy in ("urllib3", "google"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

    load_env_file(args.env_file)
    try:
        cfg = Config.from_env()
        interval = int(os.environ.get("SYNC_INTERVAL_MINUTES", "").strip() or 30)
        if interval < 1:
            raise ConfigError("SYNC_INTERVAL_MINUTES must be at least 1")
    except ValueError as exc:  # ConfigError is a ValueError
        logging.error("Configuration error: %s", exc)
        return 2

    if not args.loop:
        return 0 if sync_once(cfg, args.dry_run, args.verbose) else 1

    stop = threading.Event()
    # Docker stops containers with SIGTERM; finish the current run, then exit.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    log.info("Syncing every %d minutes. Stop with Ctrl+C or 'docker compose down'.", interval)
    sync_forever(cfg, interval, stop, dry_run=args.dry_run, verbose=args.verbose)
    log.info("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
