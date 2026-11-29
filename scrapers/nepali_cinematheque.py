"""Adapter for the Nepali Cinematheque Substack
(https://nepalicinematheque.substack.com).

Like Spotted by Sattya, this is a newsletter, not a per-event listing.
It publishes a monthly "Events & Screenings: <Month> <Year>" post whose
body is a list of event entries. Each entry is a top-level <li> whose
<p> children follow an emoji convention:

    intro line (the title, often ending in ":")
    📅 November 1st          (or "November 1st - 3rd" for a run)
    ⏱️ From 3:00 PM          (optional)
    📍 Thapathali            (optional)
    ☎️ / → ...               (RSVP / registration notes, optional)

Some entries nest a <ul> of individual film titles below the event -
those are programme details, not separate dated events, so they are
ignored. Entries without a 📅 line are skipped.

We fetch Substack's JSON posts API through r.jina.ai because Substack's
CDN blanket-403s GitHub Actions runner IPs (see
spotted_by_sattya.py for the full explanation). The reader proxy wraps
the response in a short text preamble, which is stripped.

The date lines use ordinals ("1st") with the occasional typo ("2th"),
and no year - the year comes from the post's publish date, which is
always inside the month the post covers.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Optional

import requests
from bs4 import BeautifulSoup

from .base import Event, EventSourceAdapter

POSTS_API_URL = "https://nepalicinematheque.substack.com/api/v1/posts"
READER_PROXY_PREFIX = "https://r.jina.ai/"
READER_CONTENT_MARKER = "Markdown Content:\n"
REQUEST_TIMEOUT = 20  # the reader proxy hop adds latency over a direct fetch
MAX_POSTS = 6
NEPAL_TZ = "+05:45"

POST_TITLE_PATTERN = re.compile(r"event|screening", re.IGNORECASE)

# "November 1st", "November 2th", "November 1st - 3rd", "November 21st - 22nd",
# "November 30th - December 2nd"
DATE_LINE_PATTERN = re.compile(
    r"([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?"  # start: month + day
    r"(?:\s*[–—-]\s*(?:(?:([A-Za-z]+)\s+)?(\d{1,2})(?:st|nd|rd|th)?))?",  # optional end
)
TIME_PATTERN = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", re.IGNORECASE)

DATE_LINE_EMOJI = "📅"
TIME_LINE_EMOJI = "⏱"
LOCATION_LINE_EMOJI = "📍"
NOTE_LINE_EMOJIS = ("☎", "→")


class NepaliCinemathequeAdapter(EventSourceAdapter):
    name = "Nepali Cinematheque"

    def fetch_events(self) -> list[Event]:
        target_url = f"{POSTS_API_URL}?limit={MAX_POSTS}"
        response = requests.get(
            READER_PROXY_PREFIX + target_url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        return self._parse_feed(self._strip_reader_preamble(response.text).encode("utf-8"))

    @staticmethod
    def _strip_reader_preamble(text: str) -> str:
        marker_index = text.find(READER_CONTENT_MARKER)
        if marker_index == -1:
            return text
        return text[marker_index + len(READER_CONTENT_MARKER):]

    def _parse_feed(self, json_bytes: bytes) -> list[Event]:
        parsed = json.loads(json_bytes)
        # Accept both the bare-array and the {"posts": [...]} API shapes.
        posts = parsed["posts"] if isinstance(parsed, dict) else parsed
        events: list[Event] = []
        for post in posts[:MAX_POSTS]:
            title = post.get("title") or ""
            if not POST_TITLE_PATTERN.search(title):
                continue
            events.extend(self._parse_post(post))
        # The newsletter sometimes repeats the same screening within (or
        # across) issues. Same title and start = same occurrence.
        seen: set[tuple[str, str]] = set()
        unique: list[Event] = []
        for event in events:
            key = (event.title, event.start)
            if key in seen:
                continue
            seen.add(key)
            unique.append(event)
        return unique

    def _parse_post(self, post: dict) -> list[Event]:
        body_html = post.get("body_html")
        post_url = post.get("canonical_url")
        if not body_html or not post_url:
            return []

        reference_date = datetime.now(timezone.utc)
        post_date = post.get("post_date")
        if post_date:
            try:
                reference_date = datetime.fromisoformat(post_date.replace("Z", "+00:00"))
            except ValueError:
                pass

        return self._parse_content(body_html, post_url, reference_date)

    def _parse_content(
        self, html: str, post_url: str, reference_date: datetime
    ) -> list[Event]:
        soup = BeautifulSoup(html, "html.parser")
        events: list[Event] = []
        top_level_lis = [li for li in soup.find_all("li") if li.find_parent("li") is None]
        for index, li in enumerate(top_level_lis):
            event = self._parse_entry(li, post_url, index, reference_date)
            if event is not None:
                events.append(event)
        return events

    def _parse_entry(
        self, li, post_url: str, index: int, reference_date: datetime
    ) -> Optional[Event]:
        paragraphs = [p.get_text(" ", strip=True) for p in li.find_all("p")]
        date_line = next((t for t in paragraphs if t.startswith(DATE_LINE_EMOJI)), None)
        if date_line is None:
            return None

        title = self._extract_title(paragraphs)
        if not title:
            return None

        dates = self._parse_date_line(date_line, reference_date)
        if dates is None:
            return None
        start_day, end_day = dates

        time_line = next((t for t in paragraphs if t.startswith(TIME_LINE_EMOJI)), None)
        location_line = next(
            (t for t in paragraphs if t.startswith(LOCATION_LINE_EMOJI)), None
        )
        notes = [
            t
            for t in paragraphs
            if any(t.startswith(e) for e in NOTE_LINE_EMOJIS)
        ]

        # Same post URL can recur across monthly issues for recurring venues;
        # append the entry index so ids stay distinct in the pipeline's dedupe.
        source_url = f"{post_url}#{index}"

        return Event(
            title=title,
            start=self._day_to_iso(start_day, self._first_time(time_line)),
            end=f"{end_day.strftime('%Y-%m-%d')}T23:59:59{NEPAL_TZ}" if end_day else None,
            source_name=self.name,
            source_url=source_url,
            location=self._after_emoji(location_line),
            description=" ".join(notes).strip() or None,
        )

    @staticmethod
    def _extract_title(paragraphs: list[str]) -> Optional[str]:
        """The intro line: the first paragraph that isn't an emoji line.

        Usually ends with a colon ("... will be screening X (2001):").
        """
        for text in paragraphs:
            if not text or any(
                text.startswith(e)
                for e in (DATE_LINE_EMOJI, TIME_LINE_EMOJI, LOCATION_LINE_EMOJI)
                + NOTE_LINE_EMOJIS
            ):
                continue
            return text.rstrip(":").strip()
        return None

    @staticmethod
    def _after_emoji(line: Optional[str]) -> Optional[str]:
        if not line:
            return None
        text = line.lstrip(
            DATE_LINE_EMOJI + TIME_LINE_EMOJI + LOCATION_LINE_EMOJI
        ).strip()
        # Venue lines sometimes end in a stray " ." before the newline.
        text = re.sub(r"\s*\.+$", "", text).strip()
        return text or None

    @classmethod
    def _parse_date_line(
        cls, line: str, reference_date: datetime
    ) -> Optional[tuple[datetime, Optional[datetime]]]:
        match = DATE_LINE_PATTERN.search(line)
        if not match:
            return None
        start = cls._to_day(match.group(1), match.group(2), reference_date)
        if start is None:
            return None
        end = None
        if match.group(4):
            end = cls._to_day(match.group(3) or match.group(1), match.group(4), reference_date)
        return start, end

    @staticmethod
    def _to_day(
        month_name: str, day_text: str, reference_date: datetime
    ) -> Optional[datetime]:
        try:
            parsed = datetime.strptime(f"{month_name} {day_text}", "%B %d")
        except ValueError:
            return None
        year = reference_date.year
        # A monthly post covers the month around its publish date; a
        # "December" entry in a January post belongs to the previous year
        # (and a "January" entry in a December post to the next one).
        if abs((parsed.replace(year=year) - reference_date.replace(tzinfo=None)).days) > 180:
            year += 1 if parsed.month > reference_date.month else -1
        return parsed.replace(year=year)

    @staticmethod
    def _first_time(time_line: Optional[str]) -> Optional[tuple[int, int]]:
        if not time_line:
            return None
        match = TIME_PATTERN.search(time_line)
        if not match:
            return None
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        meridiem = match.group(3).lower()
        if meridiem == "pm" and hour != 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        return hour, minute

    @staticmethod
    def _day_to_iso(day: datetime, time_of_day: Optional[tuple[int, int]]) -> str:
        hour, minute = time_of_day or (0, 0)
        return day.replace(hour=hour, minute=minute).strftime(f"%Y-%m-%dT%H:%M:%S{NEPAL_TZ}")
