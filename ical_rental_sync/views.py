"""
django_example/views.py
-----------------------
Example Django views showing how to use ical-rental-sync.

Install first:
    pip install ical-rental-sync

Add your iCal URLs to settings.py or directly here.
"""

from datetime import date

from django.http import JsonResponse
from django.views import View

from ical_rental_sync import CalendarSync

# ── Initialise once at module level (shared across requests) ──────────────────
# The built-in cache (default 60 s) means we won't hammer Airbnb/Booking
# on every request.

SYNC = CalendarSync(
    urls={
        "airbnb": "https://www.airbnb.com/calendar/ical/YOUR_LISTING_ID.ics?s=YOUR_SECRET",
        "booking": "https://ical.booking.com/v1/export?t=YOUR_TOKEN",
        # Add as many platforms as you need:
        # "vrbo": "https://...",
    },
    cache_ttl=120,       # cache for 2 minutes
    request_timeout=8,
)


class AvailabilityCheckView(View):
    """
    GET /api/availability/?check_in=2026-06-01&check_out=2026-06-07

    Returns JSON:
        {"available": true}   or   {"available": false}
    """

    def get(self, request):
        check_in_str = request.GET.get("check_in")
        check_out_str = request.GET.get("check_out")

        if not check_in_str or not check_out_str:
            return JsonResponse(
                {"error": "check_in and check_out query params are required."},
                status=400,
            )

        try:
            available = SYNC.is_available(check_in_str, check_out_str)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)

        return JsonResponse({"available": available})


class BookedDatesView(View):
    """
    GET /api/booked-dates/

    Returns a list of all booked dates (useful for a frontend calendar widget).

        {"booked_dates": ["2026-05-20", "2026-05-21", ...]}
    """

    def get(self, request):
        booked = SYNC.get_booked_dates()
        return JsonResponse(
            {"booked_dates": [d.isoformat() for d in booked]}
        )


# ── Celery task for background syncing (optional) ────────────────────────────
# Add this to your tasks.py if you use Celery.
#
# from celery import shared_task
#
# @shared_task
# def refresh_calendar_cache():
#     """Run every 5 minutes via Celery Beat to pre-warm the cache."""
#     SYNC.clear_cache()
#     SYNC.get_combined_availability()   # triggers fresh fetch + fills cache