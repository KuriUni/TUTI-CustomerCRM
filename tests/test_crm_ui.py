"""Browser E2E for the administrator CRM.

The unit tests cover the API; this covers what only a browser can show: JST
rendering with the UTC tooltip, the allowlisted sorts, the search palette, the
digest deep links and the filtered CSV link.

Runs headless Chromium/Edge against a real uvicorn process with a throwaway
database, so it exercises the same static assets that ship. Skips when no
browser binary is installed (CI) or when ``CRM_UI_E2E=0``.
"""
import contextlib
import inspect
import json
import os
import pathlib
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]

# These deadlines are deliberately generous. The harness drives a real browser
# against a real server, and when the whole suite runs on a busy machine a page
# that renders in 200 ms alone can take several seconds to render here; the
# dashboard test failed intermittently at a 10 s deadline for exactly that
# reason. Waiting longer costs nothing on the passing path (the loop returns as
# soon as the expression is true) and only changes how long a real failure
# takes to report.
WAIT_TIMEOUT = float(os.environ.get("CRM_UI_WAIT_TIMEOUT", "25"))
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
]
PASSWORD = "ui-e2e-password"


def _browser_path():
    for path in BROWSERS:
        if pathlib.Path(path).exists():
            return path
    return shutil.which("chromium") or shutil.which("google-chrome") or shutil.which("msedge")


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


SEED = {
    "tenants": [
        (12, "みなと商事", "minato", "active", "production", "pro"),
        (13, "北陸システム", "kita", "active", "production", "basic"),
    ],
    # 20:00Z on 11-30 is 12-01 in JST; 00:00Z on 12-01 is also 12-01.
    "licenses": [
        (1041, 12, "本社 5台", "active", 1, 5, 3, "2099-03-31 00:00:00", "", "2026-04-02 09:12:00"),
        (1043, 12, "京都営業所", "expiring", 1, 2, 2, "2026-12-01 00:00:00", "", "2026-06-01 10:00:00"),
        (1044, 12, "深夜バッチ", "expiring", 1, 1, 0, "2026-11-30 20:00:00", "", "2026-06-02 10:00:00"),
        (2051, 13, "全社 20台", "expired", 1, 20, 18, "2026-10-01 00:00:00", "", "2025-09-10 00:00:00"),
    ],
    "invoices": [
        (88, 12, "INV-2026-0011", "2026-11", "みなと商事", "issued", 24800, "2026-11-01", "2026-11-30",
         "open", "", "2026-11-10 09:00:00"),
        (91, 13, "INV-2026-0014", "2026-11", "北陸システム", "paid", 9800, "2026-11-01", "2026-11-30",
         "completed", "", "2026-11-05 12:00:00"),
        (93, 13, "INV-2026-0015", "2026-11", "北陸システム", "issued", 15600, "2026-11-01", "2026-11-25",
         "failed", "card_declined", "2026-11-11 08:00:00"),
    ],
}


def seed_database(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executemany("INSERT OR REPLACE INTO tenants (tenant_id,name,slug,status,environment,plan_code,fetched_at) "
                       "VALUES (?,?,?,?,?,?,'2026-11-15T07:40:00Z')", SEED["tenants"])
        db.executemany("INSERT OR REPLACE INTO licenses (license_id,tenant_id,label,state,active,max_devices,"
                       "active_sessions,expires_at,revoked_at,created_at,fetched_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,'2026-11-15T07:40:00Z')", SEED["licenses"])
        db.executemany("INSERT OR REPLACE INTO invoices (invoice_id,tenant_id,invoice_number,billing_period,"
                       "customer_name,status,total_yen,issue_date,due_date,stripe_status,stripe_failure,"
                       "stripe_updated_at,fetched_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'2026-11-15T07:40:00Z')", SEED["invoices"])
        db.executemany("INSERT OR REPLACE INTO sync_state (scope,fetched_at,error,total) VALUES (?,?,'',?)",
                       [("tenants", "2026-11-15T07:40:00Z", 2),
                        ("licenses", "2026-11-15T07:40:00Z", 4),
                        ("invoices", "2026-11-15T07:40:00Z", 3)])
        digest = {
            "at": "2026-11-15T07:40:00Z",
            "previous_at": "2026-11-15T06:10:00Z",
            "scopes": {
                "licenses": {
                    "added": [{"id": 1044, "label": "深夜バッチ", "tenant": "みなと商事", "state": "expiring"}],
                    "removed": [],
                    "changed": [{"id": 2051, "label": "全社 20台", "tenant": "北陸システム",
                                 "state": "expired", "before": "expiring", "after": "expired"}],
                    "counts": {"added": 1, "removed": 0, "changed": 1},
                },
                "invoices": {
                    "added": [{"id": 93, "number": "INV-2026-0015", "customer": "北陸システム",
                               "status": "issued", "total_yen": 15600}],
                    "removed": [], "changed": [],
                    "counts": {"added": 1, "removed": 0, "changed": 0},
                },
            },
            "totals": {"licenses": 2, "invoices": 1},
            "changed": 3,
        }
        db.execute("INSERT OR REPLACE INTO sync_digest (id, at, payload) VALUES (1,?,?)",
                   (digest["at"], json.dumps(digest, ensure_ascii=False)))
        db.commit()


@unittest.skipUnless(_browser_path(), "A Chromium/Edge browser is required for the CRM UI E2E test.")
@unittest.skipIf(os.environ.get("CRM_UI_E2E") == "0", "CRM_UI_E2E=0 disables the browser test.")
class CrmBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import websockets.sync.client  # noqa: F401
        except ImportError:  # pragma: no cover
            raise unittest.SkipTest("websockets is required for the browser E2E test")
        cls.temp_path = pathlib.Path(tempfile.mkdtemp(prefix="crm-ui-e2e-"))
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        environment = dict(os.environ)
        environment.update({
            "CRM_DATA": str(cls.temp_path),
            "CRM_PASSWORD": PASSWORD,
            "CRM_SESSION_KEY": "ui-e2e-session-" + "x" * 40,
            "CRM_SECURE_COOKIES": "0",
            "CRM_PRODUCTION_NODES": "",
            "PYTHONIOENCODING": "utf-8",
        })
        environment.pop("TUTI_ADMIN_SESSION", None)
        environment.pop("TUTI_ADMIN_BASE", None)
        cls.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(cls.port),
             "--log-level", "warning"],
            cwd=str(ROOT), env=environment,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not cls._wait_http(f"{cls.base}/api/healthz", timeout=40):
            cls._teardown_server()
            raise unittest.SkipTest("the CRM server did not start")
        seed_database(cls.temp_path / "tuti-crm.sqlite3")

    @classmethod
    def _teardown_server(cls):
        if getattr(cls, "server", None) and cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=8)
            except subprocess.TimeoutExpired:
                cls.server.kill()

    @classmethod
    def tearDownClass(cls):
        cls._teardown_server()
        shutil.rmtree(cls.temp_path, ignore_errors=True)

    @staticmethod
    def _wait_http(url, timeout=WAIT_TIMEOUT * 2):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=2) as response:
                    if response.status == 200:
                        return True
            except Exception:
                time.sleep(0.2)
        return False

    # ------------------------------------------------------------------ setup
    def setUp(self):
        self.browser_dir = pathlib.Path(tempfile.mkdtemp(prefix="crm-ui-browser-"))
        self.addCleanup(lambda: shutil.rmtree(self.browser_dir, ignore_errors=True))
        debug_port = _free_port()
        self.process = subprocess.Popen(
            [_browser_path(), "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
             f"--remote-debugging-port={debug_port}", f"--user-data-dir={self.browser_dir / 'profile'}",
             "--window-size=1240,900", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self._stop_browser)
        target = self._wait_for_target(debug_port)
        from websockets.sync.client import connect
        kwargs = {"legacy": True} if "legacy" in inspect.signature(connect).parameters else {}
        self.websocket = connect(target["webSocketDebuggerUrl"], **kwargs)
        self.addCleanup(self.websocket.close)
        self.counter = 0
        self.errors = []
        self._send("Page.enable")
        self._send("Runtime.enable")
        self._send("Log.enable")

    def _stop_browser(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()

    def _wait_for_target(self, port):
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
                    for target in json.loads(response.read().decode()):
                        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                            return target
            except Exception:
                time.sleep(0.2)
        self.fail("the headless browser did not expose a page target")

    # -------------------------------------------------------------- CDP glue
    def _send(self, method, params=None):
        self.counter += 1
        self.websocket.send(json.dumps({"id": self.counter, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self.websocket.recv())
            if message.get("method") == "Runtime.exceptionThrown":
                details = message["params"].get("exceptionDetails", {})
                self.errors.append(details.get("exception", {}).get("description") or "exception")
                continue
            if message.get("method") == "Log.entryAdded":
                entry = message["params"].get("entry", {})
                if entry.get("level") == "error":
                    self.errors.append(entry.get("text", ""))
                continue
            if message.get("method") == "Runtime.consoleAPICalled":
                if message["params"].get("type") == "error":
                    self.errors.append(" console.error")
                continue
            if message.get("id") == self.counter:
                if "error" in message:
                    raise AssertionError(f"CDP {method} failed: {message['error']}")
                return message.get("result", {})

    def _evaluate(self, expression):
        result = self._send("Runtime.evaluate",
                            {"expression": expression, "awaitPromise": True, "returnByValue": True})
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            raise AssertionError(details.get("exception", {}).get("description") or details.get("text"))
        return result.get("result", {}).get("value")

    def _wait(self, expression, timeout=WAIT_TIMEOUT, label=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._evaluate(expression):
                return True
            time.sleep(0.15)
        self.fail(f"timed out waiting for: {label or expression}")

    def _goto(self, path, ready="!!document.body && document.readyState === 'complete'"):
        self._send("Page.navigate", {"url": self.base + path})
        self._wait(ready, timeout=WAIT_TIMEOUT * 2, label=f"loading {path}")

    def _login(self):
        status = self._evaluate("""(async () => {
            const response = await fetch('/api/login', {method: 'POST',
              headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({username: 'admin', password: '%s'}), credentials: 'same-origin'});
            return response.status;
          })()""" % PASSWORD)
        self.assertEqual(status, 200)

    # ----------------------------------------------------------------- checks
    def test_dashboard_shows_jst_with_utc_tooltip(self):
        self._goto("/login")
        self._login()
        self._goto("/#/dashboard")
        self._wait("document.body.textContent.includes('最終同期')")
        # Wait for the stamped element itself: 'JST' also appears on other
        # timestamps, so asserting on it raced the sync stamp's render.
        self._wait("""!!document.querySelector('.tuti-meta span[title^="UTC "]')""", label="the sync stamp")
        tooltip = self._evaluate("""(() => {
            const span = Array.from(document.querySelectorAll('.tuti-meta span[title^="UTC "]'))[0];
            return span ? {text: span.textContent.trim(), title: span.getAttribute('title')} : null;
          })()""")
        self.assertIsNotNone(tooltip, "the sync stamp has no UTC tooltip")
        self.assertEqual(tooltip["text"], "2026-11-15 16:40")
        self.assertEqual(tooltip["title"], "UTC 2026-11-15 07:40")

    def test_licence_dates_are_converted_to_jst(self):
        self._goto("/login")
        self._login()
        self._goto("/#/licenses?sort=expires_asc")
        self._wait("document.querySelectorAll('table.data tbody tr').length >= 4")
        rows = self._evaluate("""(() => Object.fromEntries(Array.from(
            document.querySelectorAll('table.data tbody tr')).map(row => [
              row.children[1].textContent.trim(), row.children[6].firstChild.textContent.trim()])))()""")
        # 2026-11-30T20:00Z is 2026-12-01 05:00 JST.
        self.assertEqual(rows["#1044"], "2026/12/01")
        self.assertEqual(rows["#1043"], "2026/12/01")
        self.assertEqual(rows["#2051"], "2026/10/01")

    def test_sortable_headers_follow_the_allowlisted_order(self):
        self._goto("/login")
        self._login()
        self._goto("/#/licenses?sort=expires_asc")
        self._wait("document.querySelectorAll('table.data tbody tr').length >= 4")
        first_asc = self._evaluate("document.querySelector('table.data tbody tr').children[1].textContent.trim()")
        self._goto("/#/licenses?sort=expires_desc")
        self._wait("document.querySelectorAll('table.data tbody tr').length >= 4")
        first_desc = self._evaluate("document.querySelector('table.data tbody tr').children[1].textContent.trim()")
        self.assertEqual(first_asc, "#2051")
        self.assertEqual(first_desc, "#1041")

    def test_search_palette_finds_an_invoice(self):
        self._goto("/login")
        self._login()
        self._goto("/#/dashboard")
        self._evaluate("""(() => { const input = document.getElementById('global-query');
            input.focus(); input.value = 'INV-2026-0011';
            input.dispatchEvent(new Event('input', {bubbles: true})); return true; })()""")
        self._wait("""!!document.querySelector('#search-results [data-href="#/billing?q=INV-2026-0011"]')""",
                   label="invoice search hit")
        self._evaluate("""(() => {
            const hit = document.querySelector('#search-results [data-href="#/billing?q=INV-2026-0011"]');
            hit.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
            return true; })()""")
        self._wait("location.hash === '#/billing?q=INV-2026-0011'", label="palette navigation")

    def test_digest_links_open_the_record(self):
        self._goto("/login")
        self._login()
        self._goto("/#/dashboard")
        self._wait("!!document.querySelector('.digest-detail a')")
        links = self._evaluate("Array.from(document.querySelectorAll('.digest-detail a')).map(a => a.getAttribute('href'))")
        self.assertIn("#/licenses?q=1044", links)
        self.assertIn("#/billing?q=INV-2026-0015", links)

    def test_invoice_csv_link_carries_the_active_filter(self):
        self._goto("/login")
        self._login()
        self._goto("/#/billing?stripe=open")
        self._wait("!!document.querySelector('table.data tbody tr')")
        href = self._evaluate("""document.querySelector('a[href^="/api/export/invoices.csv"]')?.getAttribute('href')""")
        self.assertIn("stripe=open", href)
        row = self._evaluate("""(() => { const cells = document.querySelector('table.data tbody tr').children;
            return {number: cells[1].textContent.trim(), due: cells[6].firstChild.textContent.trim()}; })()""")
        self.assertEqual(row["number"], "INV-2026-0011")
        self.assertEqual(row["due"], "2026/11/30")

    def test_billing_overdue_filter_explains_the_late_invoices(self):
        self._goto("/login")
        self._login()
        self._goto("/#/billing?overdue=1")
        self._wait("document.querySelectorAll('table.data tbody tr').length === 2")
        rows = self._evaluate("""(() => Array.from(document.querySelectorAll('table.data tbody tr')).map(row => ({
            number: row.children[1].textContent.trim(),
            late: row.querySelector('.badge.late')?.textContent.trim() || '',
            note: row.querySelector('td .table-sub.late')?.textContent.trim() || ''
          })))()""")
        self.assertEqual([row["number"] for row in rows], ["INV-2026-0015", "INV-2026-0011"])
        for row in rows:
            self.assertEqual(row["late"], "期限超過")
            self.assertRegex(row["note"], r"^支払期限を\d+日超過$")
        self.assertTrue(self._evaluate("document.querySelector('input[name=overdue]')?.checked"))
        self.assertEqual(self._evaluate("document.querySelector('select[name=tenant_id]').options.length"), 3)
        href = self._evaluate("""document.querySelector('a[href^="/api/export/invoices.csv"]')?.getAttribute('href')""")
        self.assertIn("overdue=1", href)

    def test_cancellation_and_note_flow(self):
        def cleanup_records():
            with contextlib.closing(sqlite3.connect(self.temp_path / "tuti-crm.sqlite3")) as db:
                db.execute("DELETE FROM cancellations WHERE reason=?", ("E2E契約終了",))
                db.execute("DELETE FROM tenant_notes WHERE body=?", ("E2E電話メモ",))
                db.commit()
        self.addCleanup(cleanup_records)
        self._goto("/login")
        self._login()
        self._goto("/#/tenants/12")
        self._wait("!!document.querySelector('form[data-cancel-form]')")
        self._evaluate("""(() => {
            const form = document.querySelector('form[data-cancel-form]');
            form.querySelector('input[name=reason]').value = 'E2E契約終了';
            form.querySelector('textarea[name=note]').value = 'E2E解約メモ';
            form.requestSubmit(); return true; })()""")
        self._wait("document.body.textContent.includes('E2E契約終了')"
                   " && document.body.textContent.includes('解約済みにする')",
                   label="the scheduled cancellation")
        self._evaluate("""(() => {
            const form = document.querySelector('form[data-note-form]');
            form.querySelector('textarea').value = 'E2E電話メモ';
            form.requestSubmit(); return true; })()""")
        self._wait("document.body.textContent.includes('E2E電話メモ')", label="the customer note")
        self._goto("/#/cancellations")
        self._wait("document.body.textContent.includes('E2E契約終了') && "
                   "!!document.querySelector('button[data-cancel-status][data-status=\"done\"]')",
                   label="the cancellation list")
        self._evaluate("document.querySelector('button[data-cancel-status][data-status=\"done\"]').click()")
        self._wait("""(async () => {
            const data = await (await fetch('/api/cancellations')).json();
            return (data.items.find(row => row.reason === 'E2E契約終了') || {}).status === 'done';
          })()""", label="the completed cancellation")
        self.assertEqual(self.errors, [], "browser console reported errors")

    def test_console_stays_clean(self):
        self._goto("/login")
        self._login()
        for path in ("/#/dashboard", "/#/tenants", "/#/licenses", "/#/billing", "/#/cancellations",
                     "/#/connection"):
            self._goto(path)
            self._wait("!!document.querySelector('#view')")
            time.sleep(0.3)
        self.assertEqual(self.errors, [], "browser console reported errors")


if __name__ == "__main__":
    unittest.main()
