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

NOV_POST_URL = "https://nepalicinematheque.substack.com/p/events-and-screenings-november-2026"
DEC_POST_URL = "https://nepalicinematheque.substack.com/p/events-and-screenings-december-2026"
REF_DATE = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def make_adapter() -> NepaliCinemathequeAdapter:
    return NepaliCinemathequeAdapter()


def post_by_slug(slug: str) -> dict:
    return next(p for p in POSTS if slug in p["canonical_url"])


def parse_post(slug: str) -> list:
    post = post_by_slug(slug)
    return make_adapter()._parse_content(post["body_html"], post["canonical_url"], REF_DATE)


def test_parse_feed_skips_non_event_posts():
    events = make_adapter()._parse_feed(json.dumps({"posts": POSTS}).encode("utf-8"))

    # Only the "Events & Screenings" posts contribute; "In Cinemas" and
    # the awards post are film-release editorial content without event dates.
    assert all(e.source_name == "Nepali Cinematheque" for e in events)
    assert len(events) > 0


def test_parse_entry_reads_emoji_metadata_lines():
    events = parse_post("events-and-screenings-november-2026")

    airavat = next(e for e in events if "In the Bedroom" in e.title)
    assert airavat.title == (
        "Airavat Picture House will be screening In the Bedroom (2001) by Todd Field"
    )
    assert airavat.start == "2026-11-01T15:00:00+05:45"  # "From 3:00 PM"
    assert airavat.end is None
    assert airavat.location == "Thapathali"
    assert airavat.source_url.startswith(NOV_POST_URL + "#")


def test_parse_entry_handles_date_range_and_missing_time():
    events = parse_post("events-and-screenings-november-2026")

    palestine = next(e for e in events if "Palestine Cinema Days" in e.title)
    assert palestine.start == "2026-11-01T00:00:00+05:45"
    assert palestine.end == "2026-11-03T23:59:59+05:45"
    assert palestine.location == "Aaja Cafe, Chabahil"


def test_parse_entry_handles_ordinal_typo():
    events = parse_post("events-and-screenings-november-2026")

    ampm = next(e for e in events if "AMPM Pub" in e.title)
    # "📅 November 2th" (sic) must still parse as November 2.
    assert ampm.start.startswith("2026-11-02T17:15")


def test_nested_film_lists_do_not_become_events():
    events = parse_post("events-and-screenings-november-2026")

    # The EU festival entry is one event; its nested <ul> of film titles
    # must not be turned into separate (undated) events.
    assert not any(e.title == "Rose (2026) by Markus Schleinzer" for e in events)
    assert any("European Union Film Festival" in e.title for e in events)


def test_parse_content_returns_empty_without_body_html():
    assert make_adapter()._parse_post({"canonical_url": NOV_POST_URL}) == []


def test_parse_entry_skips_entries_without_any_date():
    adapter = make_adapter()
    soup = __import__("bs4").BeautifulSoup(
        "<ul><li><p>A film with no date info</p></li></ul>", "html.parser"
    )
    assert adapter._parse_entry(soup.find("li"), NOV_POST_URL, 0, REF_DATE) is None


# --- December 2026 post -------------------------------------------------
#
# This issue is much looser than November: dates ride inline on the 📅
# line with the time, some appear day-first ("16 December", "7th
# December 2026"), several entries have no 📅 line at all and carry the
# date in prose, and one entry is a grant call whose only "date" is an
# application deadline on a note line.

def test_december_year_is_not_read_as_day_of_month():
    # "📅 Monday, 7th December 2026 ⏱️ 5:15 PM." used to parse as Dec 20
    # ("December 20" from the year) at midnight.
    events = parse_post("events-and-screenings-december-2026")

    perfect_blue = next(e for e in events if "Perfect Blue" in e.title)
    assert perfect_blue.start == "2026-12-07T17:15:00+05:45"
    assert perfect_blue.end is None


def test_december_prose_dates_without_emoji_line():
    # "Airavat Picture House 📍 will be screening 5 documentary features
    # from December 10-12 for free." - no 📅 line, date in prose.
    events = parse_post("events-and-screenings-december-2026")

    airavat = next(e for e in events if "Airavat Picture House" in e.title)
    assert airavat.start == "2026-12-10T00:00:00+05:45"
    assert airavat.end == "2026-12-12T23:59:59+05:45"
    # The stray mid-sentence 📍 is removed from the title.
    assert airavat.title == (
        "Airavat Picture House will be screening 5 documentary features"
        " from December 10-12 for free"
    )


def test_december_time_inline_on_date_line():
    events = parse_post("events-and-screenings-december-2026")

    walawala = next(e for e in events if "WalaWala" in e.title)
    assert walawala.start == "2026-12-12T17:15:00+05:45"  # "📅 December 12th, 5:15 PM"
    assert walawala.location == "Charlie’s Cafe Bar Restro, Durbarmarg"


def test_december_ampersand_range_and_inline_location():
    events = parse_post("events-and-screenings-december-2026")

    swarit = next(e for e in events if "Frames of Palestine" in e.title)
    assert swarit.start == "2026-12-12T14:00:00+05:45"  # "2pm onwards"
    assert swarit.end == "2026-12-13T23:59:59+05:45"
    assert swarit.location == "photo.circle Library, The Yellow House, Jhamsikhel"


def test_december_single_paragraph_entry_with_inline_metadata():
    # The Screen.IN entry is one paragraph containing the title, 📅 date,
    # time and 📍 venue all inline.
    events = parse_post("events-and-screenings-december-2026")

    screenin = next(e for e in events if "Screen.IN" in e.title)
    assert screenin.title.startswith("Screen.IN by Satya is screening with NAZA")
    assert "📅" not in screenin.title and "📍" not in screenin.title
    assert screenin.start == "2026-12-13T16:30:00+05:45"
    assert screenin.location.startswith("Loft @ Sattya, Pulchowk")


def test_december_day_first_date_and_time_range():
    # WOW: "on 12th and 13th December, 2026 ... from 11:00-1:30 pm" -
    # start 11:00 AM (meridiem borrowed from the range end), 2-day span.
    events = parse_post("events-and-screenings-december-2026")

    wow = next(e for e in events if "WOW festival" in e.title)
    assert wow.start == "2026-12-12T11:00:00+05:45"
    assert wow.end == "2026-12-13T23:59:59+05:45"


def test_december_multi_screening_entry_spans_all_dates():
    # Alliance Française entry lists two screenings (10th and 12th) in
    # prose; the event spans both days.
    events = parse_post("events-and-screenings-december-2026")

    af = next(e for e in events if "Alliance Française" in e.title)
    assert af.start == "2026-12-10T17:30:00+05:45"  # "at 5:30 pm"
    assert af.end == "2026-12-12T23:59:59+05:45"


def test_december_range_with_space_after_dash():
    # Human Rights festival: "from 18- 21 December"; the later
    # "announced on 10th December" line must not pull the start earlier.
    events = parse_post("events-and-screenings-december-2026")

    hriff = next(e for e in events if "Human Rights International Film Festival" in e.title)
    assert hriff.start == "2026-12-18T00:00:00+05:45"
    assert hriff.end == "2026-12-21T23:59:59+05:45"


def test_december_day_first_date_line():
    # "📅 16 December, Wednesday 5:00 PM (Seating from 4:00 PM)"
    events = parse_post("events-and-screenings-december-2026")

    naza = next(e for e in events if "Film Southasia" in e.title)
    assert naza.start == "2026-12-16T17:00:00+05:45"
    assert naza.location == "YalaMaya Kendra, Patan Dhoka"


def test_december_grant_deadline_is_not_an_event():
    # The Toni Hagen grant entry's only date is "→⏳ Application
    # deadline: December 15, 2026" - a note line, so no event.
    events = parse_post("events-and-screenings-december-2026")

    assert not any("Toni Hagen" in e.title for e in events)


def test_december_entry_count():
    # 10 entries: 9 dated events + the grant call (skipped). The
    # Screen.IN entry (no date outside its own paragraph... actually it
    # has one inline) - see test_december_single_paragraph_entry.
    events = parse_post("events-and-screenings-december-2026")
    assert len(events) == 9
