"""Adapter for the Nepali Cinematheque Substack
(https://nepalicinematheque.substack.com).

Like Spotted by Sattya, this is a newsletter, not a per-event listing.
It publishes a monthly "Events & Screenings: <Month> <Year>" post whose
body is a list of event entries. Each entry is a top-level <li> whose
<p> children usually follow an emoji convention:

    intro line (the title, often ending in ":")
    📅 December 12th, 5:15 PM     (or a separate ⏱️ line)
    📍 Charlie's Cafe Bar Restro, Durbarmarg
    ☎️ / → ...                    (RSVP / registration notes, optional)

The December 2026 issue shows the convention is loose, so the parser is
deliberately forgiving:

- Dates appear in both orders ("December 12th", "16 December"), as
  ranges ("December 10-12", "12th and 13th December", "18- 21
  December", "December 12th & 13th"), with or without an explicit year,
  and with the occasional ordinal typo ("2th"). A year like "2026" must
  never be read as day-of-month.
- The time can ride on the 📅 line ("📅 Monday, 7th December 2026 ⏱️
  5:15 PM."), sit on its own ⏱️ line, or be absent.
- Some entries carry no 📅 line at all and put the date in prose
  ("... from December 10-12 for free.", "... on 12th and 13th
  December, 2026 ..."). For those, every non-note paragraph is scanned
  for dates: the earliest match is the start, the latest is the end, so
  multi-day runs and multi-screening entries span their full range.
  An entry whose only dates sit on a note line (☎️/→, e.g. a grant
  "application deadline") is not an event and is skipped.

Some entries nest a <ul> of individual film titles below the event -
those are programme details, not separate dated events, so they are
ignored.

We fetch Substack's JSON posts API through r.jina.ai because Substack's
CDN blanket-403s GitHub Actions runner IPs (see
spotted_by_sattya.py for the full explanation). The reader proxy wraps
the response in a short text preamble, which is stripped.

The date lines use ordinals ("1st") with the occasional typo ("2th"),
and mostly no year - the year comes from the post's publish date, which
is always inside the month the post covers.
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

# Matches a date in either word order, with an optional range and year:
#   "December 10-12", "December 12th & 13th", "December 13, Sunday",
#   "7th December 2026", "16 December", "12th and 13th December, 2026",
#   "18- 21 December"
# The (?!\d) guards keep a year ("December 2026") from being read as a
# day-of-month ("December 20").
_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_DATE_LINE_PATTERN = re.compile(
    r"(?:"
    # Month first: "December 10", optionally "-12" / "& 13th" / "- 21 December"
    rf"(?P<m1>{_MONTH})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)"
    rf"(?:\s*(?:–|—|-|and|&|to)\s*(?:(?P<m2>{_MONTH})\.?\s+)?(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?!\d))?"
    r"(?:\s*,?\s*(?P<y1>20\d{2}))?"
    r"|"
    # Day first: "7th December", optionally "- 21 December" / "and 13th December"
    rf"(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)"
    rf"(?:\s*(?:–|—|-|and|&|to)\s*(?P<d4>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)\s*,?\s*)?"
    rf"\s*,?\s*(?P<m3>{_MONTH})\.?"
    r"(?:\s*,?\s*(?P<y3>20\d{2}))?"
    r")",
    re.IGNORECASE,
)

# Matches "5:15 PM", "2pm onwards", "5:30", "11:00-1:30 pm". A bare
# number (a day-of-month, a year) is rejected in code: without a
# meridiem or minutes it is not a time. Ranges where only the end
# carries a meridiem ("11:00-1:30 pm") resolve the start from it.
TIME_PATTERN = re.compile(
    r"(?<![\d:])"
    r"(?P<h1>\d{1,2})(?::(?P<min1>\d{2}))?\s*(?P<mer1>am|pm)?"
    r"(?:\s*[–—-]\s*(?P<h2>\d{1,2})(?::(?P<min2>\d{2}))?\s*(?P<mer2>am|pm)?)?",
    re.IGNORECASE,
)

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
        paragraphs = [t for t in (p.get_text(" ", strip=True) for p in li.find_all("p")) if t]

        # A 📅 line is authoritative when present (it may carry the time
        # and even the location inline). Otherwise fall back to scanning
        # the prose, ignoring note lines (☎️/→) so that e.g. a grant
        # application deadline is not mistaken for an event date.
        date_line = next((t for t in paragraphs if DATE_LINE_EMOJI in t), None)
        if date_line is not None:
            date_texts = [date_line]
        else:
            date_texts = [t for t in paragraphs if not self._is_note_line(t)]
        if not date_texts:
            return None

        day_matches: list[tuple[datetime, Optional[datetime]]] = []
        first_date_text: Optional[str] = None
        for text in date_texts:
            matches = self._find_dates(text, reference_date)
            if matches and first_date_text is None:
                first_date_text = text
            day_matches.extend(matches)
        if not day_matches or first_date_text is None:
            return None

        start_day = day_matches[0][0]
        latest = max(m[1] or m[0] for m in day_matches)
        end_day = latest if latest > start_day else None

        title = self._extract_title(paragraphs)
        if not title:
            return None

        location_line = next(
            (t for t in paragraphs if t.startswith(LOCATION_LINE_EMOJI)), None
        )
        location = self._after_emoji(location_line)
        if not location and date_line and LOCATION_LINE_EMOJI in date_line:
            # "📅 December 12th & 13th, 2pm onwards 📍photo.circle Library, ..."
            location = self._after_emoji(date_line[date_line.index(LOCATION_LINE_EMOJI):])

        # Same post URL can recur across monthly issues for recurring venues;
        # append the entry index so ids stay distinct in the pipeline's dedupe.
        source_url = f"{post_url}#{index}"

        return Event(
            title=title,
            start=self._day_to_iso(start_day, self._first_time(first_date_text,
                                  *(t for t in paragraphs if t.startswith(TIME_LINE_EMOJI)))),
            end=f"{end_day.strftime('%Y-%m-%d')}T23:59:59{NEPAL_TZ}" if end_day else None,
            source_name=self.name,
            source_url=source_url,
            location=location,
            description=" ".join(
                t for t in paragraphs if self._is_note_line(t)
            ).strip() or None,
        )

    @staticmethod
    def _is_note_line(text: str) -> bool:
        return text.startswith(NOTE_LINE_EMOJIS)

    @staticmethod
    def _extract_title(paragraphs: list[str]) -> Optional[str]:
        """The intro line: the first paragraph that isn't a note line.

        Usually ends with a colon ("... will be screening X (2001):").
        Entries that cram everything into one paragraph ("... Gaza. 📅
        December 13, Sunday, 4:30 PM 📍Loft ...") are cut at the first
        structural emoji and lose stray 📍 marks.
        """
        for text in paragraphs:
            if not text or NepaliCinemathequeAdapter._is_note_line(text):
                continue
            return NepaliCinemathequeAdapter._clean_title(text)
        return None

    @staticmethod
    def _clean_title(text: str) -> str:
        cut = len(text)
        for emoji in (DATE_LINE_EMOJI, TIME_LINE_EMOJI) + NOTE_LINE_EMOJIS:
            emoji_index = text.find(emoji)
            if emoji_index != -1:
                cut = min(cut, emoji_index)
        text = text[:cut].replace(LOCATION_LINE_EMOJI, " ")
        text = re.sub(r"\s{2,}", " ", text).strip(" \t-,.:")
        return text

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
    def _find_dates(
        cls, text: str, reference_date: datetime
    ) -> list[tuple[datetime, Optional[datetime]]]:
        """All (start, end-or-None) days mentioned in the text, in order."""
        results: list[tuple[datetime, Optional[datetime]]] = []
        for match in _DATE_LINE_PATTERN.finditer(text):
            if match.group("m1"):
                start = cls._to_day(
                    match.group("m1"), match.group("d1"), reference_date,
                    year=match.group("y1"),
                )
                end = None
                if match.group("d2"):
                    end = cls._to_day(
                        match.group("m2") or match.group("m1"), match.group("d2"),
                        reference_date, year=match.group("y1"),
                    )
            else:
                start = cls._to_day(
                    match.group("m3"), match.group("d3"), reference_date,
                    year=match.group("y3"),
                )
                end = None
                if match.group("d4"):
                    end = cls._to_day(
                        match.group("m3"), match.group("d4"),
                        reference_date, year=match.group("y3"),
                    )
            if start is None:
                continue
            if end is not None and end < start:
                end = None
            results.append((start, end))
        return results

    @staticmethod
    def _to_day(
        month_name: str,
        day_text: str,
        reference_date: datetime,
        year: Optional[str] = None,
    ) -> Optional[datetime]:
        try:
            parsed = datetime.strptime(f"{month_name} {day_text}", "%B %d")
        except ValueError:
            return None
        if year is not None:
            return parsed.replace(year=int(year))
        year_value = reference_date.year
        # A monthly post covers the month around its publish date; a
        # "December" entry in a January post belongs to the previous year
        # (and a "January" entry in a December post to the next one).
        if abs((parsed.replace(year=year_value) - reference_date.replace(tzinfo=None)).days) > 180:
            year_value += 1 if parsed.month > reference_date.month else -1
        return parsed.replace(year=year_value)

    @classmethod
    def _first_time(cls, *texts: Optional[str]) -> Optional[tuple[int, int]]:
        for text in texts:
            if not text:
                continue
            for match in TIME_PATTERN.finditer(text):
                parsed = cls._parse_time_match(match)
                if parsed is not None:
                    return parsed
        return None

    @staticmethod
    def _parse_time_match(match: re.Match) -> Optional[tuple[int, int]]:
        hour = int(match.group("h1"))
        minute = int(match.group("min1") or 0)
        meridiem = (match.group("mer1") or "").lower() or None

        if hour > 23 or minute > 59:
            return None
        # A bare number (day-of-month, year) is not a time.
        if meridiem is None and match.group("min1") is None:
            return None
        if meridiem is not None and hour > 12:
            return None

        if meridiem is not None:
            return NepaliCinemathequeAdapter._to_24h(hour, meridiem), minute

        end_hour_text = match.group("h2")
        end_meridiem = (match.group("mer2") or "").lower() or None
        if end_meridiem is not None and hour <= 12:
            # Range with the meridiem only on the end ("11:00-1:30 pm"):
            # pick the start meridiem that lands before the end.
            end_24 = NepaliCinemathequeAdapter._to_24h(int(end_hour_text), end_meridiem)
            pm = hour + 12
            if pm <= end_24:
                return pm, minute
            if hour <= end_24:
                return hour, minute
            return hour, minute
        # No meridiem anywhere: a screening at "5:30" is in the evening.
        return (hour + 12 if hour <= 7 else hour), minute

    @staticmethod
    def _to_24h(hour: int, meridiem: str) -> int:
        if meridiem == "pm" and hour != 12:
            return hour + 12
        if meridiem == "am" and hour == 12:
            return 0
        return hour

    @staticmethod
    def _day_to_iso(day: datetime, time_of_day: Optional[tuple[int, int]]) -> str:
        hour, minute = time_of_day or (0, 0)
        return day.replace(hour=hour, minute=minute).strftime(f"%Y-%m-%dT%H:%M:%S{NEPAL_TZ}")
