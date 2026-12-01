"""Adapter for Alliance Française de Katmandou (AFK) events.

AFK's own website is a dead end: the WordPress side is an empty shell
(its REST API only returns the default "Hello world!" post) and the
cultural-events page just embeds their AEC extranet app, whose public
events endpoint (api/public/core/v1/events on afkatmandou.aec.app,
usable with the API key embedded in the page source) returns an empty
upcomingEvents list. Everything current lives in their weekly Brevo
newsletter.

There is no public newsletter archive: the signup form is a Brevo
sibforms page with no archive link, and the extranet's newsletter API
only handles subscribing/unsubscribing. But every Brevo email carries
a "View in browser" link to a stable, publicly fetchable HTML mirror
of the issue (an *.sendibm1.com/mk/mr/sh/... URL). So this adapter is
fed by afk_newsletter_urls.txt in the repo root: one mirror URL per
issue, newest first. When a new issue arrives, paste its view-online
link into that file and the next pipeline run picks it up.

Issue structure this relies on (prose convention, may change):
  - a "Weekday, Month D YYYY" header line for the issue itself
  - a recurring "Weekly happening" section whose blocks end with
    "Every weeks, at the ..." - skipped entirely
  - a "Coming soon" section of undated announcements - skipped
  - one-off events under "Weekday, Month D" headings (year omitted),
    with description lines, a time line (⌚/🕕 emoji or bare am/pm
    times), an optional "📍 location" line and a "🎫 entry" line.

Only cultural events open to the public are kept: blocks that
explicitly restrict access (members/students only, by invitation, ...)
are dropped; a block with no accessibility info at all is kept, since
the newsletter's cultural events are public by default.

Events repeated across issues are deduplicated by (title, start),
keeping the version from the newest issue (the file is newest-first).
"""

from __future__ import annotations

import hashlib
import html as html_module
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import requests

from .base import Event, EventSourceAdapter

URL_LIST_PATH = Path(__file__).resolve().parent.parent / "afk_newsletter_urls.txt"
REQUEST_TIMEOUT = 30
MAX_TITLE_LENGTH = 100

# How far an inferred (year-less) event date may sit from the issue's
# own header date before we pick a different year for it.
YEAR_SEARCH_WINDOW = timedelta(days=370)

# "Tuesday, December 1" or "Monday, November 30 2026"
DATE_HEADING_PATTERN = re.compile(
    r"^(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r",?\s+(january|february|march|april|may|june|july|august|september"
    r"|october|november|december)\s+(\d{1,2})(,?\s+(\d{4}))?\s*$",
    re.IGNORECASE,
)
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}

# "⌚ 5:00 PM", "🕕 4:00 PM - Workshop", "2pm - 3pm", "10:00 AM to 4:00 PM",
# "6:00 PM onwards"
TIME_PATTERN = re.compile(
    r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\.?(?=\b|$)", re.IGNORECASE
)

# Sections that are not one-off events.
RECURRING_MARKERS = ("every weeks,", "weekly happening")
# Lines that end a block: the "Coming soon" announcements and the
# "Last weeks highlights" recap + footer that follow the last event
# would otherwise be glued onto it as description.
BLOCK_STOP_MARKERS = (
    "coming soon",
    "last weeks highlights",
    "this email was sent to",
    "unsubscribe",
)

# Only cultural events open to the public are wanted: drop a block that
# explicitly restricts access. Blocks with no accessibility info at all
# are kept - the newsletter's cultural events are public by default, and
# dropping them on missing info would lose real events (an event saying
# "free and open to all" or "free upon registration" is kept: those are
# not restriction markers).
RESTRICTED_ACCESS_MARKERS = (
    "members only",
    "for members",
    "students only",
    "for students",
    "on invitation",
    "by invitation",
    "invitation only",
    "sur invitation",
    "reserved for",
    "reserved to",
    "réservé",
    "closed to the public",
    "private event",
    "staff only",
)

TIMEZONE_SUFFIX = "+05:45"  # Nepal Time
LOCATION_EMOJI = "📍"
TIME_EMOJIS = ("⌚", "🕕", "🕐", "⏰", "🕓")


def _extract_text_lines(html: str) -> list[str]:
    """Flatten the email HTML into clean text lines, like a <br>-based email."""
    text = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", "", html)
    text = re.sub(r"(?is)<br[^>]*>", "\n", text)
    text = re.sub(r"(?is)</(p|div|td|tr|h[1-6]|li)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    text = html_module.unescape(text)
    text = text.replace("\xa0", " ").replace("\u200b", "")
    lines = []
    for line in text.split("\n"):
        line = unicodedata.normalize("NFC", line).strip()
        # Brevo uses lone soft hyphens as invisible spacing paragraphs.
        if line and line.strip("­ \t"):
            lines.append(line)
    return lines


def _parse_time_token(hour: int, minute: int, meridiem: Optional[str]) -> int:
    """Return minutes since midnight, applying am/pm when given."""
    hour = hour % 24
    minute = minute % 60
    if meridiem:
        meridiem = meridiem.lower()
        if meridiem == "p" and hour < 12:
            hour += 12
        elif meridiem == "a" and hour == 12:
            hour = 0
    return hour * 60 + minute


def _times_from_line(line: str) -> tuple[Optional[int], Optional[int]]:
    """Extract (start_minutes, end_minutes) from a time line.

    Takes the first two times found; a second time without its own
    meridiem inherits the first one's ("10:00 to 4:00 PM" is not a
    real shape in these emails, but costs nothing to handle).
    """
    matches = list(TIME_PATTERN.finditer(line))
    if not matches:
        return None, None
    tokens = []
    previous_meridiem = None
    for match in matches:
        meridiem = match.group(3).lower() if match.group(3) else previous_meridiem
        minutes = _parse_time_token(int(match.group(1)), int(match.group(2) or 0), meridiem)
        tokens.append(minutes)
        if meridiem:
            previous_meridiem = meridiem
        if len(tokens) == 2:
            break
    start = tokens[0]
    end = tokens[1] if len(tokens) > 1 and tokens[1] > start else None
    return start, end


def _make_title(lines: list[str]) -> str:
    """The event's first description line, or its first sentence if that
    line is a long run-on paragraph; capped at a readable length."""
    text = " ".join(lines)
    if lines and len(lines[0]) <= MAX_TITLE_LENGTH and lines[0].strip():
        title = lines[0].strip()
    else:
        cut = len(text)
        for i, char in enumerate(text):
            if char in ".!?" and i > 0 and i + 1 < len(text) and text[i + 1] in " \n":
                cut = i
                break
        title = text[:cut].strip() or text.strip()
    if len(title) > MAX_TITLE_LENGTH:
        title = title[:MAX_TITLE_LENGTH].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return title


def _is_time_line(line: str) -> bool:
    """A line carrying the event time.

    Meridiem-less bare numbers ("2 November", phone numbers) must not
    count, so without a clock emoji the line needs an explicit am/pm.
    """
    has_emoji = any(emoji in line for emoji in TIME_EMOJIS)
    match = TIME_PATTERN.search(line)
    if not match:
        return False
    return has_emoji or match.group(3) is not None


class AllianceFrancaiseAdapter(EventSourceAdapter):
    name = "Alliance Française de Katmandou"

    def __init__(self, url_list_path: Path = URL_LIST_PATH) -> None:
        self.url_list_path = url_list_path

    def fetch_events(self) -> list[Event]:
        urls = self._load_urls()
        if not urls:
            return []
        events: list[Event] = []
        seen: set[tuple[str, str]] = set()
        for url in urls:
            try:
                response = requests.get(
                    url,
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; ktm-events-bot)"},
                )
                response.raise_for_status()
            except Exception:  # noqa: BLE001 - one bad issue must not drop the rest
                continue
            for event in self._parse_issue(response.text, url):
                key = (event.title.lower(), event.start)
                if key not in seen:
                    seen.add(key)
                    events.append(event)
        return events

    def _load_urls(self) -> list[str]:
        if not self.url_list_path.exists():
            return []
        urls = []
        for line in self.url_list_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
        return urls

    def _parse_issue(self, html: str, source_url: str) -> list[Event]:
        lines = _extract_text_lines(html)
        blocks = self._split_into_date_blocks(lines)
        if not blocks:
            return []

        # The issue's own header line ("Monday, November 30 2026") is the
        # only place a year is written; use it to infer event years.
        reference = datetime.now()
        for heading, _ in blocks:
            if heading.group(5):
                reference = datetime(
                    int(heading.group(5)),
                    MONTHS[heading.group(2).lower()],
                    int(heading.group(3)),
                )
                break

        events = []
        for heading, block_lines in blocks:
            lowered = [line.lower() for line in block_lines]
            if any(marker in " ".join(lowered) for marker in RECURRING_MARKERS):
                continue
            if not block_lines:  # heading with nothing under it
                continue
            event = self._parse_event_block(heading, block_lines, reference, source_url)
            if event is not None:
                events.append(event)
        return events

    @staticmethod
    def _split_into_date_blocks(
        lines: list[str],
    ) -> list[tuple[re.Match, list[str]]]:
        blocks: list[tuple[re.Match, list[str]]] = []
        current: Optional[list[str]] = None
        current_heading: Optional[re.Match] = None
        collecting = False
        for line in lines:
            heading = DATE_HEADING_PATTERN.match(line)
            if heading:
                if current_heading is not None:
                    blocks.append((current_heading, current or []))
                current_heading = heading
                current = []
                collecting = True
            elif current_heading is not None and collecting:
                lowered = line.lower()
                if any(marker in lowered for marker in BLOCK_STOP_MARKERS):
                    collecting = False
                else:
                    current.append(line)
        if current_heading is not None:
            blocks.append((current_heading, current or []))
        return blocks

    def _parse_event_block(
        self,
        heading: re.Match,
        lines: list[str],
        reference: datetime,
        source_url: str,
    ) -> Optional[Event]:
        month = MONTHS[heading.group(2).lower()]
        day = int(heading.group(3))
        event_date = self._infer_date(day, month, heading.group(5), reference)
        if event_date is None:
            return None

        # Public cultural events only: skip explicitly restricted ones.
        block_text = " ".join(line.lower() for line in lines)
        if any(marker in block_text for marker in RESTRICTED_ACCESS_MARKERS):
            return None

        time_line_index = None
        location = None
        for i, line in enumerate(lines):
            if time_line_index is None and _is_time_line(line):
                time_line_index = i
            if location is None and line.startswith(LOCATION_EMOJI):
                location = line.replace(LOCATION_EMOJI, "").strip() or None

        start_minutes = end_minutes = None
        if time_line_index is not None:
            start_minutes, end_minutes = _times_from_line(lines[time_line_index])

        if start_minutes is None:
            # No usable time: treat as an all-day event, same convention
            # as the Mandala adapter's bare dates.
            start = event_date.replace(hour=0, minute=0)
            end = event_date.replace(hour=23, minute=59)
        else:
            start = event_date.replace(
                hour=start_minutes // 60, minute=start_minutes % 60
            )
            if end_minutes is not None:
                end = event_date.replace(hour=end_minutes // 60, minute=end_minutes % 60)
            else:
                end = None
            if end is not None and end <= start:
                end = None

        description_lines = [
            line
            for i, line in enumerate(lines)
            if line.strip("­") and i != time_line_index and not line.startswith(LOCATION_EMOJI)
        ]
        title = _make_title(description_lines)
        if not title:
            return None
        # The description keeps the title line too - the title may be a
        # truncated version of it, so dropping it would lose text.
        description = "\n".join(description_lines).strip() or None

        # Every event from one issue shares the same mirror URL, so the
        # default id (source_name|source_url) would collapse them all in
        # the pipeline's dedupe. Hash the event's content instead - this
        # also makes the id stable when the same event is re-announced
        # in a later issue with the same title and time.
        event_id = hashlib.sha1(
            f"{self.name}|{title}|{start.isoformat()}".encode("utf-8")
        ).hexdigest()

        return Event(
            title=title,
            start=start.strftime("%Y-%m-%dT%H:%M:%S") + TIMEZONE_SUFFIX,
            end=end.strftime("%Y-%m-%dT%H:%M:%S") + TIMEZONE_SUFFIX if end else None,
            source_name=self.name,
            source_url=source_url,
            location=location,
            description=description,
            id=event_id,
        )

    @staticmethod
    def _infer_date(
        day: int, month: int, year_text: Optional[str], reference: datetime
    ) -> Optional[datetime]:
        if year_text:
            try:
                return datetime(int(year_text), month, day)
            except ValueError:
                return None
        # Year omitted: pick whichever candidate year puts the date
        # closest to the issue's own date (events are always within a
        # few weeks of the issue, so this is unambiguous except in the
        # last days of December).
        best: Optional[datetime] = None
        best_distance = None
        for year in (reference.year - 1, reference.year, reference.year + 1):
            try:
                candidate = datetime(year, month, day)
            except ValueError:
                continue
            distance = abs((candidate - reference).days)
            if distance > YEAR_SEARCH_WINDOW.days:
                continue
            if best is None or distance < best_distance:
                best, best_distance = candidate, distance
        return best
