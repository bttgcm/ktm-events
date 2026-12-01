"""Tests for the photo.circle listing adapter (presentations + workshops)."""

from pathlib import Path

from scrapers.photo_circle import PhotoCircleAdapter, _parse_date_line

LISTING_HTML = (
    Path(__file__).parent / "fixtures" / "photocircle_listing.html"
).read_text(encoding="utf-8")

LISTING_URL = "https://photocircle.com.np/initiatives/presentations/"


def parse_fixture() -> list:
    return PhotoCircleAdapter()._parse_listing(
        LISTING_HTML, LISTING_URL, "presentation"
    )


def by_title(events):
    return {event.title: event for event in events}


def test_extracts_entries_with_dates_and_skips_calls_and_undated():
    events = parse_fixture()
    titles = {e.title for e in events}
    assert "Knowledge-Making Beyond Text" in titles
    # "Call for Applications | PC Fellowship 2026" is an announcement, not an event
    assert all("Call for Applications" not in t for t in titles)
    # entries without a usable date span must be skipped
    assert all("Post without a date" not in t for t in titles)


def test_single_date_is_stored_all_day():
    event = by_title(parse_fixture())["Knowledge-Making Beyond Text"]
    assert event.start == "2026-09-25T00:00:00+05:45"
    assert event.end == "2026-09-25T23:59:59+05:45"
    assert event.source_url == (
        "https://photocircle.com.np/presentations/knowledge-making-beyond-text/"
    )
    assert event.description.startswith("Greetings all+++")
    assert not event.description.endswith("[…]")


def test_abbreviated_month_and_day_range():
    event = by_title(parse_fixture())["Collectors Convention"]
    assert event.start == "2024-02-03T00:00:00+05:45"
    assert event.end == "2024-02-03T23:59:59+05:45"


def test_day_range_spans_first_to_last_day():
    event = by_title(parse_fixture())["Kesang Tseten Retrospective"]
    assert event.start == "2024-02-23T00:00:00+05:45"
    assert event.end == "2024-02-25T23:59:59+05:45"


def test_cross_month_range():
    event = by_title(parse_fixture())["photo.circle 2019 - recap"]
    assert event.start == "2019-01-01T00:00:00+05:45"
    assert event.end == "2019-12-31T23:59:59+05:45"


def test_parse_date_line_handles_loose_spacing():
    start, end = _parse_date_line("1 - 4 February 2024")
    assert (start.year, start.month, start.day) == (2024, 2, 1)
    assert (end.year, end.month, end.day) == (2024, 2, 4)

    assert _parse_date_line("coming soon") == (None, None)
    assert _parse_date_line("32 February 2024") == (None, None)
