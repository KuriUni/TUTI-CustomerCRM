"""Tests for the administrator TUTI CRM (admin SSO + admin APIs)."""
import asyncio
import http.server
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
_DATA_OWNER = "main" not in sys.modules
_TEMP_DATA = tempfile.mkdtemp(prefix="tuti-admin-test-")
os.environ["CRM_DATA"] = _TEMP_DATA
os.environ["CRM_SECRET"] = "unit-test-secret"
os.environ["CRM_PASSWORD"] = "test-password"
os.environ["CRM_SESSION_KEY"] = "test-session-key-" + "x" * 40
os.environ["CRM_SECURE_COOKIES"] = "0"
os.environ.pop("TUTI_ADMIN_SESSION", None)
sys.path.insert(0, str(ROOT))

import admin_api  # noqa: E402
import admin_sso  # noqa: E402
import crm_time  # noqa: E402
import production_health  # noqa: E402
import stripe_state  # noqa: E402
import main  # noqa: E402
import secrets_store  # noqa: E402

DATA = str(main.DATA_DIR)
TOKEN = "test-admin-session-token-" + "t" * 40

TENANTS = [
    {"id": 12, "name": "みなと商事", "slug": "minato", "status": "active", "environment": "production", "plan_code": "pro"},
    {"id": 13, "name": "北陸システム", "slug": "kita", "status": "active", "environment": "production", "plan_code": "basic"},
]

LICENSES = [
    {"id": 1041, "tenant_id": 12, "label": "本社 5台", "active": True, "max_devices": 5, "active_sessions": 3,
     "expires_at": "2099-03-31 00:00:00", "revoked_at": None, "created_at": "2026-04-02 09:12:00"},
    {"id": 1042, "tenant_id": 12, "label": "大阪支社", "active": False, "max_devices": 3, "active_sessions": 0,
     "expires_at": None, "revoked_at": None, "created_at": "2026-05-18 14:40:00"},
    {"id": 2051, "tenant_id": 13, "label": "全社 20台", "active": True, "max_devices": 20, "active_sessions": 18,
     "expires_at": "2020-01-01 00:00:00", "revoked_at": None, "created_at": "2025-09-10 00:00:00"},
]

INVOICES = [
    {"id": 88, "account_tenant_id": 12, "invoice_number": "INV-2026-0011", "billing_period": "2026-11",
     "customer_name": "みなと商事", "status": "issued", "total_yen": 24800, "issue_date": "2026-11-01",
     "due_date": "2026-11-30", "stripe_status": "open", "stripe_label": "未払い",
     "stripe_failure": "", "stripe_updated_at": "2026-11-10 09:00:00"},
    {"id": 91, "account_tenant_id": 13, "invoice_number": "INV-2026-0014", "billing_period": "2026-11",
     "customer_name": "北陸システム", "status": "paid", "total_yen": 9800, "issue_date": "2026-11-01",
     "due_date": "2026-11-30", "stripe_status": "completed", "stripe_label": "決済済み",
     "stripe_failure": "", "stripe_updated_at": "2026-11-05 12:00:00"},
]

PAYMENTS = {
    # Stripe completed the payment but the invoice is still open: stuck webhook.
    88: [{"id": 501, "status": "completed", "label": "決済済み", "mode": "test", "amount_yen": 24800,
          "failure_code": "", "created_at": "2026-11-10 08:00:00", "updated_at": "2026-11-10 09:00:00"},
         {"id": 500, "status": "failed", "label": "失敗", "mode": "test", "amount_yen": 24800,
          "failure_code": "card_declined", "created_at": "2026-11-09 08:00:00", "updated_at": "2026-11-09 08:05:00"}],
    91: [{"id": 610, "status": "completed", "label": "決済済み", "mode": "live", "amount_yen": 9800,
          "failure_code": "", "created_at": "2026-11-05 11:00:00", "updated_at": "2026-11-05 12:00:00"}],
}


class _Handler(http.server.BaseHTTPRequestHandler):
    requests: list = []
    unauthorized = False

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        type(self).requests.append({"path": self.path, "payload": payload,
                                    "token": self.headers.get("X-HA-Session", "")})
        if type(self).unauthorized:
            body = {"success": False, "error": "invalid_admin_session", "message": "セッションが無効です"}
            self._send(401, body)
            return
        action = payload.get("action")
        if self.path.endswith("admin_api.php"):
            if action == "list_tenants":
                self._send(200, {"success": True, "tenants": TENANTS, "page": 1, "limit": 100, "has_next": False})
            elif action == "list_licenses":
                self._send(200, {"success": True, "licenses": LICENSES, "page": 1, "limit": 100, "has_next": False})
            else:
                self._send(400, {"success": False, "error": "unknown_action"})
            return
        if self.path.endswith("api-billing-admin.php"):
            if action in ("list", None):
                self._send(200, {"ok": True, "invoices": INVOICES, "page": 1, "limit": 100, "has_next": False,
                                 "summary": {"total": 2, "draft": 0, "issued": 1, "paid": 1, "void": 0,
                                             "paid_total_yen": "9800.000", "stripe_pending": 1,
                                             "stripe_failed_events": 2}})
            elif action == "tenants":
                self._send(200, {"ok": True, "tenants": TENANTS})
            elif action == "get":
                self._send(200, {"ok": True, "invoice": INVOICES[0]})
            elif action == "payment_status":
                invoice_id = int(payload.get("invoice_id") or 0)
                invoice = next((row for row in INVOICES if row["id"] == invoice_id), None)
                if invoice is None:
                    self._send(404, {"ok": False, "error": "invoice_not_found"})
                else:
                    self._send(200, {"ok": True, "invoice": invoice, "payments": PAYMENTS.get(invoice_id, []),
                                     "stripe_configured": True})
            else:
                self._send(400, {"ok": False, "error": "unknown_action"})
            return
        self._send(404, {"ok": False, "error": "not_found"})

    def _send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


def _stream_bytes(response) -> bytes:
    """Collect a StreamingResponse body for assertions."""
    iterator = response.body_iterator
    if hasattr(iterator, "__aiter__"):
        async def collect():
            return b"".join([chunk async for chunk in iterator])
        return asyncio.run(collect())
    return b"".join(iterator)


class _Request:
    def __init__(self, csrf="csrf-token"):
        self.headers = {"x-csrf-token": csrf}
        self.cookies = {main.SESSION_COOKIE: main._sign({
            "sub": main.ADMIN_USER, "name": "管理者", "csrf": "csrf-token",
            "exp": int(main.time.time()) + 600})}
        self.client = type("Client", (), {"host": "127.0.0.1"})()


class BaseUrlTests(unittest.TestCase):
    def test_admin_base_requires_https(self):
        self.assertEqual(admin_api.base_url("https://2415.jp/"), "https://2415.jp")
        with self.assertRaises(ValueError):
            admin_api.base_url("http://2415.jp")
        with self.assertRaises(ValueError):
            admin_api.base_url("https://user:pass@2415.jp")

    def test_sso_url_matches_desktop_flow(self):
        url = admin_api.sso_url("https://2415.jp", "http://127.0.0.1:51000/callback", "a" * 64)
        self.assertIn("admin_sso_start=1", url)
        self.assertIn("return_app=desktop", url)
        self.assertIn("desktop_redirect=http%3A%2F%2F127.0.0.1%3A51000%2Fcallback", url)
        self.assertIn("desktop_state=" + "a" * 64, url)
        with self.assertRaises(ValueError):
            admin_api.sso_url("https://2415.jp", "http://evil.example/callback", "a" * 64)


class SecretStoreTests(unittest.TestCase):
    def test_token_round_trip(self):
        key = secrets_store.load_data_key(pathlib.Path(DATA))
        blob = secrets_store.encrypt(key, TOKEN)
        self.assertNotIn(TOKEN, blob)
        self.assertEqual(secrets_store.decrypt(key, blob), TOKEN)
        with self.assertRaises(secrets_store.SecretError):
            secrets_store.decrypt(b"\x00" * 32, blob)


class AdminSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = "https://2415.jp"
        main.initialize()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if _DATA_OWNER:
            shutil.rmtree(DATA, ignore_errors=True)

    def setUp(self):
        _Handler.requests = []
        _Handler.unauthorized = False
        os.environ["TUTI_ADMIN_SESSION"] = TOKEN
        os.environ["TUTI_ADMIN_BASE"] = "https://2415.jp"
        with main.closing(main.connect()) as db:
            for table in ("tenants", "licenses", "invoices", "cancellations", "tenant_notes",
                          "sync_state", "sync_digest", "admin_auth"):
                db.execute(f"DELETE FROM {table}")
            db.commit()
        original = admin_api._post
        self.addCleanup(setattr, admin_api, "_post", original)

        def fake_post(base, path, token, payload):
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.server.server_port}{path}",
                data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "X-HA-Session": token})
            try:
                with urllib.request.urlopen(request) as response:
                    return json.loads(response.read().decode())
            except urllib.error.HTTPError as error:
                raise admin_api._error_for_http(error, str(payload.get("action") or "")) from error
        admin_api._post = fake_post

    def tearDown(self):
        os.environ.pop("TUTI_ADMIN_SESSION", None)
        os.environ.pop("TUTI_ADMIN_BASE", None)

    def test_sync_uses_admin_session_and_billing_api(self):
        result = main.sync(_Request())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["counts"], {"tenants": 2, "licenses": 3, "invoices": 2})
        paths = [call["path"] for call in _Handler.requests]
        self.assertEqual(paths.count("/license/admin_api.php"), 2)
        self.assertEqual(paths.count("/license/ha/api-billing-admin.php"), 1)
        self.assertTrue(all(call["token"] == TOKEN for call in _Handler.requests))
        actions = [call["payload"].get("action") for call in _Handler.requests]
        self.assertIn("list_tenants", actions)
        self.assertIn("list_licenses", actions)
        self.assertIn("list", actions)

    def test_license_states_are_derived(self):
        main.sync(_Request())
        with main.closing(main.connect()) as db:
            states = {row[0]: row[1] for row in db.execute("SELECT license_id, state FROM licenses").fetchall()}
        self.assertEqual(states[1041], "active")
        self.assertEqual(states[1042], "paused")
        self.assertEqual(states[2051], "expired")

    def test_license_states_follow_the_configured_warning_window(self):
        today = crm_time.today_jst()
        within = {"active": True, "expires_at": f"{(today + timedelta(days=45)).isoformat()} 00:00:00"}
        outside = {"active": True, "expires_at": f"{(today + timedelta(days=75)).isoformat()} 00:00:00"}
        with unittest.mock.patch.dict(os.environ, {"CRM_EXPIRY_WARN_DAYS": "60"}):
            self.assertEqual(main._license_state(within), "expiring")
            self.assertEqual(main._license_state(outside), "active")
            self.assertEqual(main.licenses(_Request())["warn_days"], 60)
            self.assertEqual(main.dashboard(_Request())["warn_days"], 60)
        with unittest.mock.patch.dict(os.environ, {"CRM_EXPIRY_WARN_DAYS": "30"}):
            self.assertEqual(main._license_state(within), "active")
        # An expiry "today" is already expiring; it is not expired yet.
        self.assertEqual(main._license_state(
            {"active": True, "expires_at": f"{today.isoformat()} 00:00:00"}), "expiring")

    def test_dashboard_and_tenant_rollups(self):
        main.sync(_Request())
        data = main.dashboard(_Request())
        self.assertEqual(data["kpis"]["tenants"], 2)
        self.assertEqual(data["kpis"]["licenses"], 3)
        self.assertEqual(data["kpis"]["active_licenses"], 1)
        self.assertEqual(data["kpis"]["expired_licenses"], 1)
        self.assertEqual(data["kpis"]["unpaid_count"], 1)
        self.assertEqual(data["kpis"]["unpaid_amount"], 24800)
        detail = main.tenant_detail(12, _Request())
        self.assertEqual(detail["tenant"]["name"], "みなと商事")
        self.assertEqual(detail["summary"]["licenses"], 2)
        self.assertEqual(len(detail["invoices"]), 1)

    def test_filters_and_pagination(self):
        main.sync(_Request())
        self.assertEqual(len(main.licenses(_Request())["items"]), 3)
        self.assertEqual([row["license_id"] for row in main.licenses(_Request(), state="paused")["items"]], [1042])
        self.assertEqual(len(main.licenses(_Request(), tenant_id=13)["items"]), 1)
        self.assertEqual([row["license_id"] for row in main.licenses(_Request(), q="大阪")["items"]], [1042])
        issued = main.invoices(_Request(), status="issued")["items"]
        self.assertEqual([row["invoice_number"] for row in issued], ["INV-2026-0011"])
        first = main.invoices(_Request(), limit=1)["items"]
        self.assertEqual(len(first), 1)
        self.assertEqual(main.invoices(_Request(), limit=1)["total"], 2)
        self.assertEqual([row["invoice_number"] for row in main.invoices(_Request(), tenant_id=13)["items"]],
                         ["INV-2026-0014"])

    def test_overdue_invoices_are_filtered_and_summarised(self):
        main.sync(_Request())
        yesterday = (crm_time.today_jst() - timedelta(days=1)).isoformat()
        tomorrow = (crm_time.today_jst() + timedelta(days=1)).isoformat()
        with main.closing(main.connect()) as db:
            db.execute("UPDATE invoices SET due_date=? WHERE invoice_id=88", (yesterday,))
            db.execute("UPDATE invoices SET due_date=? WHERE invoice_id=91", (tomorrow,))
            db.commit()

        overdue = main.invoices(_Request(), overdue=1)
        self.assertEqual([row["invoice_number"] for row in overdue["items"]], ["INV-2026-0011"])
        self.assertTrue(overdue["overdue"])
        self.assertEqual(overdue["summary"]["overdue"], 1)
        self.assertEqual(overdue["summary"]["overdue_total"], 24800)
        self.assertFalse(main.invoices(_Request())["overdue"])
        # A paid invoice never becomes overdue even when its due date has passed.
        self.assertEqual([row["invoice_number"] for row in main.invoices(_Request(), overdue=1)["items"]],
                         ["INV-2026-0011"])

        kpis = main.dashboard(_Request())["kpis"]
        self.assertEqual(kpis["overdue_count"], 1)
        self.assertEqual(kpis["overdue_amount"], 24800)
        detail = main.tenant_detail(12, _Request())
        self.assertEqual(detail["summary"]["overdue_count"], 1)
        self.assertEqual(detail["summary"]["overdue_amount"], 24800)

        exported = main.export_invoices(_Request(), overdue=1)
        body = _stream_bytes(exported).decode("utf-8")
        self.assertIn("INV-2026-0011", body)
        self.assertNotIn("INV-2026-0014", body)
        self.assertIn("-overdue", urllib.parse.unquote(exported.headers["content-disposition"]))

    def test_cancellations_can_be_planned_completed_and_withdrawn(self):
        main.sync(_Request())
        with self.assertRaises(main.HTTPException) as invalid_date:
            main.create_cancellation(
                main.CancellationIn(tenant_id=12, effective_date="2026-13-01"), _Request())
        self.assertEqual(invalid_date.exception.status_code, 422)
        today = crm_time.today_jst()
        created = main.create_cancellation(
            main.CancellationIn(tenant_id=12, effective_date=today.isoformat(),
                                reason="更新を見送り", note="担当者に確認済み"), _Request())
        cancel_id = created["item"]["id"]
        self.assertEqual(created["item"]["status"], "scheduled")
        self.assertEqual(created["item"]["tenant_name"], "みなと商事")
        self.assertEqual(created["item"]["created_by"], "管理者")

        listing = main.cancellations(_Request())
        self.assertEqual(listing["summary"]["scheduled"], 1)
        self.assertEqual(listing["items"][0]["effective_date"], today.isoformat())
        filtered = main.cancellations(_Request(), status="done")
        self.assertEqual(filtered["items"], [])
        self.assertEqual(filtered["summary"]["scheduled"], 1)
        with self.assertRaises(main.HTTPException) as duplicate:
            main.create_cancellation(
                main.CancellationIn(tenant_id=12, effective_date=today.isoformat()), _Request())
        self.assertEqual(duplicate.exception.status_code, 409)

        detail = main.tenant_detail(12, _Request())
        self.assertEqual(detail["open_cancellation"]["id"], cancel_id)
        rows = {row["tenant_id"]: row for row in main.tenants(_Request())["items"]}
        self.assertEqual(rows[12]["cancel_date"], today.isoformat())
        self.assertEqual(main.dashboard(_Request())["cancellations"]["scheduled"], 1)
        self.assertEqual(main.dashboard(_Request())["cancellations"]["next"], today.isoformat())

        done = main.update_cancellation(cancel_id, main.CancellationStatusIn(status="done"), _Request())
        self.assertEqual(done["item"]["status"], "done")
        self.assertEqual(main.cancellations(_Request())["summary"]["done_this_month"], 1)
        self.assertEqual(main.tenant_detail(12, _Request())["open_cancellation"], None)

        past = (today - timedelta(days=1)).isoformat()
        second = main.create_cancellation(
            main.CancellationIn(tenant_id=12, effective_date=past, reason="解約撤回の確認"), _Request())
        self.assertTrue(main.cancellations(_Request(), tenant_id=12)["items"][0]["due"])
        main.update_cancellation(second["item"]["id"], main.CancellationStatusIn(status="withdrawn"), _Request())
        self.assertEqual(main.cancellations(_Request(), status="withdrawn")["summary"]["withdrawn"], 1)
        main.delete_cancellation(second["item"]["id"], _Request())
        self.assertEqual(main.cancellations(_Request(), status="withdrawn")["items"], [])
        with self.assertRaises(main.HTTPException) as missing:
            main.delete_cancellation(second["item"]["id"], _Request())
        self.assertEqual(missing.exception.status_code, 404)

    def test_notes_are_scoped_to_the_tenant(self):
        main.sync(_Request())
        note = main.add_tenant_note(12, main.NoteIn(body="  電話で利用状況を確認  "), _Request())
        self.assertEqual(note["item"]["body"], "電話で利用状況を確認")
        self.assertEqual(note["item"]["created_by"], "管理者")
        self.assertEqual([row["body"] for row in main.tenant_detail(12, _Request())["notes"]],
                         ["電話で利用状況を確認"])
        self.assertEqual(main.tenant_detail(13, _Request())["notes"], [])
        with self.assertRaises(main.HTTPException) as blank:
            main.add_tenant_note(12, main.NoteIn(body="   "), _Request())
        self.assertEqual(blank.exception.status_code, 422)
        with self.assertRaises(main.HTTPException) as missing:
            main.add_tenant_note(999, main.NoteIn(body="unknown tenant"), _Request())
        self.assertEqual(missing.exception.status_code, 404)
        with self.assertRaises(main.HTTPException) as wrong_tenant:
            main.delete_tenant_note(13, note["item"]["id"], _Request())
        self.assertEqual(wrong_tenant.exception.status_code, 404)
        self.assertEqual(len(main.tenant_detail(12, _Request())["notes"]), 1)
        main.delete_tenant_note(12, note["item"]["id"], _Request())
        self.assertEqual(main.tenant_detail(12, _Request())["notes"], [])

    def test_expired_admin_session_is_reported(self):
        _Handler.unauthorized = True
        result = main.sync(_Request())
        self.assertFalse(result["ok"])
        self.assertTrue(result["expired"])
        self.assertIn("tenants", result["errors"])
        with main.closing(main.connect()) as db:
            state = main._sync_state(db)
        self.assertTrue(state["tenants"]["error"])

    def test_write_endpoints_require_csrf(self):
        with self.assertRaises(main.HTTPException) as ctx:
            main.sync(_Request(csrf="wrong"))
        self.assertEqual(ctx.exception.status_code, 403)
        with self.assertRaises(main.HTTPException) as cancel:
            main.create_cancellation(
                main.CancellationIn(tenant_id=12, effective_date=crm_time.today_jst().isoformat()),
                _Request(csrf="wrong"))
        self.assertEqual(cancel.exception.status_code, 403)
        with self.assertRaises(main.HTTPException) as note:
            main.add_tenant_note(12, main.NoteIn(body="csrf"), _Request(csrf="wrong"))
        self.assertEqual(note.exception.status_code, 403)

    def test_session_is_required(self):
        class Anonymous:
            headers: dict = {}
            cookies: dict = {}
            client = type("Client", (), {"host": "127.0.0.1"})()
        for endpoint in (main.dashboard, main.tenants, main.connection):
            with self.assertRaises(main.HTTPException) as ctx:
                endpoint(Anonymous())
            self.assertEqual(ctx.exception.status_code, 401)

    def test_connection_reports_env_session(self):
        data = main.connection(_Request())
        self.assertTrue(data["connected"])
        self.assertEqual(data["source"], "environment")

    def test_sync_requires_connection(self):
        os.environ.pop("TUTI_ADMIN_SESSION")
        with main.closing(main.connect()) as db:
            db.execute("DELETE FROM admin_auth")
            db.commit()
        with self.assertRaises(main.HTTPException) as ctx:
            main.sync(_Request())
        self.assertEqual(ctx.exception.status_code, 409)

    def test_exports_are_csv(self):
        main.sync(_Request())
        self.assertIn("text/csv", main.export_licenses(_Request()).media_type)
        self.assertIn("text/csv", main.export_invoices(_Request()).media_type)
        filtered = main.export_licenses(_Request(), state="expired")
        self.assertEqual(filtered.headers["content-disposition"].count("%E6%9C%9F%E9%99%90%E5%88%87%E3%82%8C"), 1)

    def test_dashboard_lists_expiring_and_expired_licenses(self):
        main.sync(_Request())
        data = main.dashboard(_Request())
        attention = data["attention"]
        self.assertEqual({row["state"] for row in attention}, {"expired"})
        self.assertEqual(attention[0]["tenant_name"], "北陸システム")
        self.assertEqual(data["kpis"]["expired_licenses"], 1)

    def test_tenant_monthly_billing_rollup(self):
        main.sync(_Request())
        detail = main.tenant_detail(12, _Request())
        self.assertEqual(detail["monthly"][0]["billing_period"], "2026-11")
        self.assertEqual(detail["monthly"][0]["unpaid"], 24800)
        self.assertEqual(detail["monthly"][0]["count"], 1)

    def test_sync_digest_reports_new_and_changed_rows(self):
        baseline = main.sync(_Request())
        # First sync: everything is new (2 tenants + 3 licences + 2 invoices).
        self.assertEqual(baseline["changes"]["changed"], 7)
        self.assertEqual(baseline["changes"]["scopes"]["licenses"]["counts"]["added"], 3)
        self.assertEqual(main.sync(_Request())["changes"]["changed"], 0)

        extra = dict(LICENSES[0], id=3099, label="新規拠点", expires_at="2027-01-31 00:00:00")
        paid = dict(INVOICES[0], status="paid")
        module = sys.modules[__name__]
        with unittest.mock.patch.object(module, "LICENSES", LICENSES + [extra]),                 unittest.mock.patch.object(module, "INVOICES", [paid] + INVOICES[1:]):
            result = main.sync(_Request())

        licenses = result["changes"]["scopes"]["licenses"]
        self.assertEqual(licenses["counts"], {"added": 1, "removed": 0, "changed": 0})
        self.assertEqual(licenses["added"][0]["label"], "新規拠点")
        self.assertEqual(licenses["added"][0]["tenant"], "みなと商事")
        invoices = result["changes"]["scopes"]["invoices"]
        self.assertEqual(invoices["counts"]["changed"], 1)
        self.assertTrue(invoices["changed"][0]["after"].startswith("paid/"))
        self.assertEqual(main.dashboard(_Request())["digest"]["changed"], result["changes"]["changed"])

    def test_search_returns_grouped_results(self):
        main.sync(_Request())
        tenant_hit = main.search(_Request(), q="みなと")
        self.assertEqual([row["name"] for row in tenant_hit["tenants"]], ["みなと商事"])
        self.assertEqual({row["tenant_name"] for row in tenant_hit["licenses"]}, {"みなと商事"})
        self.assertEqual([row["invoice_number"] for row in tenant_hit["invoices"]], ["INV-2026-0011"])

        by_id = main.search(_Request(), q="1042")
        self.assertEqual(by_id["licenses"][0]["license_id"], 1042)
        by_number = main.search(_Request(), q="INV-2026-0014")
        self.assertEqual(by_number["invoices"][0]["customer_name"], "北陸システム")

    def test_search_needs_two_characters_and_caps_the_limit(self):
        main.sync(_Request())
        for short in ("", "a", "み"):
            self.assertEqual(main.search(_Request(), q=short)["tenants"], [])
        capped = main.search(_Request(), q="みな", limit=999)
        self.assertLessEqual(len(capped["licenses"]), 10)
        self.assertIn("licenses", capped["more"])

    def test_tenant_sort_options_are_allowlisted(self):
        main.sync(_Request())
        by_licenses = main.tenants(_Request(), sort="licenses")
        self.assertEqual(by_licenses["sort"], "licenses")
        self.assertEqual(by_licenses["items"][0]["tenant_id"], 12)
        injected = main.tenants(_Request(), sort="name; DROP TABLE tenants")
        self.assertEqual(injected["sort"], "")
        self.assertEqual(len(injected["items"]), 2)
        self.assertEqual(main.tenants(_Request(), sort="unpaid")["items"][0]["tenant_id"], 12)

    def test_new_sort_keys_are_allowlisted(self):
        main.sync(_Request())
        ids = [row["license_id"] for row in main.licenses(_Request(), sort="id_asc")["items"]]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(main.licenses(_Request(), sort="id_asc")["sort"], "id_asc")
        self.assertEqual(main.invoices(_Request(), sort="amount_asc")["items"][0]["total_yen"], 9800)
        self.assertEqual(main.invoices(_Request(), sort="amount_desc")["items"][0]["total_yen"], 24800)
        self.assertEqual(main.invoices(_Request(), sort="; DELETE")["sort"], "")

    def test_sort_orders_expiring_first_and_unknown_sorts_are_ignored(self):
        main.sync(_Request())
        ascending = main.licenses(_Request(), sort="expires_asc")["items"]
        self.assertEqual([row["license_id"] for row in ascending], [2051, 1041, 1042])
        key = main.licenses(_Request(), sort="not-a-sort")
        self.assertEqual(key["sort"], "")
        self.assertEqual(len(key["items"]), 3)
        due = main.invoices(_Request(), sort="due_asc")["items"]
        self.assertEqual(len(due), 2)
        amounts = main.invoices(_Request(), sort="amount_desc")["items"]
        self.assertEqual([row["total_yen"] for row in amounts], [24800, 9800])

    def test_csv_exports_accept_tenant_and_status_filters(self):
        main.sync(_Request())
        scoped = main.export_licenses(_Request(), tenant_id=13)
        body = _stream_bytes(scoped).decode("utf-8")
        self.assertIn("北陸システム", body)
        self.assertNotIn("みなと商事", body)
        self.assertIn("tenant13", urllib.parse.unquote(scoped.headers["content-disposition"]))
        paid = main.export_invoices(_Request(), status="paid")
        paid_body = _stream_bytes(paid).decode("utf-8")
        self.assertIn("INV-2026-0014", paid_body)
        self.assertNotIn("INV-2026-0011", paid_body)

    def test_license_csv_honours_the_search_query(self):
        main.sync(_Request())
        scoped = main.export_licenses(_Request(), q="大阪")
        body = _stream_bytes(scoped).decode("utf-8")
        self.assertIn("大阪支社", body)
        self.assertNotIn("本社 5台", body)
        self.assertNotIn("全社 20台", body)
        combined = main.export_licenses(_Request(), q="大阪", tenant_id=13)
        self.assertEqual(_stream_bytes(combined).decode("utf-8").count("\n"), 1)


class TimeStampStorageTests(unittest.TestCase):
    """Storage is UTC with an explicit Z; the browser converts to JST."""

    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        main.initialize()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Handler.requests = []
        _Handler.unauthorized = False
        os.environ["TUTI_ADMIN_SESSION"] = TOKEN
        os.environ["TUTI_ADMIN_BASE"] = "https://2415.jp"
        with main.closing(main.connect()) as db:
            for table in ("tenants", "licenses", "invoices", "sync_state", "sync_digest", "notification_state"):
                db.execute(f"DELETE FROM {table}")
            db.commit()
        original = admin_api._post
        self.addCleanup(setattr, admin_api, "_post", original)

        def fake_post(base, path, token, payload):
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.server.server_port}{path}",
                data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "X-HA-Session": token})
            try:
                with urllib.request.urlopen(request) as response:
                    return json.loads(response.read().decode())
            except urllib.error.HTTPError as error:
                raise admin_api._error_for_http(error, str(payload.get("action") or "")) from error
        admin_api._post = fake_post

    def tearDown(self):
        os.environ.pop("TUTI_ADMIN_SESSION", None)
        os.environ.pop("TUTI_ADMIN_BASE", None)

    def test_now_is_utc(self):
        stamp = main._now()
        self.assertTrue(stamp.endswith("Z"), stamp)
        self.assertIsNotNone(main.crm_time.parse(stamp))

    def test_sync_writes_utc_stamps(self):
        main.sync(_Request())
        main.sync(_Request())          # the second sync produces a digest
        with main.closing(main.connect()) as db:
            fetched = [row[0] for row in db.execute(
                "SELECT fetched_at FROM tenants UNION ALL SELECT fetched_at FROM licenses "
                "UNION ALL SELECT fetched_at FROM invoices UNION ALL SELECT fetched_at FROM sync_state").fetchall()]
            digest = main._load_digest(db)
        self.assertTrue(fetched)
        for stamp in fetched:
            self.assertTrue(str(stamp).endswith("Z"), f"not UTC: {stamp}")
        self.assertTrue(digest["at"].endswith("Z"), digest["at"])
        self.assertFalse(digest["previous_at"] and not digest["previous_at"].endswith("Z"), digest["previous_at"])

    def test_legacy_rows_are_converted_once(self):
        legacy = "2026-11-16T00:07:00"
        with main.closing(main.connect()) as db:
            db.execute("INSERT INTO notification_state(id,last_sent_at,last_fingerprint,last_result) "
                       "VALUES(1,?,'fp','ok') ON CONFLICT(id) DO UPDATE SET last_sent_at=excluded.last_sent_at",
                       (legacy,))
            db.execute("DELETE FROM schema_meta WHERE key='timestamps_utc'")
            converted_count = main._migrate_local_timestamps(db)
            first = db.execute("SELECT last_sent_at FROM notification_state WHERE id=1").fetchone()[0]
            again = main._migrate_local_timestamps(db)
            second = db.execute("SELECT last_sent_at FROM notification_state WHERE id=1").fetchone()[0]
            flag = db.execute("SELECT value FROM schema_meta WHERE key='timestamps_utc'").fetchone()[0]
            db.commit()
        self.assertGreaterEqual(converted_count, 1)
        self.assertEqual(first, second, "migration must be idempotent")
        self.assertEqual(first, main.crm_time.legacy_local_to_utc(legacy))
        self.assertTrue(first.endswith("Z"), first)
        self.assertEqual(again, 0)
        self.assertTrue(flag.endswith("Z"))

    def test_migration_keeps_utc_rows_untouched(self):
        stamp = "2026-11-16T00:07:00Z"
        with main.closing(main.connect()) as db:
            db.execute("INSERT INTO notification_state(id,last_sent_at,last_fingerprint,last_result) "
                       "VALUES(1,?,'fp','ok') ON CONFLICT(id) DO UPDATE SET last_sent_at=excluded.last_sent_at",
                       (stamp,))
            db.execute("DELETE FROM schema_meta WHERE key='timestamps_utc'")
            main._migrate_local_timestamps(db)
            value = db.execute("SELECT last_sent_at FROM notification_state WHERE id=1").fetchone()[0]
            db.commit()
        self.assertEqual(value, stamp)

    @staticmethod
    def _csv_text(response) -> str:
        async def collect():
            return [chunk async for chunk in response.body_iterator]
        chunks = asyncio.run(collect())
        return "".join(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk) for chunk in chunks)

    def test_invoice_csv_carries_stripe_state(self):
        main.sync(_Request())
        text = self._csv_text(main.export_invoices(_Request()))
        header = text.lstrip("﻿").splitlines()[0]
        for column in ("決済状態", "決済失敗理由", "決済更新 (JST)", "支払期限"):
            self.assertIn(column, header)
        self.assertIn("未払い", text)
        self.assertIn("決済済み", text)

    def test_invoice_csv_honours_the_stripe_filter(self):
        main.sync(_Request())
        text = self._csv_text(main.export_invoices(_Request(), stripe="open"))
        self.assertIn("INV-2026-0011", text)
        self.assertNotIn("INV-2026-0014", text)


class StripeStateTests(unittest.TestCase):
    """The CRM reads Stripe state but never pays, refunds or reconciles."""

    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        main.initialize()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Handler.requests = []
        _Handler.unauthorized = False
        os.environ["TUTI_ADMIN_SESSION"] = TOKEN
        os.environ["TUTI_ADMIN_BASE"] = "https://2415.jp"
        with main.closing(main.connect()) as db:
            for table in ("tenants", "licenses", "invoices", "sync_state", "admin_auth",
                          "invoice_payments", "stripe_meta"):
                db.execute(f"DELETE FROM {table}")
            db.commit()
        original = admin_api._post
        self.addCleanup(setattr, admin_api, "_post", original)

        def fake_post(base, path, token, payload):
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.server.server_port}{path}",
                data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "X-HA-Session": token})
            try:
                with urllib.request.urlopen(request) as response:
                    return json.loads(response.read().decode())
            except urllib.error.HTTPError as error:
                raise admin_api._error_for_http(error, str(payload.get("action") or "")) from error
        admin_api._post = fake_post
        main.sync(_Request())
        with main.closing(main.connect()) as db:
            stripe_state.set_meta(db, "configured", "1")
            db.commit()

    def test_sync_stores_stripe_columns_and_counters(self):
        with main.closing(main.connect()) as db:
            rows = {row["invoice_id"]: dict(row) for row in db.execute(
                "SELECT invoice_id, stripe_status, stripe_updated_at FROM invoices").fetchall()}
            pending = stripe_state.get_meta(db, "stripe_pending")
            failed = stripe_state.get_meta(db, "stripe_failed_events")
        self.assertEqual(rows[88]["stripe_status"], "open")
        self.assertEqual(rows[91]["stripe_status"], "completed")
        self.assertTrue(rows[88]["stripe_updated_at"])
        self.assertEqual((pending, failed), ("1", "2"))

    def test_dashboard_reports_stripe_rollup(self):
        data = main.dashboard(_Request())
        stripe = data["stripe"]
        self.assertTrue(stripe["configured"])
        self.assertEqual(stripe["counts"]["open"], 1)
        self.assertEqual(stripe["counts"]["completed"], 1)
        self.assertEqual(stripe["tracked"], 2)
        self.assertEqual(stripe["success_rate"], 50)
        self.assertEqual(stripe["failed_events"], 2)
        self.assertIn(stripe["pending"][0]["invoice_number"], ("INV-2026-0011", "INV-2026-0014"))

    def test_invoice_list_filters_by_stripe_state(self):
        open_rows = main.invoices(_Request(), stripe="open")["items"]
        self.assertEqual([row["invoice_number"] for row in open_rows], ["INV-2026-0011"])
        completed = main.invoices(_Request(), stripe="completed")["items"]
        self.assertEqual([row["invoice_number"] for row in completed], ["INV-2026-0014"])
        self.assertEqual(main.invoices(_Request(), stripe="bogus")["stripe"], "")
        self.assertEqual(len(main.invoices(_Request(), stripe="bogus")["items"]), 2)

    def test_payment_history_is_read_from_the_billing_api(self):
        _Handler.requests.clear()
        data = main.invoice_payments(88, _Request(), refresh=1)
        self.assertEqual(len(data["payments"]), 2)
        self.assertEqual(data["payments"][0]["status"], "completed")
        self.assertEqual(data["payments"][0]["label"], "決済済み")
        self.assertEqual(data["payments"][1]["failure_label"], "カードが拒否されました")
        self.assertTrue(data["dashboard_url"].startswith("https://dashboard.stripe.com/test/payments?search="))
        self.assertIn("INV-2026-0011", urllib.parse.unquote(data["dashboard_url"]))
        actions = [call["payload"].get("action") for call in _Handler.requests]
        self.assertEqual(actions, ["payment_status"])

    def test_refresh_never_calls_a_mutating_action(self):
        _Handler.requests.clear()
        result = main.stripe_refresh(_Request(), limit=5)
        self.assertTrue(result["ok"])
        # only invoices that are still open need a Stripe check
        self.assertEqual(result["checked"], 1)
        actions = [call["payload"].get("action") for call in _Handler.requests]
        self.assertEqual(set(actions), {"payment_status"})
        for forbidden in ("reconcile", "mark_paid", "issue", "void", "save_draft"):
            self.assertNotIn(forbidden, actions)

    def test_stuck_webhook_is_reported(self):
        with main.closing(main.connect()) as db:
            result = stripe_state.refresh_invoice(db, main._client(db), 88)
            db.commit()
        self.assertEqual(result["mismatch"], "paid_elsewhere")
        stripe = main.dashboard(_Request())["stripe"]
        self.assertEqual(stripe["stuck"][0]["invoice_id"], 88)
        self.assertEqual(stripe["stuck"][0]["kind"], "paid_elsewhere")

    def test_refresh_is_capped_and_requires_csrf(self):
        with self.assertRaises(main.HTTPException) as ctx:
            main.stripe_refresh(_Request(csrf="wrong"))
        self.assertEqual(ctx.exception.status_code, 403)
        _Handler.requests.clear()
        main.stripe_refresh(_Request(), limit=500)
        self.assertLessEqual(len(_Handler.requests), 20)

    def test_refresh_needs_csrf_for_live_reads(self):
        with self.assertRaises(main.HTTPException) as ctx:
            main.invoice_payments(88, _Request(csrf="wrong"), refresh=1)
        self.assertEqual(ctx.exception.status_code, 403)
        # reading the cache stays available without CSRF
        self.assertTrue(main.invoice_payments(88, _Request())["invoice"]["invoice_number"])

    def test_unknown_invoice_is_404(self):
        with self.assertRaises(main.HTTPException) as ctx:
            main.invoice_payments(99999, _Request())
        self.assertEqual(ctx.exception.status_code, 404)

    def test_dashboard_url_cannot_leave_stripe(self):
        url = stripe_state.dashboard_url("INV-1", "live", "")
        self.assertTrue(url.startswith("https://dashboard.stripe.com/payments?search="))
        hostile = stripe_state.dashboard_url("https://evil.example/x", "", "https://evil.example")
        self.assertTrue(hostile.startswith("https://dashboard.stripe.com"))
        self.assertNotIn("evil.example/", hostile.replace("search=https%3A%2F%2Fevil.example", ""))

    def test_failure_codes_have_japanese_labels(self):
        self.assertEqual(stripe_state.failure_label("card_declined"), "カードが拒否されました")
        self.assertEqual(stripe_state.failure_label("something_new"), "決済に失敗しました")
        self.assertEqual(stripe_state.failure_label(""), "")


class ProductionHealthTests(unittest.TestCase):
    def tearDown(self):
        production_health.reset_cache()
        os.environ.pop("CRM_PRODUCTION_NODES", None)

    def test_default_nodes_are_https_and_allowlisted(self):
        nodes = production_health.nodes()
        self.assertTrue(nodes)
        self.assertTrue(all(node.startswith("https://") for node in nodes))
        self.assertEqual(production_health.nodes(), nodes)

    def test_insecure_or_malformed_nodes_are_dropped(self):
        os.environ["CRM_PRODUCTION_NODES"] = ("http://evil.example,https://ok.example/license,"
                                              "javascript:alert(1),https://ok.example/license,"
                                              "https://user:pw@bad.example")
        self.assertEqual(production_health.nodes(), ["https://ok.example/license"])

    def test_probe_reports_unhealthy_without_leaking_body(self):
        class Response:
            status = 200

            def read(self, _limit=0):
                return b'{"ok":false,"probe":"ready"}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Opener:
            def open(self, request, timeout=0):
                self.url = request.full_url
                return Response()

        opener = Opener()
        with unittest.mock.patch.object(production_health, "_OPENER", opener):
            result = production_health._probe("https://2415.jp/license")
        self.assertEqual(opener.url, "https://2415.jp/license/ha/health.php")
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], 200)
        self.assertEqual(set(result), {"name", "url", "ok", "status", "latency_ms", "detail"})

    def test_probe_maps_transport_failures(self):
        class Opener:
            def open(self, request, timeout=0):
                raise urllib.error.URLError("boom")

        with unittest.mock.patch.object(production_health, "_OPENER", Opener()):
            result = production_health._probe("https://2415.jp/license")
        self.assertFalse(result["ok"])
        self.assertEqual(result["detail"], "no response")

    def test_snapshot_is_cached_and_force_refreshes(self):
        calls = []

        def fake_probe(base):
            calls.append(base)
            return {"name": base, "url": base, "ok": True, "status": 200, "latency_ms": 1, "detail": ""}

        with unittest.mock.patch.object(production_health, "_probe", fake_probe):
            first = production_health.snapshot()
            second = production_health.snapshot()
            forced = production_health.snapshot(force=True)
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertFalse(forced["cached"])
        self.assertTrue(first["all_ok"])
        self.assertEqual(len(calls), len(production_health.nodes()) * 2)

    def test_endpoint_never_uses_request_supplied_urls(self):
        import inspect
        source = inspect.getsource(main.production_status)
        self.assertNotIn("url", source.replace("production_health", ""))
        self.assertNotIn("base_url", source)

    def test_endpoint_reports_nodes_and_requires_login(self):
        def fake_probe(base):
            return {"name": base, "url": base + "/ha/health.php", "ok": True, "status": 200,
                    "latency_ms": 12, "detail": ""}

        class Anonymous:
            headers: dict = {}
            cookies: dict = {}
            client = type("Client", (), {"host": "127.0.0.1"})()
        with unittest.mock.patch.object(production_health, "_probe", fake_probe):
            production_health.reset_cache()
            payload = main.production_status(_Request())
            self.assertTrue(payload["all_ok"])
            self.assertTrue(payload["nodes"])
            with self.assertRaises(main.HTTPException) as ctx:
                main.production_status(Anonymous())
        self.assertEqual(ctx.exception.status_code, 401)


class SsoLoopbackTests(unittest.TestCase):
    def test_loopback_page_and_state_validation(self):
        flow = admin_sso.start("https://2415.jp")
        self.addCleanup(admin_sso.cancel, flow["state"])
        redirect = urllib.parse.parse_qs(urllib.parse.urlparse(flow["url"]).query)["desktop_redirect"][0]
        port = urllib.parse.urlparse(redirect).port
        self.assertTrue(49152 <= port <= 65535)
        self.assertEqual(redirect, f"http://127.0.0.1:{port}/callback")
        with urllib.request.urlopen(redirect, timeout=5) as response:
            body = response.read().decode()
        self.assertIn("SSO応答をアプリへ返しています", body)
        self.assertIn("Content-Security-Policy", str(response.headers))
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/complete",
            data=json.dumps({"session": "x" * 60, "state": "b" * 64}).encode(),
            method="POST",
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 403)
        self.assertEqual(admin_sso.poll(flow["state"])["status"], "error")

    def test_complete_flow_returns_token_once(self):
        flow = admin_sso.start("https://2415.jp")
        redirect = urllib.parse.parse_qs(urllib.parse.urlparse(flow["url"]).query)["desktop_redirect"][0]
        port = urllib.parse.urlparse(redirect).port
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/complete",
            data=json.dumps({"session": "s" * 80, "state": flow["state"]}).encode(),
            method="POST",
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
        result = admin_sso.poll(flow["state"])
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["token"], "s" * 80)
        self.assertEqual(admin_sso.poll(flow["state"])["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
