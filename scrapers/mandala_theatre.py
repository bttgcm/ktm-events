"""Adapter for https://www.mandalatheatre.com/whats-on.

The site was redesigned in late 2026: the old JetEngine-based
/events/ listing is gone and shows now live under /shows/<slug>. The
listing page itself has no machine-readable dates, but every show
detail page embeds a schema.org "TheaterEvent" JSON-LD block with
startDate / endDate / location / description - so we collect the show
URLs from the listing and read the real fields from each page's
JSON-LD.

endDate is a bare date ("2026-12-13") with no time or offset; it is
normalized to end-of-day Nepal time so the pipeline's stale-event
cutoff (which compares timezone-aware datetimes) doesn't crash on it.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

import requests
from bs4 import BeautifulSoup

from .base import Event, EventSourceAdapter

LISTING_URL = "https://www.mandalatheatre.com/whats-on"
REQUEST_TIMEOUT = 10
NEPAL_TZ = "+05:45"


class MandalaTheatreAdapter(EventSourceAdapter):
    name = "Mandala Theatre"

    def fetch_events(self) -> list[Event]:
        response = requests.get(LISTING_URL, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        urls = self._extract_show_urls(response.text)

        events: list[Event] = []
        for url in urls:
            event = self._fetch_show(url)
            if event is not None:
                events.append(event)
        return events

    @staticmethod
    def _extract_show_urls(html: str) -> list[str]:
        soup = BeautifulSoup(html, "html.parser")
        urls: list[str] = []
        seen: set[str] = set()
        for a in soup.select("a[href*='/shows/']"):
            href = a.get("href")
            if not href:
                continue
            url = href if href.startswith("http") else f"https://www.mandalatheatre.com{href}"
            if url in seen:
                continue
            seen.add(url)
            urls.append(url)
        return urls

    def _fetch_show(self, url: str) -> Optional[Event]:
        try:
            response = requests.get(url, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException:
            return None
        return self._parse_show(url, response.text)

    def _parse_show(self, url: str, html: str) -> Optional[Event]:
        data = self._extract_theater_event(html)
        if data is None:
            return None

        title = (data.get("name") or "").strip()
        start = self._normalize_start(data.get("startDate") or "")
        if not title or start is None:
            return None

        return Event(
            title=title,
            start=start,
            end=self._normalize_end(data.get("endDate")),
            source_name=self.name,
            source_url=url,
            location=self._extract_location(data.get("location")),
            description=(data.get("description") or "").strip() or None,
            image=data.get("image") if isinstance(data.get("image"), str) else None,
        )

    @staticmethod
    def _extract_theater_event(html: str) -> Optional[dict]:
        soup = BeautifulSoup(html, "html.parser")
        for script in soup.select('script[type="application/ld+json"]'):
            if not script.string:
                continue
            try:
                data = json.loads(script.string, strict=False)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and data.get("@type") == "TheaterEvent":
                return data
        return None

    @classmethod
    def _normalize_start(cls, start: str) -> Optional[str]:
        # Already a full ISO timestamp with offset, e.g. "2026-11-27T17:00:00+05:45".
        try:
            return datetime.fromisoformat(start).isoformat()
        except ValueError:
            return None

    @classmethod
    def _normalize_end(cls, end: object) -> Optional[str]:
        if not isinstance(end, str) or not end.strip():
            return None
        text = end.strip()
        if "T" not in text:  # bare date like "2026-12-13" -> end of day, Nepal time
            text = f"{text}T23:59:59{NEPAL_TZ}"
        try:
            return datetime.fromisoformat(text).isoformat()
        except ValueError:
            return None

    @staticmethod
    def _extract_location(data: object) -> Optional[str]:
        if not isinstance(data, dict):
            return None
        name = (data.get("name") or "").strip()
        address = data.get("address")
        parts: list[str] = []
        if name and name != "Mandala Theatre, Mandala Theatre":  # site quirk: duplicated venue name
            parts.append(name)
        if isinstance(address, dict):
            street = (address.get("streetAddress") or "").strip()
            if street:
                parts.append(street)
        return ", ".join(parts) or None
