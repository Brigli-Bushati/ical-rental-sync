"""
tests/test_core.py
------------------
Test suite for ical-rental-sync.
Run with:  pytest -v
"""

import pytest
import responses as resp_mock
from datetime import date

from ical_rental_sync import CalendarSync, BookedPeriod


# ── Fixtures: realistic .ics content ─────────────────────────────────────────

AIRBNB_ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Airbnb Inc//Hosting Calendar 1.0//EN
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260601
DTEND;VALUE=DATE:20260605
SUMMARY:Reserved
UID:airbnb-001@airbnb.com
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260615
DTEND;VALUE=DATE:20260618
SUMMARY:Reserved
UID:airbnb-002@airbnb.com
END:VEVENT
END:VCALENDAR
"""

BOOKING_ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Booking.com//EN
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260610
DTEND;VALUE=DATE:20260613
SUMMARY:Booking.com reservation
UID:booking-001@booking.com
END:VEVENT
END:VCALENDAR
"""

BROKEN_ICS = b"THIS IS NOT VALID ICAL DATA %%% @@@ ###"

AIRBNB_URL = "https://www.airbnb.com/calendar/ical/test.ics"
BOOKING_URL = "https://ical.booking.com/v1/export?t=test"


# ── Helper ────────────────────────────────────────────────────────────────────

def make_sync(cache_ttl: int = 0) -> CalendarSync:
    return CalendarSync(
        urls={"airbnb": AIRBNB_URL, "booking": BOOKING_URL},
        cache_ttl=cache_ttl,
        request_timeout=5,
    )


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestURLValidation:

    def test_valid_https_accepted(self):
        sync = CalendarSync(urls={"a": "https://example.com/cal.ics"}, cache_ttl=0)
        assert "a" in sync._urls

    def test_webcal_rewritten_to_https(self):
        sync = CalendarSync(urls={"a": "webcal://example.com/cal.ics"}, cache_ttl=0)
        assert sync._urls["a"].startswith("https://")

    def test_invalid_scheme_raises(self):
        with pytest.raises(ValueError, match="Unsupported URL scheme"):
            CalendarSync(urls={"a": "ftp://example.com/cal.ics"}, cache_ttl=0)

    def test_no_urls_raises(self):
        with pytest.raises(ValueError, match="At least one"):
            CalendarSync(urls={})

    def test_javascript_scheme_blocked(self):
        with pytest.raises(ValueError):
            CalendarSync(urls={"x": "javascript:alert(1)"}, cache_ttl=0)

    def test_file_scheme_blocked(self):
        with pytest.raises(ValueError):
            CalendarSync(urls={"x": "file:///etc/passwd"}, cache_ttl=0)


@resp_mock.activate
class TestAvailability:

    def _register(self, airbnb=AIRBNB_ICS, booking=BOOKING_ICS):
        resp_mock.add(resp_mock.GET, AIRBNB_URL, body=airbnb, status=200)
        resp_mock.add(resp_mock.GET, BOOKING_URL, body=booking, status=200)

    def test_is_available_free_dates(self):
        self._register()
        sync = make_sync()
        assert sync.is_available("2026-05-01", "2026-05-31") is True

    def test_is_available_conflicts_airbnb(self):
        self._register()
        sync = make_sync()
        # Overlaps with Airbnb block 2026-06-01 to 2026-06-05
        assert sync.is_available("2026-05-30", "2026-06-02") is False

    def test_is_available_conflicts_booking(self):
        self._register()
        sync = make_sync()
        # Overlaps with Booking block 2026-06-10 to 2026-06-13
        assert sync.is_available("2026-06-09", "2026-06-11") is False

    def test_is_available_accepts_date_objects(self):
        self._register()
        sync = make_sync()
        assert sync.is_available(date(2026, 7, 1), date(2026, 7, 10)) is True

    def test_checkout_equals_checkin_raises(self):
        self._register()
        sync = make_sync()
        with pytest.raises(ValueError, match="check_out must be after"):
            sync.is_available("2026-06-01", "2026-06-01")

    def test_checkout_before_checkin_raises(self):
        self._register()
        sync = make_sync()
        with pytest.raises(ValueError):
            sync.is_available("2026-06-05", "2026-06-01")

    def test_get_combined_returns_all_periods(self):
        self._register()
        sync = make_sync()
        periods = sync.get_combined_availability()
        # 2 from Airbnb + 1 from Booking = 3 total
        assert len(periods) == 3

    def test_get_booked_dates_flat_list(self):
        self._register()
        sync = make_sync()
        booked = sync.get_booked_dates()
        assert isinstance(booked, list)
        assert date(2026, 6, 1) in booked
        assert date(2026, 6, 10) in booked
        # checkout date itself is NOT booked (half-open intervals)
        assert date(2026, 6, 5) not in booked


@resp_mock.activate
class TestResilience:

    def test_broken_ical_returns_empty_not_crash(self):
        resp_mock.add(resp_mock.GET, AIRBNB_URL, body=BROKEN_ICS, status=200)
        resp_mock.add(resp_mock.GET, BOOKING_URL, body=BOOKING_ICS, status=200)
        sync = make_sync()
        # Should not raise; broken feed is silently skipped
        periods = sync.get_combined_availability()
        assert len(periods) == 1  # only Booking result

    def test_network_error_returns_empty_not_crash(self):
        resp_mock.add(resp_mock.GET, AIRBNB_URL, body=Exception("timeout"))
        resp_mock.add(resp_mock.GET, BOOKING_URL, body=BOOKING_ICS, status=200)
        sync = make_sync()
        periods = sync.get_combined_availability()
        assert len(periods) >= 1  # at least Booking works

    def test_http_404_does_not_crash(self):
        resp_mock.add(resp_mock.GET, AIRBNB_URL, status=404)
        resp_mock.add(resp_mock.GET, BOOKING_URL, body=BOOKING_ICS, status=200)
        sync = make_sync()
        periods = sync.get_combined_availability()
        assert all(p.source == "booking" for p in periods)


@resp_mock.activate
class TestCache:

    def test_cache_prevents_second_request(self):
        resp_mock.add(resp_mock.GET, AIRBNB_URL, body=AIRBNB_ICS, status=200)
        resp_mock.add(resp_mock.GET, BOOKING_URL, body=BOOKING_ICS, status=200)

        sync = CalendarSync(
            urls={"airbnb": AIRBNB_URL, "booking": BOOKING_URL},
            cache_ttl=60,
        )

        sync.get_combined_availability()  # first call - hits network
        sync.get_combined_availability()  # second call - should use cache

        # Only 2 real HTTP calls should have been made (1 per URL, not 4)
        assert len(resp_mock.calls) == 2

    def test_clear_cache_forces_refetch(self):
        resp_mock.add(resp_mock.GET, AIRBNB_URL, body=AIRBNB_ICS, status=200)
        resp_mock.add(resp_mock.GET, BOOKING_URL, body=BOOKING_ICS, status=200)
        resp_mock.add(resp_mock.GET, AIRBNB_URL, body=AIRBNB_ICS, status=200)
        resp_mock.add(resp_mock.GET, BOOKING_URL, body=BOOKING_ICS, status=200)

        sync = CalendarSync(
            urls={"airbnb": AIRBNB_URL, "booking": BOOKING_URL},
            cache_ttl=60,
        )

        sync.get_combined_availability()
        sync.clear_cache()
        sync.get_combined_availability()  # should re-fetch

        assert len(resp_mock.calls) == 4


class TestDynamicURLManagement:

    def test_add_url(self):
        sync = CalendarSync(urls={"a": "https://example.com/a.ics"}, cache_ttl=0)
        sync.add_url("b", "https://example.com/b.ics")
        assert "b" in sync._urls

    def test_remove_url(self):
        sync = CalendarSync(
            urls={"a": "https://example.com/a.ics", "b": "https://example.com/b.ics"},
            cache_ttl=0,
        )
        sync.remove_url("b")
        assert "b" not in sync._urls

    def test_remove_nonexistent_url_no_error(self):
        sync = CalendarSync(urls={"a": "https://example.com/a.ics"}, cache_ttl=0)
        sync.remove_url("does_not_exist")  # should not raise