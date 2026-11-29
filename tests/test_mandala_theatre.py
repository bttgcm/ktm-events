from pathlib import Path

from scrapers.mandala_theatre import MandalaTheatreAdapter

WHATS_ON_HTML = (
    Path(__file__).parent / "fixtures" / "mandala_whats_on.html"
).read_text(encoding="utf-8")

SHOW_HTML = (
    Path(__file__).parent / "fixtures" / "mandala_show_nilo_sindur.html"
).read_text(encoding="utf-8")

COMING_UP_HTML = (
    Path(__file__).parent / "fixtures" / "mandala_show_naurangi_danphe.html"
).read_text(encoding="utf-8")

SHOW_URL = "https://www.mandalatheatre.com/shows/nilo-sindur"


def test_extract_show_urls_collects_unique_show_pages():
    urls = MandalaTheatreAdapter._extract_show_urls(WHATS_ON_HTML)

    assert SHOW_URL in urls
    assert "https://www.mandalatheatre.com/shows/naurangi-danphe" in urls
    # /whats-on/all-shows and non-show pages must not be picked up
    assert all(u.startswith("https://www.mandalatheatre.com/shows/") for u in urls)
    assert len(urls) == len(set(urls))


def test_parse_show_reads_json_ld_theater_event():
    adapter = MandalaTheatreAdapter()
    event = adapter._parse_show(SHOW_URL, SHOW_HTML)

    assert event is not None
    assert event.title == "Nilo Sindur"
    assert event.start == "2026-11-27T17:00:00+05:45"
    assert event.end == "2026-12-13T23:59:59+05:45"  # bare date -> end of day Nepal time
    assert event.source_url == SHOW_URL
    assert event.location == "Lakhechaur Marga, Thapagaun, Kathmandu, Nepal"
    assert event.description and "social drama" in event.description


def test_parse_show_handles_coming_up_show():
    adapter = MandalaTheatreAdapter()
    event = adapter._parse_show(
        "https://www.mandalatheatre.com/shows/naurangi-danphe", COMING_UP_HTML
    )

    assert event is not None
    assert event.title == "Naurangi Danphe"
    assert event.start == "2026-12-11T16:00:00+05:45"
    assert event.end == "2026-12-13T23:59:59+05:45"


def test_parse_show_returns_none_without_theater_event_ld_json():
    adapter = MandalaTheatreAdapter()
    event = adapter._parse_show(SHOW_URL, "<html><body>no json-ld here</body></html>")
    assert event is None


def test_parse_show_returns_none_without_start_date():
    adapter = MandalaTheatreAdapter()
    event = adapter._parse_show(
        SHOW_URL,
        '<html><head><script type="application/ld+json">'
        '{"@type":"TheaterEvent","name":"X"}</script></head></html>',
    )
    assert event is None
