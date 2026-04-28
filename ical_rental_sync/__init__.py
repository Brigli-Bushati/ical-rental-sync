"""
ical-rental-sync
~~~~~~~~~~~~~~~~

A secure, zero-boilerplate Python library for syncing iCal calendars
from Airbnb, Booking.com, and other rental platforms.

Quick start::

    from ical_rental_sync import CalendarSync

    sync = CalendarSync(
        urls={
            "airbnb":  "https://www.airbnb.com/calendar/ical/...",
            "booking": "https://ical.booking.com/v1/export?...",
        }
    )

    if sync.is_available("2026-06-01", "2026-06-07"):
        print("Free!")
"""

from .core import BookedPeriod, CalendarSync

__all__ = ["CalendarSync", "BookedPeriod"]
__version__ = "0.1.0"
__author__ = "Brigli The Coder"