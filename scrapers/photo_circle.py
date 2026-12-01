"""Adapter for photo.circle's listings:
https://photocircle.com.np/initiatives/presentations/ (talks, screenings,
panels) and https://photocircle.com.np/initiatives/learning-initiatives/
(workshops).

Both pages are paginated WordPress archives in the same simple markup,
newest first - one page each is enough, new posts land on top and the
pipeline's 30-day cutoff drops the history:

    <h3><a href="DETAIL_URL">Title</a></h3>
    <span style="font-size:13px; color:#8a8a8a; ...">25 September 2026</span>
    <div style="padding-bottom:10px;"><p>excerpt ...</p></div>

Dates have no time and come in several shapes: "25 September 2026",
"3 Feb 2024", "2-3 March 2024", "1 - 4 February 2024" and
"01 Jan 2019 - 31 Dec 2019". Events are stored all-day (00:00 to
23:59 on the last day, Nepal time), same convention as the Mandala
adapter's bare dates; venues are only ever mentioned in prose in the
excerpt, so no location is extracted.

"Call for Applications" posts are skipped: their date is the posting
date, not an event date, so they would pollute the feed.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

import requests
from bs4 import BeautifulSoup

from .base import Event, EventSourceAdapter

LISTING_URLS = (
    ("https://photocircle.com.np/initiatives/presentations/", "presentation"),
    ("https://photocircle.com.np/initiatives/learning-initiatives/", "workshop"),
)
REQUEST_TIMEOUT = 30
TIMEZONE_SUFFIX = "+05:45"  # Nepal Time

# "Call for applications ..." posts are announcements, not events.
CALL_FOR_APPLICATIONS_PATTERN = re.compile(r"^call\s+for\s+application", re.IGNORECASE)

MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# "01 Jan 2019 - 31 Dec 2019" (days in different months/years)
CROSS_MONTH_RANGE_PATTERN = re.compile(
    r"^(\d{1,2})\s+([a-z.]+)\s+(\d{4})\s*-\s*(\d{1,2})\s+([a-z.]+)\s+(\d{4})$",
    re.IGNORECASE,
)
# "2-3 March 2024" / "1 - 4 February 2024"
DAY_RANGE_PATTERN = re.compile(
    r"^(\d{1,2})\s*-\s*(\d{1,2})\s+([a-z.]+)\s+(\d{4})$", re.IGNORECASE
)
# "25 September 2026" / "3 Feb 2024"
SINGLE_DATE_PATTERN = re.compile(
    r"^(\d{1,2})\s+([a-z.]+)\s+(\d{4})$", re.IGNORECASE
)


def _month(text: str) -> Optional[int]:
    return MONTHS.get(text.strip().rstrip(".").lower())


def _safe_date(year: int, month: int, day: int) -> Optional[datetime]:
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def _parse_date_line(text: str) -> tuple[Optional[datetime], Optional[datetime]]:
    """Return (start_day, end_day) as midnights; end is the last day."""
    text = text.strip()
    match = CROSS_MONTH_RANGE_PATTERN.match(text)
    if match:
        start = _safe_date(int(match.group(3)), _month(match.group(2)) or 0, int(match.group(1)))
        end = _safe_date(int(match.group(6)), _month(match.group(5)) or 0, int(match.group(4)))
        if start and end:
            return start, end
        return None, None
    match = DAY_RANGE_PATTERN.match(text)
    if match:
        month = _month(match.group(3))
        start = _safe_date(int(match.group(4)), month or 0, int(match.group(1)))
        end = _safe_date(int(match.group(4)), month or 0, int(match.group(2)))
        if start and end:
            return start, end
        return None, None
    match = SINGLE_DATE_PATTERN.match(text)
    if match:
        start = _safe_date(int(match.group(3)), _month(match.group(2)) or 0, int(match.group(1)))
        return start, start
    return None, None


class PhotoCircleAdapter(EventSourceAdapter):
    name = "photo.circle"

    def fetch_events(self) -> list[Event]:
        events: list[Event] = []
        for url, category in LISTING_URLS:
            try:
                response = requests.get(
                    url,
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; ktm-events-bot)"},
                )
                response.raise_for_status()
            except Exception:  # noqa: BLE001 - one bad page must not drop the other
                continue
            events.extend(self._parse_listing(response.text, url, category))
        return events

    def _parse_listing(self, html: str, listing_url: str, category: str) -> list[Event]:
        soup = BeautifulSoup(html, "html.parser")
        events = []
        for heading in soup.find_all("h3"):
            link = heading.find("a", href=True)
            if link is None:
                continue
            title = link.get_text(" ", strip=True)
            if not title or CALL_FOR_APPLICATIONS_PATTERN.match(title):
                continue

            date_span = heading.find_next("span")
            start = end = None
            if date_span is not None:
                start, end = _parse_date_line(date_span.get_text(strip=True))
            if start is None:
                continue  # no usable date -> not an event we can place

            excerpt_div = heading.find_next("div")
            excerpt = ""
            if excerpt_div is not None:
                excerpt = excerpt_div.get_text(" ", strip=True)
            excerpt = re.sub(r"\s*\[\u2026\]\s*$", "", excerpt).strip() or None

            end = end or start
            events.append(
                Event(
                    title=title,
                    start=start.strftime("%Y-%m-%dT%H:%M:%S") + TIMEZONE_SUFFIX,
                    end=end.strftime("%Y-%m-%dT23:59:59") + TIMEZONE_SUFFIX,
                    source_name=self.name,
                    source_url=link["href"] or listing_url,
                    description=excerpt,
                    categories=[category],
                )
            )
        return events
