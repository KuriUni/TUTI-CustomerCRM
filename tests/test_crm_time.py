"""Time handling: UTC storage, JST display.

The CRM mixes three clocks (TUTI's admin API, Stripe, and its own rows). These
tests pin the contract that keeps them comparable: every stamp the CRM writes
carries an explicit ``Z``, a stamp without an offset is read as UTC, and the
browser renders JST.
"""
import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import crm_time  # noqa: E402


class NowTests(unittest.TestCase):
    def test_now_is_utc_with_explicit_offset(self):
        stamp = crm_time.now_utc()
        self.assertTrue(stamp.endswith("Z"), stamp)
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_now_matches_the_real_clock(self):
        parsed = crm_time.parse(crm_time.now_utc())
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.tzinfo, timezone.utc)
        self.assertLess(abs((datetime.now(timezone.utc) - parsed).total_seconds()), 5)

    def test_jst_display_is_nine_hours_ahead(self):
        self.assertEqual(crm_time.to_jst("2026-11-30T14:59:00Z"), "2026-11-30 23:59")
        self.assertEqual(crm_time.to_jst("2026-11-30 14:59:00"), "2026-11-30 23:59")
        self.assertEqual(crm_time.to_jst("2026-11-30T23:30:00Z"), "2026-12-01 08:30")
        self.assertEqual(crm_time.to_jst("2026-11-30T23:30:00+00:00"), "2026-12-01 08:30")
        self.assertEqual(crm_time.to_jst("2026-11-30T08:30:00+09:00"), "2026-11-30 08:30")


class ParseTests(unittest.TestCase):
    def test_offsets_are_normalised_to_utc(self):
        self.assertEqual(crm_time.parse("2026-11-30T23:30:00+09:00").hour, 14)
        self.assertEqual(crm_time.parse("2026-11-30T14:30:00Z").hour, 14)

    def test_naive_tutti_and_stripe_stamps_are_utc(self):
        for text in ("2026-11-30 14:30:00", "2026-11-30T14:30:00", "2026-11-30 14:30"):
            parsed = crm_time.parse(text)
            self.assertIsNotNone(parsed, text)
            self.assertEqual(parsed.hour, 14, text)
            self.assertEqual(parsed.tzinfo, timezone.utc, text)

    def test_date_only_and_garbage(self):
        self.assertEqual(crm_time.parse("2026-11-30").date().isoformat(), "2026-11-30")
        self.assertIsNone(crm_time.parse(""))
        self.assertIsNone(crm_time.parse(None))
        self.assertIsNone(crm_time.parse("not-a-date"))
        self.assertIsNone(crm_time.parse("2026-13-45 99:99:99"))
        self.assertEqual(crm_time.to_jst("not-a-date"), "")

    def test_aware_datetime_objects_are_accepted(self):
        stamp = datetime(2026, 11, 30, 14, 30, tzinfo=timezone(timedelta(hours=9)))
        self.assertEqual(crm_time.parse(stamp).hour, 5)


class AgeTests(unittest.TestCase):
    def test_seconds_since(self):
        self.assertIsNone(crm_time.seconds_since(""))
        self.assertLess(crm_time.seconds_since(crm_time.now_utc()), 5)
        self.assertGreater(crm_time.seconds_since("2000-01-01T00:00:00Z"), 0)
        self.assertLess(crm_time.seconds_since("2099-01-01T00:00:00Z"), 0)


class LegacyMigrationTests(unittest.TestCase):
    """A legacy stamp used the host clock; the migration must relabel it as UTC."""

    def test_local_stamp_is_shifted_by_the_host_offset(self):
        local = datetime(2026, 11, 16, 0, 7, 0)
        converted = crm_time.legacy_local_to_utc(local.isoformat())
        expected = local.replace(tzinfo=datetime.now().astimezone().tzinfo).astimezone(timezone.utc)
        self.assertEqual(converted, expected.replace(microsecond=0).isoformat().replace("+00:00", "Z"))

    def test_stamps_that_already_carry_an_offset_are_left_alone(self):
        for text in ("2026-11-16T00:07:00Z", "2026-11-16T09:07:00+09:00", "2026-11-16T00:07:00-05:00"):
            self.assertEqual(crm_time.legacy_local_to_utc(text), text)

    def test_unparsable_values_are_left_alone(self):
        for text in ("", "not-a-date", "2026-11"):
            self.assertEqual(crm_time.legacy_local_to_utc(text), text)

    def test_looks_naive_local(self):
        self.assertTrue(crm_time.looks_naive_local("2026-11-16T00:07:00"))
        self.assertFalse(crm_time.looks_naive_local("2026-11-16T00:07:00Z"))
        self.assertFalse(crm_time.looks_naive_local("2026-11-16T00:07:00+09:00"))
        self.assertFalse(crm_time.looks_naive_local(""))


class NoNaiveClockTests(unittest.TestCase):
    """Guard: nothing outside crm_time.py may read a clock that is not UTC.

    This is the same class of defect the migration repaired. A new
    ``datetime.now()`` would silently reintroduce the nine-hour skew, so it
    fails here instead of in production.
    """

    ALLOWED = {"crm_time.py"}

    def test_only_crm_time_touches_the_clock(self):
        offenders = []
        for path in sorted(ROOT.glob("*.py")):
            if path.name in self.ALLOWED:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                for needle in ("datetime.now()", "datetime.utcnow()", "time.localtime()", "date.today()"):
                    if needle in line:
                        offenders.append(f"{path.name}:{lineno}: {needle}")
        self.assertEqual(offenders, [], "naive clock reads:\n" + "\n".join(offenders))

    def test_utc_now_is_allowed(self):
        # datetime.now(timezone.utc) is legitimate; only naive reads are banned.
        line = "now = datetime.now(timezone.utc)"
        self.assertNotIn("datetime.now()", line)


class FrontendClockTests(unittest.TestCase):
    """The browser must format with Intl in JST and keep UTC in the tooltip."""

    def setUp(self):
        self.source = (ROOT / "static" / "app.js").read_text(encoding="utf-8")

    def test_jst_formatters_exist(self):
        self.assertIn("timeZone: JST", self.source)
        self.assertIn("const JST = 'Asia/Tokyo'", self.source)

    def test_naive_stamps_are_read_as_utc(self):
        # parseStamp appends Z when the server value has no offset.
        self.assertIn("`${normalized}Z`", self.source)

    def test_tooltip_shows_utc(self):
        self.assertIn("UTC ${stamp.toISOString()", self.source)

    def test_no_leftover_naive_formatting(self):
        self.assertNotIn("String(value).replace('T', ' ').slice(0, 16) : '—'", self.source)


if __name__ == "__main__":
    unittest.main()
