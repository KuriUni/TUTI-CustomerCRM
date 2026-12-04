"""Time handling for the administrator CRM: store UTC, show JST.

Three different clocks meet in this app:

* the TUTI admin API reports every timestamp in UTC without an offset
  (``2026-11-30 14:59:00`` means UTC);
* Stripe payloads are UTC;
* the CRM used to stamp its own rows with ``datetime.now()`` — the host clock.

On a JST host that mixed 9 hours into the same screen: the dashboard said a
sync happened at 00:07 while the licenses list printed an expiry nine hours
early. Everything the CRM writes is now UTC with an explicit ``Z`` suffix, and
the browser renders JST with the UTC value in a tooltip.

Rows that older builds wrote with the local clock are rewritten once by
``main._migrate_local_timestamps``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

UTC = timezone.utc
JST = timezone(timedelta(hours=9))

_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d")


def now_utc() -> str:
    """Current time as ``YYYY-MM-DDTHH:MM:SSZ`` (the storage format)."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse(value):
    """Return an aware UTC datetime for any stored stamp, or ``None``.

    A stamp without an offset is UTC: that is what TUTI, Stripe and every row
    written after the migration use. Nothing in the CRM writes naive local
    time any more, so this assumption is safe and keeps legacy rows readable.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    text = str(value).strip()
    if not text:
        return None
    if text[-1] in "zZ":
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        for pattern in _FORMATS:
            try:
                parsed = datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def to_jst(value) -> str:
    """``YYYY-MM-DD HH:MM`` in JST, or ``""`` when the stamp is unreadable."""
    parsed = parse(value)
    if parsed is None:
        return ""
    return parsed.astimezone(JST).strftime("%Y-%m-%d %H:%M")


def today_jst():
    """Operator calendar day in JST, so "残り3日" does not depend on the host clock."""
    return datetime.now(UTC).astimezone(JST).date()


def jst_date(value):
    """The JST calendar date of a stamp, or ``None``."""
    parsed = parse(value)
    return None if parsed is None else parsed.astimezone(JST).date()


def days_until(stamp):
    """Calendar days from today (JST) to ``stamp``'s JST date, or ``None``."""
    parsed = parse(stamp)
    if parsed is None:
        return None
    return (parsed.astimezone(JST).date() - today_jst()).days


def seconds_since(value):
    """Age of a stamp in seconds (negative when it sits in the future)."""
    parsed = parse(value)
    if parsed is None:
        return None
    return (datetime.now(UTC) - parsed).total_seconds()


def looks_naive_local(value) -> bool:
    """True when a stored stamp carries no offset and may be a legacy local one."""
    text = str(value or "").strip()
    if not text:
        return False
    if text[-1] in "zZ":
        return False
    tail = text[10:]
    return "+" not in tail and "-" not in tail


def legacy_local_to_utc(value):
    """Rewrite a naive *local* stamp as UTC.

    Only used by the one-time migration: before ``timestamps_utc`` every row the
    CRM wrote used the host clock. Anything already carrying an offset, and
    anything unparsable, is returned unchanged so the migration is safe to run
    against unexpected data.
    """
    if not looks_naive_local(value):
        return value
    try:
        parsed = datetime.fromisoformat(str(value).strip())
    except ValueError:
        parsed = None
        for pattern in _FORMATS:
            try:
                parsed = datetime.strptime(str(value).strip(), pattern)
                break
            except ValueError:
                continue
        if parsed is None:
            return value
    local_zone = datetime.now().astimezone().tzinfo
    aware = parsed.replace(tzinfo=local_zone)
    return aware.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
