"""Security regression tests for the administrator CRM.

Each test pins a finding from the audit: CSV formula injection, pre-login
information disclosure, cookie/header hardening, login throttling, and the
notification channel guards (Slack URL scheme, SMTP credentials over TLS).
"""
import json
import os
import pathlib
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if "main" not in sys.modules:
    import tempfile

    os.environ.setdefault("CRM_DATA", tempfile.mkdtemp(prefix="tuti-sec-test-"))
    os.environ.setdefault("CRM_SECRET", "unit-test-secret")
    os.environ.setdefault("CRM_PASSWORD", "test-password")
    os.environ.setdefault("CRM_SESSION_KEY", "test-session-key-" + "x" * 40)
    os.environ.setdefault("CRM_SECURE_COOKIES", "0")
sys.path.insert(0, str(ROOT))

import main  # noqa: E402
import notify  # noqa: E402


class CsvInjectionTest(unittest.TestCase):
    def test_formula_prefixes_are_neutralised(self):
        for payload in ("=cmd|' /C calc'!A0", "+1+1", "-2+3", "@SUM(A1)", "\t=1", "\r=1"):
            self.assertEqual("'" + payload, main._csv_cell(payload))

    def test_plain_values_untouched(self):
        self.assertEqual("みなと商事", main._csv_cell("みなと商事"))
        self.assertEqual("1041", main._csv_cell(1041))
        self.assertEqual("", main._csv_cell(None))

    def test_export_rows_are_sanitised(self):
        captured = {}

        def fake_stream(iterator, media_type, headers):
            captured["body"] = b"".join(iterator).decode("utf-8")
            return None

        original = main.StreamingResponse
        main.StreamingResponse = fake_stream
        try:
            main._csv_response([["=2+2", "ok"]], ["契約先", "=BAD"], "x.csv")
        finally:
            main.StreamingResponse = original
        self.assertIn("'=2+2", captured["body"])
        self.assertIn("'=BAD", captured["body"])


class PublicSurfaceTest(unittest.TestCase):
    def test_auth_info_does_not_leak_administrator_identity(self):
        info = main.auth_info()
        self.assertNotIn("user", info)
        self.assertEqual({"demo_mode"}, set(info))

    def test_int_value_tolerates_garbage(self):
        self.assertEqual(0, main._int_value("abc"))
        self.assertEqual(1200, main._int_value("1200"))
        self.assertEqual(98, main._int_value(98.9))
        self.assertEqual(0, main._int_value(None))


class DemoModeTest(unittest.TestCase):
    class _Request:
        def __init__(self, host):
            self.client = type("C", (), {"host": host})()
            self.url = type("U", (), {"scheme": "http"})()

    def setUp(self):
        self._demo = main.DEMO_MODE
        main.DEMO_MODE = True

    def tearDown(self):
        main.DEMO_MODE = self._demo

    def test_demo_password_is_refused_from_another_host(self):
        with self.assertRaises(main.HTTPException) as context:
            main.login(main.LoginIn(username=main.ADMIN_USER, password=main.PASSWORD), self._Request("192.0.2.44"))
        self.assertEqual(403, context.exception.status_code)

    def test_demo_password_still_works_on_loopback(self):
        response = main.login(main.LoginIn(username=main.ADMIN_USER, password=main.PASSWORD), self._Request("127.0.0.1"))
        self.assertEqual(200, response.status_code)


class CookieHardeningTest(unittest.TestCase):
    class _Request:
        def __init__(self, scheme):
            self.url = type("U", (), {"scheme": scheme})()

    def test_https_always_gets_a_secure_cookie(self):
        self.assertTrue(main._cookie_secure(self._Request("https")))

    def test_http_stays_usable_for_loopback_demo(self):
        self.assertFalse(main._cookie_secure(self._Request("http")))


class LoginThrottleTest(unittest.TestCase):
    def setUp(self):
        with main._LOGIN_LOCK:
            main._LOGIN_FAILURES.clear()

    def tearDown(self):
        with main._LOGIN_LOCK:
            main._LOGIN_FAILURES.clear()

    def test_attempts_are_capped(self):
        remote = "203.0.113.9"
        for _ in range(main.LOGIN_MAX_ATTEMPTS):
            self.assertTrue(main._login_allowed(remote))
            main._record_login_failure(remote)
        self.assertFalse(main._login_allowed(remote))

    def test_stale_entries_are_pruned(self):
        with main._LOGIN_LOCK:
            main._LOGIN_FAILURES["198.51.100.7"] = [time.time() - main.LOGIN_WINDOW_SECONDS - 5]
        self.assertTrue(main._login_allowed("198.51.100.7"))
        with main._LOGIN_LOCK:
            self.assertNotIn("198.51.100.7", main._LOGIN_FAILURES)

    def test_map_does_not_grow_without_bound(self):
        now = time.time()
        with main._LOGIN_LOCK:
            for index in range(main._LOGIN_MAX_KEYS + 10):
                main._LOGIN_FAILURES[f"10.0.0.{index}"] = [now - main.LOGIN_WINDOW_SECONDS - 1]
        self.assertTrue(main._login_allowed("10.0.0.1"))
        with main._LOGIN_LOCK:
            self.assertLessEqual(len(main._LOGIN_FAILURES), main._LOGIN_MAX_KEYS + 1)


class SlackWebhookTest(unittest.TestCase):
    def test_https_webhook_allowed(self):
        notify._validated_url("https://hooks.slack.com/services/T000/B000/xyz")

    def test_plain_http_rejected(self):
        with self.assertRaises(notify.NotifyError):
            notify._validated_url("http://hooks.slack.com/services/x")

    def test_credentials_in_url_rejected(self):
        with self.assertRaises(notify.NotifyError):
            notify._validated_url("https://user:pass@hooks.slack.com/services/x")

    def test_loopback_http_allowed_for_tests(self):
        notify._validated_url("http://127.0.0.1:8799/hook")

    def test_send_slack_blocks_bad_scheme_before_network(self):
        with self.assertRaises(notify.NotifyError):
            notify.send_slack("file:///etc/passwd", "x")


class SmtpSecurityTest(unittest.TestCase):
    def _config(self, **overrides):
        config = {
            "email_to": ["ops@example.com"],
            "smtp_host": "smtp.example.com",
            "smtp_port": 25,
            "smtp_user": "user",
            "smtp_password": "secret",
            "smtp_from": "crm@example.com",
            "smtp_tls": False,
        }
        config.update(overrides)
        return config

    def test_password_over_plaintext_is_refused(self):
        with self.assertRaises(notify.NotifyError) as context:
            notify.send_email(self._config(), "件名", "本文")
        self.assertIn("STARTTLS", str(context.exception))

    def test_anonymous_plaintext_is_allowed(self):
        # No credentials => nothing secret on the wire, so the connection is attempted.
        with self.assertRaises(notify.NotifyError) as context:
            notify.send_email(self._config(smtp_user="", smtp_password=""), "件名", "本文")
        self.assertIn("メール通知に失敗", str(context.exception))


if __name__ == "__main__":
    unittest.main()
