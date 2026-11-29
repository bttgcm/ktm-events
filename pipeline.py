"""Orchestrator: run every enabled source adapter, merge, dedupe, sort,
and write the combined result to docs/events.json for the static site.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from ics import build_calendar
from scrapers.base import Event
from scrapers.registry import ADAPTERS
from weather import fetch_weather

ROOT = Path(__file__).parent
SOURCES_CONFIG = ROOT / "sources.yaml"
OUTPUT_PATH = ROOT / "docs" / "events.json"
ICS_OUTPUT_PATH = ROOT / "docs" / "events.ics"
WEATHER_OUTPUT_PATH = ROOT / "docs" / "weather.json"

# Some sources (e.g. Taragaon Next's "what's on" page) dump their entire
# multi-year history in the same markup as current events. Without a
# cutoff, that history would pile up in the feed and the calendar
# subscription forever - drop anything that ended more than this long ago.
MAX_PAST_AGE = timedelta(days=30)

# A transient network hiccup (timeout, 5xx) on a source's listing page
# used to silently empty that source for the whole day, so each adapter
# fetch is retried with a growing delay before giving up on the source.
MAX_FETCH_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 10

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def load_enabled_sources() -> list[str]:
    config = yaml.safe_load(SOURCES_CONFIG.read_text(encoding="utf-8"))
    return [s["name"] for s in config.get("sources", []) if s.get("enabled", False)]


def fetch_with_retries(adapter) -> list[Event]:
    """Call adapter.fetch_events(), retrying on failure.

    Only the final failure propagates to the caller (which then skips
    the whole source for this run) - earlier attempts are logged.
    """
    for attempt in range(1, MAX_FETCH_ATTEMPTS + 1):
        try:
            return adapter.fetch_events()
        except Exception as exc:  # noqa: BLE001 - same rationale as collect_events
            if attempt == MAX_FETCH_ATTEMPTS:
                raise
            delay = RETRY_DELAY_SECONDS * attempt
            logger.warning(
                "Source %r failed (attempt %d/%d): %s - retrying in %ds",
                adapter.name,
                attempt,
                MAX_FETCH_ATTEMPTS,
                exc,
                delay,
            )
            time.sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


def collect_events(source_names: list[str]) -> list[Event]:
    events: list[Event] = []
    for name in source_names:
        adapter_cls = ADAPTERS.get(name)
        if adapter_cls is None:
            logger.warning("No adapter registered for source %r, skipping", name)
            continue
        adapter = adapter_cls()
        try:
            fetched = fetch_with_retries(adapter)
        except Exception as exc:  # noqa: BLE001 - one bad source must not stop the run
            logger.warning("Source %r failed: %s", name, exc)
            continue
        logger.info("Source %r returned %d event(s)", name, len(fetched))
        events.extend(fetched)
    return events


def dedupe(events: list[Event]) -> list[Event]:
    by_id: dict[str, Event] = {}
    for event in events:
        by_id[event.id] = event
    return list(by_id.values())


def sort_by_start(events: list[Event]) -> list[Event]:
    return sorted(events, key=lambda e: e.start)


def drop_stale_events(events: list[Event]) -> list[Event]:
    # Compare as real datetimes (not ISO strings) so events using a
    # different UTC offset than the cutoff still compare correctly.
    cutoff = datetime.now(timezone.utc) - MAX_PAST_AGE
    return [e for e in events if datetime.fromisoformat(e.end or e.start) >= cutoff]


def write_output(events: list[Event]) -> None:
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "events": [e.to_dict() for e in events],
    }
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("Wrote %d event(s) to %s", len(events), OUTPUT_PATH)

    ICS_OUTPUT_PATH.write_bytes(build_calendar(events).encode("utf-8"))
    logger.info("Wrote calendar feed to %s", ICS_OUTPUT_PATH)


def write_weather() -> None:
    weather = fetch_weather()
    if weather is None:
        logger.warning("Weather fetch failed, leaving existing weather.json in place")
        return
    WEATHER_OUTPUT_PATH.write_text(
        json.dumps(weather, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("Wrote weather.json: %s", weather)


def main() -> None:
    source_names = load_enabled_sources()
    events = collect_events(source_names)
    events = dedupe(events)
    events = drop_stale_events(events)
    events = sort_by_start(events)
    write_output(events)
    write_weather()


if __name__ == "__main__":
    main()
