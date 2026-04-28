"""
ical_rental_sync/core.py

Core logic for syncing iCal calendars from Airbnb, Booking.com, and other
rental platforms. Secure, no exec/eval, fully typed.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Optional, Union
from urllib.parse import urlparse

import requests
from icalendar import Calendar

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# Data Classes
# ──────────────────────────────────────────────

@dataclass(frozen=True, order=True)
class BookedPeriod:
    """Represents a single booked / blocked period."""

    start: date
    end: date
    source: str = field(compare=False, default="unknown")
    summary: str = field(compare=False, default="")

    def overlaps(self, check_in: date, check_out: date) -> bool:
        """Return True if this period overlaps with the given range."""
        return self.start < check_out and self.end > check_in


@dataclass
class _CacheEntry:
    """Internal: stores a parsed result and its expiry timestamp."""

    periods: list[BookedPeriod]
    expires_at: float  # time.monotonic() value


# ──────────────────────────────────────────────
# Validation helpers (no exec / eval / os.system)
# ──────────────────────────────────────────────

_ALLOWED_SCHEMES = {"http", "https", "webcal"}


def _validate_url(url: str) -> str:
    """
    Validate and normalise a calendar URL.

    - Only http / https / webcal schemes are allowed.
    - webcal is silently rewritten to https.
    - Raises ValueError for anything suspicious.
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise ValueError(
            f"Unsupported URL scheme '{parsed.scheme}'. "
            f"Allowed: {_ALLOWED_SCHEMES}"
        )
    if not parsed.netloc:
        raise ValueError(f"URL has no host: {url!r}")

    # Rewrite webcal -> https (common for Apple / Google exports)
    if parsed.scheme == "webcal":
        url = "https" + url[len("webcal"):]

    return url


def _to_date(value: Union[date, datetime, None]) -> Optional[date]:
    """Safely convert a datetime or date to a plain date object."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date()
    return value  # already a date


# ──────────────────────────────────────────────
# Fetcher
# ──────────────────────────────────────────────

def _fetch_ical(url: str, timeout: int = 10) -> bytes:
    """
    Download an iCal file safely.

    Uses requests with a strict timeout; no shell calls.
    Raises requests.RequestException on network errors.
    """
    headers = {
        "User-Agent": "ical-rental-sync/1.0 (+https://github.com/brigli-the-coder/ical-rental-sync)",
    }
    response = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    response.raise_for_status()
    return response.content


# ──────────────────────────────────────────────
# Parser
# ──────────────────────────────────────────────

def _parse_ical(raw: bytes, source_label: str) -> list[BookedPeriod]:
    """
    Parse raw iCal bytes and return a list of BookedPeriod objects.

    Handles quirks between Airbnb and Booking.com exports
    (all-day vs datetime events, missing DTEND, etc.)
    """
    periods: list[BookedPeriod] = []

    try:
        cal = Calendar.from_ical(raw)
    except Exception as exc:  # icalendar raises generic exceptions
        logger.warning("Failed to parse iCal from %s: %s", source_label, exc)
        return periods

    for component in cal.walk():
        if component.name != "VEVENT":
            continue

        try:
            start_raw = component.get("DTSTART")
            end_raw = component.get("DTEND")

            if start_raw is None:
                continue

            start = _to_date(start_raw.dt)
            end = _to_date(end_raw.dt) if end_raw else start

            if start is None or end is None:
                continue

            # Ensure start < end (some platforms export same-day events)
            if end <= start:
                from datetime import timedelta
                end = start + timedelta(days=1)

            summary = str(component.get("SUMMARY", ""))

            periods.append(BookedPeriod(start=start, end=end, source=source_label, summary=summary))

        except Exception as exc:
            logger.debug("Skipping malformed VEVENT in %s: %s", source_label, exc)
            continue

    return periods


# ──────────────────────────────────────────────
# Main CalendarSync class
# ──────────────────────────────────────────────

class CalendarSync:
    """
    Synchronise multiple iCal rental calendars (Airbnb, Booking.com, etc.)
    into a single unified availability model.

    Example usage::

        sync = CalendarSync(
            urls={
                "airbnb":  "https://www.airbnb.com/calendar/ical/...",
                "booking": "https://ical.booking.com/v1/export?...",
            },
            cache_ttl=120,   # seconds
            request_timeout=10,
        )

        if sync.is_available("2026-06-01", "2026-06-07"):
            print("Dates are free!")

        busy = sync.get_combined_availability()
    """

    def __init__(
        self,
        urls: dict[str, str],
        *,
        cache_ttl: int = 60,
        request_timeout: int = 10,
    ) -> None:
        """
        Parameters
        ----------
        urls:
            Mapping of label -> iCal URL, e.g.
            ``{"airbnb": "https://...", "booking": "https://..."}``.
        cache_ttl:
            Seconds to cache parsed results per URL (default 60).
            Set to 0 to disable caching.
        request_timeout:
            HTTP request timeout in seconds (default 10).
        """
        if not urls:
            raise ValueError("At least one iCal URL must be provided.")

        self._urls: dict[str, str] = {}
        for label, raw_url in urls.items():
            self._urls[label] = _validate_url(raw_url)

        self._cache_ttl = cache_ttl
        self._timeout = request_timeout
        self._cache: dict[str, _CacheEntry] = {}

    # ── Private helpers ──────────────────────────────────────────────────

    def _cache_key(self, url: str) -> str:
        return hashlib.sha256(url.encode()).hexdigest()[:16]

    def _get_periods_for_url(self, label: str, url: str) -> list[BookedPeriod]:
        """Fetch + parse one URL, using cache when valid."""
        key = self._cache_key(url)

        if self._cache_ttl > 0:
            entry = self._cache.get(key)
            if entry and time.monotonic() < entry.expires_at:
                logger.debug("Cache hit for %s", label)
                return entry.periods

        try:
            raw = _fetch_ical(url, timeout=self._timeout)
            periods = _parse_ical(raw, source_label=label)
            logger.info("Fetched %d periods from %s", len(periods), label)
        except requests.RequestException as exc:
            logger.error("Network error fetching %s (%s): %s", label, url, exc)
            # Return stale cache if available rather than crashing
            stale = self._cache.get(key)
            return stale.periods if stale else []

        if self._cache_ttl > 0:
            self._cache[key] = _CacheEntry(
                periods=periods,
                expires_at=time.monotonic() + self._cache_ttl,
            )

        return periods

    # ── Public API ───────────────────────────────────────────────────────

    def get_combined_availability(self) -> list[BookedPeriod]:
        """
        Fetch and merge all configured iCal feeds.

        Returns a sorted list of :class:`BookedPeriod` objects
        representing all blocked date ranges across all platforms.
        """
        all_periods: list[BookedPeriod] = []
        for label, url in self._urls.items():
            all_periods.extend(self._get_periods_for_url(label, url))

        return sorted(set(all_periods))

    def is_available(
        self,
        check_in: Union[str, date],
        check_out: Union[str, date],
    ) -> bool:
        """
        Check whether the property is available for an entire date range.

        Parameters
        ----------
        check_in:
            Arrival date as ``date`` object or ``"YYYY-MM-DD"`` string.
        check_out:
            Departure date as ``date`` object or ``"YYYY-MM-DD"`` string.

        Returns
        -------
        bool
            ``True`` if **no** existing booking overlaps the requested range.

        Raises
        ------
        ValueError
            If check_out is not after check_in.
        """
        if isinstance(check_in, str):
            check_in = date.fromisoformat(check_in)
        if isinstance(check_out, str):
            check_out = date.fromisoformat(check_out)

        if check_out <= check_in:
            raise ValueError("check_out must be after check_in.")

        periods = self.get_combined_availability()
        for period in periods:
            if period.overlaps(check_in, check_out):
                logger.debug(
                    "Conflict found: %s - %s overlaps with booked %s - %s (%s)",
                    check_in, check_out, period.start, period.end, period.source,
                )
                return False

        return True

    def get_booked_dates(self) -> list[date]:
        """
        Return a flat sorted list of every individual date that is booked.

        Useful for highlighting dates in a frontend calendar widget.
        """
        from datetime import timedelta

        booked: set[date] = set()
        for period in self.get_combined_availability():
            current = period.start
            while current < period.end:
                booked.add(current)
                current += timedelta(days=1)

        return sorted(booked)

    def clear_cache(self) -> None:
        """Manually invalidate all cached calendar data."""
        self._cache.clear()
        logger.debug("Cache cleared.")

    def add_url(self, label: str, url: str) -> None:
        """Dynamically add a new iCal feed after initialisation."""
        self._urls[label] = _validate_url(url)

    def remove_url(self, label: str) -> None:
        """Remove a feed by its label."""
        self._urls.pop(label, None)