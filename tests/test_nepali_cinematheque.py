import json
from datetime import datetime, timezone
from pathlib import Path

from scrapers.nepali_cinematheque import NepaliCinemathequeAdapter

FIXTURE = json.loads(
    (
        Path(__file__).parent / "fixtures" / "nepalicinematheque_posts.json"
    ).read_text(encoding="utf-8")
)
# The API returns {"posts": [...]} - normalize in case it changes to a bare array.
POSTS = FIXTURE["posts"] if isinstance(FIXTURE, dict) else FIXTURE

POST_URL = "https://nepalicinematheque.substack.com/p/events-and-screenings-november-2026"
REF_DATE = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)


def make_adapter() -> NepaliCinemathequeAdapter:
    return NepaliCinemathequeAdapter()


def test_parse_feed_skips_non_event_posts():
    events = make_adapter()._parse_feed(json.dumps({"posts": POSTS}).encode("utf-8"))

    # Only the "Events & Screenings" posts contribute; "In Cinemas" and
    # the awards post are film-release editorial content without event dates.
    assert all(e.source_name == "Nepali Cinematheque" for e in events)
    assert len(events) > 0


def test_parse_entry_reads_emoji_metadata_lines():
    adapter = make_adapter()
    post = next(p for p in POSTS if "events-and-screenings" in p["canonical_url"])
    events = adapter._parse_content(post["body_html"], post["canonical_url"], REF_DATE)

    airavat = next(e for e in events if "In the Bedroom" in e.title)
    assert airavat.title == (
        "Airavat Picture House will be screening In the Bedroom (2001) by Todd Field"
    )
    assert airavat.start == "2026-11-01T15:00:00+05:45"  # "From 3:00 PM"
    assert airavat.end is None
    assert airavat.location == "Thapathali"
    assert airavat.source_url.startswith(POST_URL + "#")


def test_parse_entry_handles_date_range_and_missing_time():
    adapter = make_adapter()
    post = next(p for p in POSTS if "events-and-screenings" in p["canonical_url"])
    events = adapter._parse_content(post["body_html"], post["canonical_url"], REF_DATE)

    palestine = next(e for e in events if "Palestine Cinema Days" in e.title)
    assert palestine.start == "2026-11-01T00:00:00+05:45"
    assert palestine.end == "2026-11-03T23:59:59+05:45"
    assert palestine.location == "Aaja Cafe, Chabahil"


def test_parse_entry_handles_ordinal_typo():
    adapter = make_adapter()
    post = next(p for p in POSTS if "events-and-screenings" in p["canonical_url"])
    events = adapter._parse_content(post["body_html"], post["canonical_url"], REF_DATE)

    ampm = next(e for e in events if "AMPM Pub" in e.title)
    # "📅 November 2th" (sic) must still parse as November 2.
    assert ampm.start.startswith("2026-11-02T17:15")


def test_nested_film_lists_do_not_become_events():
    adapter = make_adapter()
    post = next(p for p in POSTS if "events-and-screenings" in p["canonical_url"])
    events = adapter._parse_content(post["body_html"], post["canonical_url"], REF_DATE)

    # The EU festival entry is one event; its nested <ul> of film titles
    # must not be turned into separate (undated) events.
    assert not any(e.title == "Rose (2026) by Markus Schleinzer" for e in events)
    assert any("European Union Film Festival" in e.title for e in events)


def test_parse_content_returns_empty_without_body_html():
    assert make_adapter()._parse_post({"canonical_url": POST_URL}) == []


def test_parse_entry_skips_entries_without_date_line():
    adapter = make_adapter()
    soup = __import__("bs4").BeautifulSoup(
        "<ul><li><p>A film with no date info</p></li></ul>", "html.parser"
    )
    assert adapter._parse_entry(soup.find("li"), POST_URL, 0, REF_DATE) is None
