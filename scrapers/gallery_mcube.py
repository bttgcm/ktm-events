"""Adapter for Gallery Mcube exhibitions: https://gallerymcube.com

The /exhibition/ page itself is generic SEO prose with no dates. The
real listings are the exhibition detail pages linked from its header
"Exhibitions" submenu (an Astra-theme dropdown: a plain <ul> of page
links inside the parent <li>). Each detail page states its run dates
in prose near the top: "4 - 21 September 2026", "19-26 May 2026",
sometimes a single "3 Feb 2024"-style date. No times are published,
so exhibitions are stored all-day (00:00 to 23:59 on the last day,
Nepal time) - the same convention as the photo.circle adapter. The
venue is fixed, so it is set explicitly.

Pages without a usable date (e.g. the Young Artists Show 2026 group
page) are skipped, as are "Open Call" announcements - their date is a
posting date, not an event date.

The submenu only ever lists current/recent shows, but the newest
entries can still be over 30 days old; the pipeline's staleness
cutoff drops those, so this source contributes nothing until the
gallery announces a new exhibition.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

import requests
from bs4 import BeautifulSoup

from .base import Event, EventSourceAdapter

LISTING_URL = "https://gallerymcube.com/exhibition/"
REQUEST_TIMEOUT = 30
TIMEZONE_SUFFIX = "+05:45"  # Nepal Time
LOCATION = "Gallery Mcube, Mitra Road, Chakupat, Lalitpur"

# "Open Call ..." / "Call for ..." pages are announcements, not events.
CALL_PATTERN = re.compile(r"\bopen call\b|\bcall for\b", re.IGNORECASE)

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

MONTH_GROUP = r"(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)"
# "4 – 21 September 2026" / "19-26 May 2026" (en dash, hyphen, spaced or not)
DAY_RANGE_PATTERN = re.compile(
    rf"\b(\d{{1,2}})\s*[–—-]\s*(\d{{1,2}})\s+{MONTH_GROUP}\s*,?\s*(\d{{4}})\b",
    re.IGNORECASE,
)
# "1 May – 17 June 2026" (months on both sides; the year may sit only at the end)
CROSS_MONTH_RANGE_PATTERN = re.compile(
    rf"\b(\d{{1,2}})\s+{MONTH_GROUP}\s*[–—-]\s*(\d{{1,2}})\s+{MONTH_GROUP}\s*,?\s*(\d{{4}})\b",
    re.IGNORECASE,
)
# "3 Feb 2024" / "25 September 2026"
SINGLE_DATE_PATTERN = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{MONTH_GROUP}\s*,?\s*(\d{{4}})\b",
    re.IGNORECASE,
)


def _month(text: str) -> Optional[int]:
    return MONTHS.get(text.strip().rstrip(".").lower())


def _safe_date(year: int, month: int, day: int) -> Optional[datetime]:
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def _parse_dates(text: str) -> tuple[Optional[datetime], Optional[datetime]]:
    """Find the first date statement in the page text: (start, end)."""
    match = CROSS_MONTH_RANGE_PATTERN.search(text)
    if match:
        year = int(match.group(5))
        start = _safe_date(year, _month(match.group(2)) or 0, int(match.group(1)))
        end = _safe_date(year, _month(match.group(4)) or 0, int(match.group(3)))
        if start and end:
            return start, end
    match = DAY_RANGE_PATTERN.search(text)
    if match:
        month = _month(match.group(3))
        start = _safe_date(int(match.group(4)), month or 0, int(match.group(1)))
        end = _safe_date(int(match.group(4)), month or 0, int(match.group(2)))
        if start and end:
            return start, end
    match = SINGLE_DATE_PATTERN.search(text)
    if match:
        start = _safe_date(int(match.group(3)), _month(match.group(2)) or 0, int(match.group(1)))
        if start:
            return start, start
    return None, None


class GalleryMcubeAdapter(EventSourceAdapter):
    name = "Gallery Mcube"

    def fetch_events(self) -> list[Event]:
        response = requests.get(
            LISTING_URL,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": "Mozilla/5.0 (compatible; ktm-events-bot)"},
        )
        response.raise_for_status()
        events = []
        for title, url in self._extract_exhibition_links(response.text):
            if CALL_PATTERN.search(title):
                continue
            try:
                detail = requests.get(
                    url,
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; ktm-events-bot)"},
                )
                detail.raise_for_status()
            except Exception:  # noqa: BLE001 - one bad page must not drop the rest
                continue
            event = self._parse_detail(title, url, detail.text)
            if event is not None:
                events.append(event)
        return events

    @staticmethod
    def _extract_exhibition_links(html: str) -> list[tuple[str, str]]:
        """The header submenu of the Exhibitions menu item."""
        soup = BeautifulSoup(html, "html.parser")
        for link in soup.find_all("a", href=True):
            if link.get_text(" ", strip=True).lower() != "exhibitions":
                continue
            parent = link.find_parent("li")
            submenu = parent.find("ul") if parent else None
            if submenu is None:
                continue
            seen = set()
            links = []
            for sub_link in submenu.find_all("a", href=True):
                url = sub_link["href"]
                title = sub_link.get_text(" ", strip=True)
                if url in seen or not title or url.rstrip("/") == LISTING_URL.rstrip("/"):
                    continue
                seen.add(url)
                links.append((title, url))
            return links
        return []

    def _parse_detail(
        self, title: str, url: str, html: str
    ) -> Optional[Event]:
        soup = BeautifulSoup(html, "html.parser")
        # Dates live in the page body, not the footer/nav - prefer the
        # article/entry-content block when the theme provides one.
        content = soup.find("article") or soup.find("div", class_="entry-content") or soup
        text = content.get_text(" ", strip=True)
        start, end = _parse_dates(text)
        if start is None:
            return None
        end = end or start
        return Event(
            title=title,
            start=start.strftime("%Y-%m-%dT%H:%M:%S") + TIMEZONE_SUFFIX,
            end=end.strftime("%Y-%m-%dT23:59:59") + TIMEZONE_SUFFIX,
            source_name=self.name,
            source_url=url,
            location=LOCATION,
        )
