"""Tests for TUTI CRM expiry notifications (Slack / SMTP) and throttling."""
import os
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
_DATA_OWNER = "main" not in sys.modules
if _DATA_OWNER:
    os.environ["CRM_DATA"] = tempfile.mkdtemp(prefix="crm-notify-test-")
os.environ["CRM_PASSWORD"] = "test-password"
os.environ["CRM_SESSION_KEY"] = "test-session-key-" + "x" * 40
sys.path.insert(0, str(ROOT))

import main  # noqa: E402
import notify  # noqa: E402

DATA = str(main.DATA_DIR)


class NotifyTests(unittest.TestCase):
    def setUp(self):
        main.initialize()
        # Keep the fixture expiry ahead of every threshold used below
        # (5/30/60 days): a fixed calendar date turns into a time bomb
        # as soon as the real calendar catches up with it.
        expires_at = (main.crm_time.today_jst() + timedelta(days=20)).strftime("%Y-%m-%d 00:00:00")
        with main.closing(main.connect()) as db:
            db.executescript(f"""
              DELETE FROM licenses;
              DELETE FROM tenants;
              DELETE FROM notification_state;
              INSERT INTO tenants (tenant_id, name, slug, status, environment, plan_code, fetched_at)
                VALUES (12, 'みなと商事', 'minato', 'active', 'production', 'pro', '2026-11-01');
              INSERT INTO licenses (license_id, tenant_id, label, state, active, max_devices, active_sessions,
                                    expires_at, revoked_at, created_at, fetched_at)
                VALUES (1041, 12, '本社 5台', 'expiring', 1, 5, 3, '{expires_at}', '', '2026-04-02', '2026-11-01');
            """)
            db.commit()
        os.environ["CRM_ALERT_SLACK_WEBHOOK"] = "https://hooks.slack.test/services/T/B/X"
        os.environ.pop("CRM_ALERT_EMAIL_TO", None)
        os.environ["CRM_EXPIRY_WARN_DAYS"] = "30"
        os.environ["CRM_ALERT_MIN_INTERVAL_HOURS"] = "24"

    def tearDown(self):
        for name in ("CRM_ALERT_SLACK_WEBHOOK", "CRM_ALERT_EMAIL_TO", "CRM_SMTP_HOST", "CRM_SMTP_FROM",
                     "CRM_EXPIRY_WARN_DAYS", "CRM_ALERT_MIN_INTERVAL_HOURS", "CRM_SMTP_PORT", "CRM_SMTP_TLS"):
            os.environ.pop(name, None)

    def _connection(self):
        return main.connect()

    def test_collect_separates_expiring_from_expired(self):
        with main.closing(self._connection()) as db:
            items = notify.collect(db, 30)
        self.assertEqual([row["license_id"] for row in items["expiring"]], [1041])
        self.assertEqual(items["expired"], [])

    def test_threshold_controls_collection(self):
        with main.closing(self._connection()) as db:
            self.assertEqual(notify.collect(db, 5)["expiring"], [])
            self.assertEqual(len(notify.collect(db, 60)["expiring"]), 1)

    def test_message_contains_tenant_and_remaining_days(self):
        with main.closing(self._connection()) as db:
            items = notify.collect(db, 30)
        subject, text = notify.compose(items)
        self.assertIn("期限間近 1件", subject)
        self.assertIn("みなと商事", text)
        self.assertIn("#1041", text)

    def test_slack_alert_is_sent_and_recorded(self):
        with mock.patch.object(notify, "send_slack") as slack, main.closing(self._connection()) as db:
            result = notify.notify_expiring(db)
            state = notify.status(db)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["sent"], {"slack": True})
        slack.assert_called_once()
        self.assertTrue(state["last_sent_at"])

    def test_identical_alert_is_throttled(self):
        with mock.patch.object(notify, "send_slack") as slack, main.closing(self._connection()) as db:
            notify.notify_expiring(db)
            second = notify.notify_expiring(db)
        self.assertEqual(slack.call_count, 1)
        self.assertEqual(second["skipped"], "throttled")

    def test_changed_licence_set_alerts_again(self):
        with mock.patch.object(notify, "send_slack") as slack, main.closing(self._connection()) as db:
            notify.notify_expiring(db)
            db.execute("UPDATE licenses SET expires_at='2026-12-10 00:00:00' WHERE license_id=1041")
            db.commit()
            notify.notify_expiring(db)
        self.assertEqual(slack.call_count, 2)

    def test_force_bypasses_throttle(self):
        with mock.patch.object(notify, "send_slack") as slack, main.closing(self._connection()) as db:
            notify.notify_expiring(db)
            notify.notify_expiring(db, force=True)
        self.assertEqual(slack.call_count, 2)

    def test_no_channels_is_skipped(self):
        os.environ.pop("CRM_ALERT_SLACK_WEBHOOK")
        with main.closing(self._connection()) as db:
            result = notify.notify_expiring(db)
        self.assertEqual(result["skipped"], "no_channels")

    def test_slack_failure_is_reported_without_state(self):
        with mock.patch.object(notify, "send_slack", side_effect=notify.NotifyError("boom")), \
                main.closing(self._connection()) as db:
            result = notify.notify_expiring(db)
            state = notify.status(db)
        self.assertFalse(result["ok"])
        self.assertIn("boom", result["errors"][0])
        self.assertEqual(state["last_sent_at"], "")

    def test_email_channel_requires_smtp_host(self):
        os.environ["CRM_ALERT_EMAIL_TO"] = "ops@example.jp"
        os.environ["CRM_SMTP_HOST"] = "smtp.example.jp"
        config = notify.settings()
        self.assertTrue(notify.channels(config)["email"])
        self.assertEqual(notify.channels(config), {"slack": True, "email": True})

    def test_email_body_and_recipients(self):
        config = {"email_to": ["a@example.jp", "b@example.jp"], "smtp_from": "crm@example.jp",
                  "smtp_user": "", "smtp_password": "", "smtp_host": "smtp.example.jp",
                  "smtp_port": 587, "smtp_tls": False}
        with mock.patch.object(notify.smtplib, "SMTP") as smtp:
            instance = smtp.return_value.__enter__.return_value
            notify.send_email(config, "件名", "本文")
        instance.starttls.assert_called_once()
        message = instance.send_message.call_args[0][0]
        self.assertEqual(message["To"], "a@example.jp, b@example.jp")
        self.assertEqual(message["Subject"], "件名")

    def test_email_failure_is_wrapped(self):
        config = {"email_to": ["a@example.jp"], "smtp_from": "crm@example.jp", "smtp_user": "",
                  "smtp_password": "", "smtp_host": "smtp.example.jp", "smtp_port": 587, "smtp_tls": False}
        with mock.patch.object(notify.smtplib, "SMTP", side_effect=OSError("refused")):
            with self.assertRaises(notify.NotifyError):
                notify.send_email(config, "件名", "本文")

    def test_async_does_not_start_without_channels(self):
        os.environ.pop("CRM_ALERT_SLACK_WEBHOOK")
        self.assertFalse(notify.notify_async(main.connect))


class NotifyEndpointTests(unittest.TestCase):
    def setUp(self):
        main.initialize()
        # Keep the fixture expiry ahead of every threshold used below
        # (5/30/60 days): a fixed calendar date turns into a time bomb
        # as soon as the real calendar catches up with it.
        expires_at = (main.crm_time.today_jst() + timedelta(days=20)).strftime("%Y-%m-%d 00:00:00")
        with main.closing(main.connect()) as db:
            db.executescript(f"""
              DELETE FROM licenses;
              DELETE FROM tenants;
              DELETE FROM notification_state;
              INSERT INTO tenants (tenant_id, name, slug, status, environment, plan_code, fetched_at)
                VALUES (12, 'みなと商事', 'minato', 'active', 'production', 'pro', '2026-11-01');
              INSERT INTO licenses (license_id, tenant_id, label, state, active, max_devices, active_sessions,
                                    expires_at, revoked_at, created_at, fetched_at)
                VALUES (1041, 12, '本社 5台', 'expiring', 1, 5, 3, '{expires_at}', '', '2026-04-02', '2026-11-01');
            """)
            db.commit()
        os.environ["CRM_ALERT_SLACK_WEBHOOK"] = "https://hooks.slack.test/services/T/B/X"

    def tearDown(self):
        os.environ.pop("CRM_ALERT_SLACK_WEBHOOK", None)

    def _request(self):
        return _Request()

    def test_status_reports_configuration(self):
        status = main.notifications(self._request())
        self.assertTrue(status["configured"]["slack"])
        self.assertEqual(status["counts"]["expiring"], 1)

    def test_test_endpoint_sends_now(self):
        with mock.patch.object(notify, "send_slack") as slack:
            result = main.notifications_test(self._request())
        self.assertTrue(result["ok"])
        slack.assert_called_once()

    def test_test_endpoint_without_channels_is_rejected(self):
        os.environ.pop("CRM_ALERT_SLACK_WEBHOOK")
        with self.assertRaises(main.HTTPException) as ctx:
            main.notifications_test(self._request())
        self.assertEqual(ctx.exception.status_code, 400)

    def test_test_endpoint_requires_csrf(self):
        request = self._request()
        request.headers["x-csrf-token"] = "wrong"
        with self.assertRaises(main.HTTPException) as ctx:
            main.notifications_test(request)
        self.assertEqual(ctx.exception.status_code, 403)


class JstBoundaryTests(unittest.TestCase):
    """The warning window follows the operator's calendar, not the UTC one."""

    def setUp(self):
        main.initialize()
        with main.closing(main.connect()) as db:
            db.execute("DELETE FROM licenses")
            db.execute("DELETE FROM tenants")
            db.execute("INSERT INTO tenants (tenant_id, name, slug, status, environment, plan_code, fetched_at) "
                       "VALUES (12, 'みなと商事', 'minato', 'active', 'production', 'pro', '2026-11-01')")
            db.commit()
        self.today = main.crm_time.today_jst()

    def _seed(self, license_id, stamp):
        with main.closing(main.connect()) as db:
            db.execute("INSERT INTO licenses (license_id, tenant_id, label, state, active, max_devices, "
                       "active_sessions, expires_at, revoked_at, created_at, fetched_at) "
                       "VALUES (?,12,'境界',? ,1,1,0,?,'','2026-01-01','2026-11-01')",
                       (license_id, 'expiring', stamp))
            db.commit()

    def _collect(self, warn_days=30):
        with main.closing(main.connect()) as db:
            return notify.collect(db, warn_days)

    def test_utc_evening_that_is_already_tomorrow_in_jst(self):
        # 20:00Z on the horizon day is the next day in JST, so it falls outside.
        inside = f"{(self.today + timedelta(days=29)).isoformat()} 20:00:00"
        outside = f"{(self.today + timedelta(days=30)).isoformat()} 20:00:00"
        self._seed(3001, inside)
        self._seed(3002, outside)
        ids = [row["license_id"] for row in self._collect()["expiring"]]
        self.assertIn(3001, ids)
        self.assertNotIn(3002, ids)

    def test_last_evening_before_today_is_still_expiring(self):
        # 20:00Z yesterday is 05:00 JST today: not expired yet.
        self._seed(3003, f"{(self.today - timedelta(days=1)).isoformat()} 20:00:00")
        items = self._collect()
        self.assertEqual([row["license_id"] for row in items["expiring"]], [3003])
        self.assertEqual(items["expired"], [])

    def test_two_evenings_ago_is_expired(self):
        self._seed(3004, f"{(self.today - timedelta(days=2)).isoformat()} 20:00:00")
        items = self._collect()
        self.assertEqual([row["license_id"] for row in items["expired"]], [3004])

    def test_notice_prints_the_jst_date(self):
        stamp = f"{(self.today + timedelta(days=3)).isoformat()} 20:00:00"
        self._seed(3005, stamp)
        items = self._collect()
        subject, body = notify.compose(items)
        jst_date = (self.today + timedelta(days=4)).isoformat()
        self.assertIn(jst_date, body)
        self.assertIn("残り 4日", body)


class _Request:
    def __init__(self, csrf="csrf-token"):
        self.headers = {"x-csrf-token": csrf}
        self.cookies = {main.SESSION_COOKIE: main._sign({
            "sub": main.ADMIN_USER, "name": "管理者", "csrf": "csrf-token",
            "exp": int(main.time.time()) + 600})}
        self.client = type("Client", (), {"host": "127.0.0.1"})()


if __name__ == "__main__":
    unittest.main()
