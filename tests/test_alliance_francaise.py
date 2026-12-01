"""Tests for the Alliance Française newsletter adapter.

The fixture is a trimmed copy of a real weekly issue (recipient info
removed). It exercises the prose conventions the parser depends on:
the issue header date, the recurring "Weekly happening" blocks, the
"Coming soon" section, and the one-off event blocks with their
⌚/📍/🎫 metadata lines.
"""

from pathlib import Path

import scrapers.alliance_francaise as af_module
from scrapers.alliance_francaise import AllianceFrancaiseAdapter

ISSUE_HTML = (
    Path(__file__).parent / "fixtures" / "afk_newsletter.html"
).read_text(encoding="utf-8")

ISSUE_URL = (
    "https://edzdh.r.a.d.sendibm1.com/mk/mr/sh/SMJz09SDriOHTBr4znYRZktEKnCi/emgUToSNACmQ"
)


def parse_fixture() -> list:
    adapter = AllianceFrancaiseAdapter()
    return adapter._parse_issue(ISSUE_HTML, ISSUE_URL)


def by_title(events):
    return {event.title: event for event in events}


def test_extracts_dated_events_and_skips_recurring_and_coming_soon():
    events = parse_fixture()
    titles = {e.title for e in events}
    assert "Discover the tempera painting art 🎨" in titles
    assert "EFiK & AFK’s Christmas Market 2026!" in titles
    # recurring "Weekly happening" and "Coming soon" sections must not appear
    assert all("Book Club" not in t for t in titles)
    assert all("Micro-Folie" not in t for t in titles)
    assert all("intensive class" not in t for t in titles)
    # "Last weeks highlights" recap must not be glued onto the last event
    assert all("Classes have resumed" not in (e.description or "") for e in events)


def test_event_fields_from_metadata_lines():
    event = by_title(parse_fixture())["Discover the tempera painting art 🎨"]

    # "Thursday, December 3" has no year; inferred from the issue header
    # (Monday, November 30 2026).
    assert event.start == "2026-12-03T17:00:00+05:45"
    assert event.end is None  # a single time means no end
    assert event.location == "Alliance Française's Auditorium"
    assert event.source_url == ISSUE_URL
    assert event.source_name == "Alliance Française de Katmandou"
    assert "Adeline Scherman" in (event.description or "")


def test_time_range_and_location_are_parsed():
    event = by_title(parse_fixture())["EFiK & AFK’s Christmas Market 2026!"]

    assert event.start == "2026-12-05T10:00:00+05:45"
    assert event.end == "2026-12-05T16:00:00+05:45"  # "10:00 AM  to 4:00 PM"
    assert event.location == "EFIK International School"


def test_start_time_only_and_onwards_wording():
    events = by_title(parse_fixture())
    event = next(
        e for e in events.values() if e.start == "2026-12-02T18:00:00+05:45"
    )
    assert event.end is None  # "6:00 PM onwards"
    assert event.location == "Gaddi Baithak, Kathmandu Durbar Square"
    # run-on first paragraph: title capped at a readable length
    assert event.title.endswith("…")
    assert len(event.title) <= 101


def test_year_inference_rolls_into_next_year():
    adapter = AllianceFrancaiseAdapter()
    # Issue dated late December; an event listed as "Friday, January 9"
    # must land in the following year, not the one just ending.
    heading = af_module.DATE_HEADING_PATTERN.match("Friday, January 9")
    event = adapter._parse_event_block(
        heading,
        ["Annual party", "⌚ 7:00 PM"],
        af_module.datetime(2026, 12, 28),
        "https://example.test/issue",
    )
    assert event is not None
    assert event.start == "2027-01-09T19:00:00+05:45"


def test_fetch_events_dedupes_events_repeated_across_issues(monkeypatch, tmp_path):
    # AFK often re-announces the same event in several weekly issues
    # (identical title and date, slightly different blurb). The newest
    # issue's version must win and the older one must be dropped.
    newer_issue = ISSUE_HTML
    older_issue = ISSUE_HTML.replace(
        "Join us for a joyful day of arts, crafts, drinks, and Christmas cheer!",
        "Earlier blurb: a joyful day of arts, crafts, drinks, and cheer!",
    )

    url_list = tmp_path / "urls.txt"
    # newest first
    url_list.write_text(
        "# comment line\n"
        "https://example.test/newer\nhttps://example.test/older\n",
        encoding="utf-8",
    )

    responses = {
        "https://example.test/newer": newer_issue,
        "https://example.test/older": older_issue,
    }

    class FakeResponse:
        text = ""

        def raise_for_status(self) -> None:
            pass

    def fake_get(url, **kwargs):
        response = FakeResponse()
        response.text = responses[url]
        return response

    monkeypatch.setattr(af_module.requests, "get", fake_get)

    adapter = AllianceFrancaiseAdapter(url_list_path=url_list)
    events = adapter.fetch_events()

    christmas = [e for e in events if "Christmas Market" in e.title]
    assert len(christmas) == 1
    # the newest issue's version wins
    assert christmas[0].title == "EFiK & AFK’s Christmas Market 2026!"
    assert christmas[0].source_url == "https://example.test/newer"


def test_restricted_access_events_are_dropped():
    adapter = AllianceFrancaiseAdapter()
    heading = af_module.DATE_HEADING_PATTERN.match("Friday, December 11")
    event = adapter._parse_event_block(
        heading,
        ["Ciné-club: a film screening", "⌚ 5:00 PM", "🎫 For members only"],
        af_module.datetime(2026, 11, 30),
        "https://example.test/issue",
    )
    assert event is None


def test_public_and_unspecified_access_events_are_kept():
    adapter = AllianceFrancaiseAdapter()
    heading = af_module.DATE_HEADING_PATTERN.match("Friday, December 11")

    kept = adapter._parse_event_block(
        heading,
        ["An artist talk", "⌚ 5:00 PM", "🎫 Free upon registration"],
        af_module.datetime(2026, 11, 30),
        "https://example.test/issue",
    )
    assert kept is not None

    # no accessibility info at all: kept by default
    unspecified = adapter._parse_event_block(
        heading,
        ["An exhibition opening", "⌚ 5:00 PM"],
        af_module.datetime(2026, 11, 30),
        "https://example.test/issue",
    )
    assert unspecified is not None


def test_empty_url_list_returns_no_events(tmp_path):
    adapter = AllianceFrancaiseAdapter(url_list_path=tmp_path / "missing.txt")
    assert adapter.fetch_events() == []
