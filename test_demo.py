"""
test_demo.py
------------
Copy this file into your project folder and run:

    pip install ical-rental-sync
    python test_demo.py

This script simulates real iCal data WITHOUT hitting any real Airbnb/Booking URLs,
so it works 100% offline and is safe to run anytime.
"""

from datetime import date
from unittest.mock import patch, MagicMock
import sys

# ── We mock the HTTP requests so no real network is needed ───────────────────

FAKE_AIRBNB_ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Airbnb Inc//Hosting Calendar 1.0//EN
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261001
DTEND;VALUE=DATE:20261005
SUMMARY:Reserved
UID:test-001@airbnb.com
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261020
DTEND;VALUE=DATE:20261025
SUMMARY:Reserved
UID:test-002@airbnb.com
END:VEVENT
END:VCALENDAR
"""

FAKE_BOOKING_ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Booking.com//EN
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261010
DTEND;VALUE=DATE:20261013
SUMMARY:Booking.com reservation
UID:test-003@booking.com
END:VEVENT
END:VCALENDAR
"""


def fake_get(url, **kwargs):
    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    if "airbnb" in url:
        mock_response.content = FAKE_AIRBNB_ICS
    else:
        mock_response.content = FAKE_BOOKING_ICS
    return mock_response


# ── Run the demo ─────────────────────────────────────────────────────────────

def main():
    try:
        from ical_rental_sync import CalendarSync
    except ImportError:
        print("❌  Library not installed. Run:  pip install ical-rental-sync")
        sys.exit(1)

    print("\n" + "="*55)
    print("  ical-rental-sync  —  Demo Test")
    print("="*55)

    with patch("ical_rental_sync.core.requests.get", side_effect=fake_get):
        sync = CalendarSync(
            urls={
                "airbnb":  "https://www.airbnb.com/calendar/ical/demo.ics",
                "booking": "https://ical.booking.com/v1/export?t=demo",
            },
            cache_ttl=0,
        )

        print("\n📅  Combined booked periods:")
        for period in sync.get_combined_availability():
            print(f"   [{period.source:>10}]  {period.start}  →  {period.end}")

        print("\n🗓️  All booked dates (flat list):")
        booked = sync.get_booked_dates()
        print(f"   {len(booked)} dates blocked in total")
        print(f"   First: {booked[0]}   Last: {booked[-1]}")

        print("\n✅  Availability checks:")

        tests = [
            ("2026-09-01", "2026-09-30", True,  "September — completely free"),
            ("2026-09-28", "2026-10-03", False, "Overlaps Airbnb block (Oct 1-5)"),
            ("2026-10-05", "2026-10-09", True,  "Gap between Airbnb and Booking blocks"),
            ("2026-10-09", "2026-10-12", False, "Overlaps Booking block (Oct 10-13)"),
            ("2026-10-25", "2026-10-30", True,  "After all blocks — free"),
        ]

        all_passed = True
        for check_in, check_out, expected, label in tests:
            result = sync.is_available(check_in, check_out)
            icon = "✅" if result == expected else "❌  FAIL"
            if result != expected:
                all_passed = False
            print(f"   {icon}  {check_in} → {check_out}  |  {label}")

        print("\n" + "="*55)
        if all_passed:
            print("  🎉  All tests passed! Library is working correctly.")
        else:
            print("  ❌  Some tests failed. Check the output above.")
        print("="*55 + "\n")


if __name__ == "__main__":
    main()