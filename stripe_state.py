"""Stripe payment state for the administrator CRM.

The CRM stays read-only: it reads the payment state that the billing admin API
already computes (``action=list`` / ``action=payment_status``) and never issues
refunds, marks invoices paid or creates checkout sessions. What it adds is the
operator view that used to require digging through the admin center:

* which invoices have a payment attempt in flight, failed or expired;
* the failure reason in Japanese, per attempt;
* cases where Stripe says "paid" but the invoice is still open (a stuck
  webhook), and the reverse;
* a deep link to the matching Stripe dashboard search.

Everything is cached locally so the CRM keeps working while TUTI is unreachable.
"""

from __future__ import annotations

import time
import urllib.parse

import crm_time

STATUS_LABELS = {
    "creating": "作成中",
    "open": "未払い",
    "completed": "決済済み",
    "failed": "失敗",
    "expired": "期限切れ",
    "skipped": "対象外",
}
STATUS_RANK = {"completed": "rank-S", "open": "rank-B", "creating": "rank-B",
               "failed": "rank-C", "expired": "rank-C", "skipped": "rank-C"}
ACTIVE_STATUSES = ("creating", "open")
PAYMENT_AGE_SECONDS = 120

FAILURE_LABELS = {
    "card_declined": "カードが拒否されました",
    "insufficient_funds": "残高不足",
    "expired_card": "カードの有効期限切れ",
    "incorrect_cvc": "セキュリティコードが不一致",
    "incorrect_number": "カード番号が不正",
    "processing_error": "処理エラー（再試行してください）",
    "authentication_required": "3Dセキュア認証が必要",
    "authentication_failure": "3Dセキュア認証に失敗",
    "card_not_supported": "このカードは利用できません",
    "currency_not_supported": "この通貨は利用できません",
    "duplicate_transaction": "二重決済の疑い",
    "fraudulent": "不正利用の疑いでブロック",
    "lost_card": "カードが利用停止されています",
    "stolen_card": "カードが利用停止されています",
    "pickup_card": "このカードは利用できません",
    "withdrawal_count_limit_exceeded": "利用限度額を超過",
    "checkout_session_expired": "決済ページの有効期限切れ",
    "payment_intent_canceled": "決済がキャンセルされました",
}
GENERIC_FAILURE = "決済に失敗しました"

DASHBOARD_BASE = "https://dashboard.stripe.com"
DASHBOARD_HOST = "dashboard.stripe.com"

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoice_payments (
  invoice_id INTEGER NOT NULL,
  payment_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT '',
  mode TEXT NOT NULL DEFAULT '',
  amount_yen INTEGER NOT NULL DEFAULT 0,
  failure_code TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT '',
  checked_at TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (invoice_id, payment_id)
);
CREATE TABLE IF NOT EXISTS stripe_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
"""

INVOICE_COLUMNS = (
    ("stripe_status", "TEXT NOT NULL DEFAULT ''"),
    ("stripe_failure", "TEXT NOT NULL DEFAULT ''"),
    ("stripe_updated_at", "TEXT NOT NULL DEFAULT ''"),
)


def ensure_schema(db) -> None:
    """Add the Stripe columns to an existing cache without losing data."""
    db.executescript(SCHEMA)
    existing = {row[1] for row in db.execute("PRAGMA table_info(invoices)").fetchall()}
    for name, definition in INVOICE_COLUMNS:
        if name not in existing:
            db.execute(f"ALTER TABLE invoices ADD COLUMN {name} {definition}")
    db.execute("CREATE INDEX IF NOT EXISTS invoices_stripe_idx ON invoices(stripe_status)")
    db.commit()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def label(status: str) -> str:
    return STATUS_LABELS.get(status or "", status or "—")


def rank(status: str) -> str:
    return STATUS_RANK.get(status or "", "rank-C")


def failure_label(code: str) -> str:
    if not code:
        return ""
    return FAILURE_LABELS.get(code, GENERIC_FAILURE)


def int_value(value, default: int = 0) -> int:
    try:
        return int(float(str(value).strip() or default))
    except (TypeError, ValueError):
        return default


def normalise_payment(raw: dict) -> dict:
    """Shape one payment row from the billing admin API (no URLs are kept)."""
    return {
        "payment_id": int_value(raw.get("id")),
        "status": str(raw.get("status") or ""),
        "mode": str(raw.get("mode") or ""),
        "amount_yen": int_value(raw.get("amount_yen")),
        "failure_code": str(raw.get("failure_code") or ""),
        "created_at": str(raw.get("created_at") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
    }


def store_payments(db, invoice_id: int, payments: list) -> None:
    now = _now()
    db.execute("DELETE FROM invoice_payments WHERE invoice_id=?", (int(invoice_id),))
    for raw in payments or []:
        row = normalise_payment(raw if isinstance(raw, dict) else {})
        if row["payment_id"] <= 0:
            continue
        db.execute(
            "INSERT OR REPLACE INTO invoice_payments "
            "(invoice_id,payment_id,status,mode,amount_yen,failure_code,created_at,updated_at,checked_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (int(invoice_id), row["payment_id"], row["status"], row["mode"], row["amount_yen"],
             row["failure_code"], row["created_at"], row["updated_at"], now))


def load_payments(db, invoice_id: int) -> list:
    rows = db.execute(
        "SELECT * FROM invoice_payments WHERE invoice_id=? "
        "ORDER BY datetime(COALESCE(NULLIF(updated_at,''), created_at)) DESC, payment_id DESC",
        (int(invoice_id),)).fetchall()
    return [dict(row) for row in rows]


def payments_checked_at(db, invoice_id: int) -> str:
    row = db.execute("SELECT MAX(checked_at) AS at FROM invoice_payments WHERE invoice_id=?",
                     (int(invoice_id),)).fetchone()
    return str((row or {})["at"] or "") if row else ""


def set_meta(db, key: str, value) -> None:
    db.execute("INSERT INTO stripe_meta (key, value, updated_at) VALUES (?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
               (str(key), str(value), _now()))


def get_meta(db, key: str, default: str = "") -> str:
    row = db.execute("SELECT value FROM stripe_meta WHERE key=?", (str(key),)).fetchone()
    return str(row["value"]) if row else default


def remember_list_summary(db, summary: dict | None) -> None:
    """Keep the Stripe counters the billing list already returns."""
    if not isinstance(summary, dict):
        return
    for key in ("stripe_pending", "stripe_failed_events"):
        if key in summary:
            set_meta(db, key, int_value(summary.get(key)))
    if summary:
        set_meta(db, "summary_at", _now())


# ---------------------------------------------------------------------------
# Mismatch detection
# ---------------------------------------------------------------------------
def mismatch(invoice_row: dict, payments: list) -> str:
    """Describe a disagreement between the invoice status and Stripe.

    ``paid_elsewhere`` means Stripe completed the payment but the invoice is
    still open (a webhook that never landed). ``unpaid_elsewhere`` is the
    reverse: the invoice is marked paid while the latest attempt did not
    complete.
    """
    status = str(invoice_row.get("status") or "")
    latest = (payments or [{}])[0]
    stripe_status = str(latest.get("status") or "")
    if not stripe_status:
        return ""
    if status == "issued" and stripe_status == "completed":
        return "paid_elsewhere"
    if status == "paid" and stripe_status in ("open", "failed", "expired"):
        return "unpaid_elsewhere"
    return ""


def current_status(db, invoice_row: dict) -> str:
    """Prefer the newest locally cached attempt over the sync-time snapshot."""
    payments = load_payments(db, int_value(invoice_row.get("invoice_id")))
    if payments:
        return str(payments[0].get("status") or "") or str(invoice_row.get("stripe_status") or "")
    return str(invoice_row.get("stripe_status") or "")


# ---------------------------------------------------------------------------
# Live read-only refresh
# ---------------------------------------------------------------------------
def refresh_invoice(db, client, invoice_id: int) -> dict:
    """Ask the billing admin API for the payment attempts of one invoice.

    ``action=payment_status`` only reads: the CRM never triggers a reconcile,
    so this cannot pay or void an invoice.
    """
    invoice_id = int_value(invoice_id)
    if invoice_id <= 0:
        return {"ok": False, "error": "invalid_invoice"}
    try:
        data = client.invoice_payments(invoice_id)
    except Exception as error:  # network, auth or payload problems
        return {"ok": False, "error": str(error)}
    payments = data.get("payments") if isinstance(data.get("payments"), list) else []
    store_payments(db, invoice_id, payments)
    configured = bool(data.get("stripe_configured"))
    set_meta(db, "configured", "1" if configured else "0")
    invoice = data.get("invoice") if isinstance(data.get("invoice"), dict) else None
    if invoice is not None:
        row = db.execute("SELECT * FROM invoices WHERE invoice_id=?", (invoice_id,)).fetchone()
        current = dict(row) if row else {}
        return {"ok": True, "invoice_id": invoice_id,
                "payments": load_payments(db, invoice_id),
                "checked_at": payments_checked_at(db, invoice_id),
                "stripe_configured": configured,
                "mismatch": mismatch(current, load_payments(db, invoice_id))}
    return {"ok": True, "invoice_id": invoice_id, "payments": load_payments(db, invoice_id),
            "checked_at": payments_checked_at(db, invoice_id), "stripe_configured": configured,
            "mismatch": ""}


def refresh_open(db, client, limit: int = 20) -> dict:
    """Re-read up to ``limit`` open invoices (the admin API caps batches at 20)."""
    limit = max(1, min(int_value(limit, 20) or 20, 20))
    rows = db.execute(
        "SELECT invoice_id FROM invoices WHERE status IN ('issued','draft') "
        "ORDER BY CASE WHEN stripe_status IN ('open','creating','failed') THEN 0 ELSE 1 END, "
        "billing_period DESC, invoice_id DESC LIMIT ?", (limit,)).fetchall()
    results, errors = [], []
    for row in rows:
        result = refresh_invoice(db, client, row["invoice_id"])
        if result.get("ok"):
            results.append({"invoice_id": result["invoice_id"], "status": (result["payments"] or [{}])[0].get("status", ""),
                            "mismatch": result.get("mismatch", "")})
        else:
            errors.append({"invoice_id": row["invoice_id"], "error": result.get("error", "")})
    db.commit()
    return {"ok": not errors, "checked": len(results), "results": results, "errors": errors,
            "mismatches": [item for item in results if item.get("mismatch")]}


# ---------------------------------------------------------------------------
# Rollups for the dashboard
# ---------------------------------------------------------------------------
def summary(db) -> dict:
    counts = {key: 0 for key in STATUS_LABELS}
    rows = db.execute("SELECT stripe_status, COUNT(*) AS n FROM invoices GROUP BY stripe_status").fetchall()
    total = 0
    for row in rows:
        status = str(row["stripe_status"] or "")
        total += int(row["n"] or 0)
        if status in counts:
            counts[status] += int(row["n"] or 0)
    tracked = total - counts.get("", 0)
    completed = counts.get("completed", 0)
    rate = int(round(completed / tracked * 100)) if tracked else 0

    failures = [dict(row) for row in db.execute(
        "SELECT invoice_id, invoice_number, customer_name, tenant_id, total_yen, due_date, "
        "stripe_status, stripe_failure, stripe_updated_at FROM invoices "
        "WHERE stripe_status IN ('failed','expired') "
        "ORDER BY datetime(COALESCE(NULLIF(stripe_updated_at,''), due_date, '1970-01-01')) DESC LIMIT 8"
    ).fetchall()]
    for row in failures:
        row["failure_label"] = failure_label(row.get("stripe_failure") or "")

    pending = [dict(row) for row in db.execute(
        "SELECT invoice_id, invoice_number, customer_name, tenant_id, total_yen, due_date, "
        "stripe_status, stripe_updated_at FROM invoices WHERE stripe_status IN ('open','creating') "
        "ORDER BY due_date LIMIT 8").fetchall()]

    stuck = []
    for row in db.execute(
            "SELECT i.*, (SELECT p.status FROM invoice_payments p WHERE p.invoice_id=i.invoice_id "
            "ORDER BY p.payment_id DESC LIMIT 1) AS latest_payment FROM invoices i "
            "WHERE i.status IN ('issued','paid')").fetchall():
        invoice = dict(row)
        payments = [{"status": invoice.get("latest_payment") or ""}]
        kind = mismatch(invoice, payments)
        if kind:
            stuck.append({"invoice_id": invoice["invoice_id"], "invoice_number": invoice["invoice_number"],
                          "customer_name": invoice["customer_name"], "tenant_id": invoice["tenant_id"],
                          "total_yen": invoice["total_yen"], "status": invoice["status"],
                          "stripe_status": invoice.get("latest_payment") or "", "kind": kind})
    counts["_tracked"] = tracked
    counts["_rate"] = rate
    counts["_stuck"] = len(stuck)
    return {
        "configured": get_meta(db, "configured") == "1",
        "mode": get_meta(db, "mode"),
        "counts": {key: value for key, value in counts.items() if not key.startswith("_")},
        "tracked": tracked,
        "success_rate": rate,
        "pending_links": int_value(get_meta(db, "stripe_pending")),
        "failed_events": int_value(get_meta(db, "stripe_failed_events")),
        "failures": failures,
        "pending": pending,
        "stuck": stuck[:8],
        "checked_at": get_meta(db, "summary_at"),
    }


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------
STRIPE_ID_PREFIXES = ("pi_", "cs_", "ch_", "in_", "cus_", "seti_")


def dashboard_url(invoice_number: str, mode: str = "", payment_id: str = "") -> str:
    """Build a dashboard search link without letting a caller pick the host.

    Only real Stripe object ids are searched as payments; the CRM's internal
    row ids would match nothing, so the invoice number is the better query.
    """
    prefix = "/test" if (mode or "").strip() == "test" else ""
    candidate = (payment_id or "").strip()
    search = (candidate if candidate.startswith(STRIPE_ID_PREFIXES) else (invoice_number or "")).strip()[:120]
    query = urllib.parse.urlencode({"search": search}) if search else ""
    url = f"{DASHBOARD_BASE}{prefix}/payments"
    url = f"{url}?{query}" if query else url
    parsed = urllib.parse.urlparse(url)
    if parsed.hostname != DASHBOARD_HOST:
        return DASHBOARD_BASE + "/payments"
    return url


def _now() -> str:
    # Same storage clock as the rest of the CRM: UTC with an explicit Z.
    return crm_time.now_utc()
