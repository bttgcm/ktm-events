"""Tests for the Gallery Mcube exhibition adapter."""

from pathlib import Path

import scrapers.gallery_mcube as gm_module
from scrapers.gallery_mcube import GalleryMcubeAdapter

LISTING_HTML = (
    Path(__file__).parent / "fixtures" / "gallerymcube_exhibition.html"
).read_text(encoding="utf-8")

DETAILS = {
    "https://gallerymcube.com/madeinmindseriesiii/": (
        Path(__file__).parent / "fixtures" / "gallerymcube_madeinmind.html"
    ).read_text(encoding="utf-8"),
    "https://gallerymcube.com/young-artists-show-2026/": (
        Path(__file__).parent / "fixtures" / "gallerymcube_young_artists.html"
    ).read_text(encoding="utf-8"),
    "https://gallerymcube.com/energy-captured-in-paints/": (
        Path(__file__).parent / "fixtures" / "gallerymcube_festive_spirit.html"
    ).read_text(encoding="utf-8"),
}


def test_extract_exhibition_links_from_submenu():
    links = GalleryMcubeAdapter._extract_exhibition_links(LISTING_HTML)
    titles = [t for t, _ in links]
    urls = [u for _, u in links]
    assert titles[0] == "MADE IN MIND Series III : Narratives of The Contemporary"
    assert "https://gallerymcube.com/young-artists-show-2026/" in urls
    # the Exhibitions page itself is not one of its own exhibits
    assert "https://gallerymcube.com/exhibition/" not in urls


def test_parse_detail_reads_prose_date_range():
    adapter = GalleryMcubeAdapter()
    event = adapter._parse_detail(
        "MADE IN MIND Series III : Narratives of The Contemporary",
        "https://gallerymcube.com/madeinmindseriesiii/",
        DETAILS["https://gallerymcube.com/madeinmindseriesiii/"],
    )
    assert event is not None
    # "4 – 21 September 2026", en dash
    assert event.start == "2026-09-04T00:00:00+05:45"
    assert event.end == "2026-09-21T23:59:59+05:45"
    assert event.location == "Gallery Mcube, Mitra Road, Chakupat, Lalitpur"
    assert event.source_url == "https://gallerymcube.com/madeinmindseriesiii/"


def test_parse_detail_without_dates_returns_none():
    adapter = GalleryMcubeAdapter()
    event = adapter._parse_detail(
        "Young Artists Show 2026",
        "https://gallerymcube.com/young-artists-show-2026/",
        DETAILS["https://gallerymcube.com/young-artists-show-2026/"],
    )
    assert event is None


def test_fetch_events_skips_pages_without_dates(monkeypatch, tmp_path):
    class FakeResponse:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            pass

    listing_path = (
        Path(__file__).parent / "fixtures" / "gallerymcube_exhibition.html"
    )
    listing_html = listing_path.read_text(encoding="utf-8")
    # add an Open Call page to the submenu: announcements must be skipped
    listing_html = listing_html.replace(
        '<li><a href="https://gallerymcube.com/energy-captured-in-paints/">',
        '<li><a href="https://gallerymcube.com/open-call-air-mcube/">'
        "Open Call International Artists Residency 2026/2027 In Nepal</a></li>\n"
        '<li><a href="https://gallerymcube.com/energy-captured-in-paints/">',
    )

    def fake_get(url, **kwargs):
        if url == gm_module.LISTING_URL:
            return FakeResponse(listing_html)
        return FakeResponse(DETAILS[url])

    monkeypatch.setattr(gm_module.requests, "get", fake_get)

    events = GalleryMcubeAdapter().fetch_events()
    titles = [e.title for e in events]
    # no dates on the Young Artists page -> skipped; open call -> skipped
    assert "Young Artists Show 2026" not in titles
    assert all("Open Call" not in t for t in titles)
    assert "MADE IN MIND Series III : Narratives of The Contemporary" in titles


def test_parse_dates_shapes():
    start, end = gm_module._parse_dates("runs 19-26 May 2026 at the gallery")
    assert (start.year, start.month, start.day) == (2026, 5, 19)
    assert (end.year, end.month, end.day) == (2026, 5, 26)

    start, end = gm_module._parse_dates("on view 1 May – 17 June 2026")
    assert (start.year, start.month, start.day) == (2026, 5, 1)
    assert (end.year, end.month, end.day) == (2026, 6, 17)

    start, end = gm_module._parse_dates("opening 3 Feb 2024")
    assert (start.year, start.month, start.day) == (2024, 2, 3)

    assert gm_module._parse_dates("no dates here") == (None, None)
