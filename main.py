"""TUTI CRM — administrator console for TUTI tenants.

The operator signs in to TUTI once with SSO (Passkey). With that admin session
the app reads the admin APIs used by the admin center:

    admin_api.php            tenants, licenses (all tenants)
    ha/api-billing-admin.php invoices

Nothing is registered per tenant and no tenant API key is stored anywhere.
The app only reads TUTI; issuing, pausing or invoicing stays in the admin center.
Cancellation planning and customer notes are stored locally in the CRM.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import threading
import time
import urllib.parse
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import admin_api
import admin_sso
import crm_time
import notify
import production_health
import stripe_state
from secrets_store import SecretError, decrypt, encrypt, load_data_key

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("CRM_DATA", ROOT / "data")).resolve()
DB_PATH = DATA_DIR / "tuti-crm.sqlite3"
STATIC_DIR = ROOT / "static"

ADMIN_USER = os.environ.get("CRM_USER", "admin")
ADMIN_NAME = os.environ.get("CRM_NAME", "管理者")
PASSWORD = os.environ.get("CRM_PASSWORD", "demo")
DEMO_MODE = not os.environ.get("CRM_PASSWORD")
SESSION_KEY = os.environ.get("CRM_SESSION_KEY") or secrets.token_urlsafe(32)
SESSION_COOKIE = "tuti_crm_session"
SESSION_TTL = 60 * 60 * 12
COOKIE_SECURE = os.environ.get("CRM_SECURE_COOKIES", "0") == "1"

DEFAULT_TUTI_BASE = os.environ.get("TUTI_ADMIN_BASE", admin_api.DEFAULT_BASE)


def env_session() -> str:
    return (os.environ.get("TUTI_ADMIN_SESSION") or "").strip()


def env_base() -> str:
    return os.environ.get("TUTI_ADMIN_BASE") or DEFAULT_TUTI_BASE

LICENSE_STATES = ("active", "paused", "expired", "expiring", "revoked")
STATE_LABELS = {"active": "有効", "paused": "停止", "expired": "期限切れ", "expiring": "期限間近", "revoked": "失効"}
INVOICE_LABELS = {"draft": "下書き", "issued": "発行済み", "paid": "入金済み", "void": "無効"}
CANCELLATION_LABELS = {"scheduled": "解約予定", "done": "解約済み", "withdrawn": "撤回"}
TENANT_STATUS_LABELS = {"active": "有効", "suspended": "停止", "deleted": "削除"}

LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_ATTEMPTS = 8
_LOGIN_MAX_KEYS = 2048
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")

_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_LOCK = threading.Lock()
_SYNC_LOCK = threading.Lock()

app = FastAPI(title="TUTI CRM", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/") or request.url.path in ("/", "/login"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _now() -> str:
    """Storage stamp: UTC with an explicit ``Z`` (see crm_time)."""
    return crm_time.now_utc()


def _b64e(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64d(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sign(payload: dict) -> str:
    raw = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64e(hmac.new(SESSION_KEY.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).digest())
    return raw + "." + sig


def _unsign(token: str) -> Optional[dict]:
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    raw, sig = token.split(".", 1)
    expected = _b64e(hmac.new(SESSION_KEY.encode("utf-8"), raw.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64d(raw).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) <= int(time.time()):
        return None
    return payload


def _session(request: Request) -> Optional[dict]:
    return _unsign(request.cookies.get(SESSION_COOKIE, ""))


def _require(request: Request, write: bool = False) -> dict:
    session = _session(request)
    if not session:
        raise HTTPException(401, "login_required")
    if write and not hmac.compare_digest(str(request.headers.get("x-csrf-token", "")), str(session.get("csrf", ""))):
        raise HTTPException(403, "csrf_check_failed")
    return session


def _new_session() -> tuple[str, str]:
    csrf = secrets.token_urlsafe(24)
    token = _sign({"sub": ADMIN_USER, "name": ADMIN_NAME, "csrf": csrf, "exp": int(time.time()) + SESSION_TTL})
    return token, csrf


def _cookie_secure(request: Request) -> bool:
    """Secure cookies whenever the request is HTTPS, not only when forced by env."""
    return COOKIE_SECURE or request.url.scheme == "https"


def _prune_login_failures(now: float) -> None:
    for key in [name for name, stamps in _LOGIN_FAILURES.items()
                if not stamps or now - stamps[-1] >= LOGIN_WINDOW_SECONDS]:
        _LOGIN_FAILURES.pop(key, None)


def _login_allowed(remote: str) -> bool:
    now = time.time()
    with _LOGIN_LOCK:
        if len(_LOGIN_FAILURES) > _LOGIN_MAX_KEYS:
            _prune_login_failures(now)
        attempts = [stamp for stamp in _LOGIN_FAILURES.get(remote, []) if now - stamp < LOGIN_WINDOW_SECONDS]
        if attempts:
            _LOGIN_FAILURES[remote] = attempts
        else:
            _LOGIN_FAILURES.pop(remote, None)
        return len(attempts) < LOGIN_MAX_ATTEMPTS


def _record_login_failure(remote: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.setdefault(remote, []).append(time.time())


def _clear_login_failures(remote: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.pop(remote, None)


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    return db


def data_key() -> bytes:
    return load_data_key(DATA_DIR)


def initialize() -> None:
    with closing(connect()) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS admin_auth (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          base_url TEXT NOT NULL,
          token_enc TEXT NOT NULL,
          connected_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tenants (
          tenant_id INTEGER PRIMARY KEY,
          name TEXT NOT NULL DEFAULT '',
          slug TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT '',
          environment TEXT NOT NULL DEFAULT '',
          plan_code TEXT NOT NULL DEFAULT '',
          fetched_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS licenses (
          license_id INTEGER PRIMARY KEY,
          tenant_id INTEGER NOT NULL DEFAULT 0,
          label TEXT NOT NULL DEFAULT '',
          state TEXT NOT NULL DEFAULT '',
          active INTEGER NOT NULL DEFAULT 0,
          max_devices INTEGER NOT NULL DEFAULT 1,
          active_sessions INTEGER NOT NULL DEFAULT 0,
          expires_at TEXT NOT NULL DEFAULT '',
          revoked_at TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT '',
          fetched_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS invoices (
          invoice_id INTEGER PRIMARY KEY,
          tenant_id INTEGER NOT NULL DEFAULT 0,
          invoice_number TEXT NOT NULL DEFAULT '',
          billing_period TEXT NOT NULL DEFAULT '',
          customer_name TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT '',
          total_yen INTEGER NOT NULL DEFAULT 0,
          issue_date TEXT NOT NULL DEFAULT '',
          due_date TEXT NOT NULL DEFAULT '',
          fetched_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS sync_state (
          scope TEXT PRIMARY KEY,
          fetched_at TEXT NOT NULL DEFAULT '',
          error TEXT NOT NULL DEFAULT '',
          total INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS sync_digest (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          at TEXT NOT NULL DEFAULT '',
          payload TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS notification_state (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          last_sent_at TEXT NOT NULL DEFAULT '',
          last_fingerprint TEXT NOT NULL DEFAULT '',
          last_result TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS schema_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS licenses_tenant_idx ON licenses(tenant_id);
        CREATE INDEX IF NOT EXISTS licenses_state_idx ON licenses(state);
        CREATE INDEX IF NOT EXISTS invoices_status_idx ON invoices(status);
        CREATE INDEX IF NOT EXISTS invoices_tenant_idx ON invoices(tenant_id);
        CREATE TABLE IF NOT EXISTS cancellations (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          tenant_id INTEGER NOT NULL,
          effective_date TEXT NOT NULL DEFAULT '',
          reason TEXT NOT NULL DEFAULT '',
          note TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'scheduled',
          created_at TEXT NOT NULL DEFAULT '',
          updated_at TEXT NOT NULL DEFAULT '',
          created_by TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS cancellations_open_idx
          ON cancellations(tenant_id) WHERE status='scheduled';
        CREATE INDEX IF NOT EXISTS cancellations_status_idx ON cancellations(status);
        CREATE TABLE IF NOT EXISTS tenant_notes (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          tenant_id INTEGER NOT NULL,
          body TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT '',
          created_by TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS tenant_notes_tenant_idx ON tenant_notes(tenant_id);
        """)
        for legacy in ("customers", "customer_cache", "companies", "contacts", "deals", "activities", "tasks", "tuti_cache"):
            db.execute(f"DROP TABLE IF EXISTS {legacy}")
        stripe_state.ensure_schema(db)
        _migrate_local_timestamps(db)
        db.commit()


# Timestamps the CRM itself wrote before crm_time existed, and the table each
# one lives in. Rows written by TUTI or Stripe are already UTC and stay as is.
_LOCAL_STAMP_COLUMNS = (
    ("admin_auth", "connected_at"),
    ("tenants", "fetched_at"),
    ("licenses", "fetched_at"),
    ("invoices", "fetched_at"),
    ("sync_state", "fetched_at"),
    ("sync_digest", "at"),
    ("notification_state", "last_sent_at"),
    ("invoice_payments", "checked_at"),
    ("stripe_meta", "updated_at"),
)


def _migrate_local_timestamps(db: sqlite3.Connection) -> int:
    """Rewrite host-clock stamps as UTC once, so every screen shares one clock.

    Runs inside ``initialize()`` and records ``timestamps_utc`` in schema_meta,
    so it never touches data twice. Values that already carry an offset, or
    that cannot be parsed, are left alone.
    """
    row = db.execute("SELECT value FROM schema_meta WHERE key='timestamps_utc'").fetchone()
    if row:
        return 0
    changed = 0
    for table, column in _LOCAL_STAMP_COLUMNS:
        try:
            rows = db.execute(f"SELECT rowid AS rid, {column} AS stamp FROM {table} "
                              f"WHERE COALESCE({column}, '') <> ''").fetchall()
        except sqlite3.OperationalError:
            continue
        for entry in rows:
            converted = crm_time.legacy_local_to_utc(entry["stamp"])
            if converted != entry["stamp"]:
                db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (converted, entry["rid"]))
                changed += 1
    for entry in db.execute("SELECT rowid AS rid, payload FROM sync_digest").fetchall():
        try:
            payload = json.loads(entry["payload"] or "{}")
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        touched = False
        for key in ("at", "previous_at"):
            if payload.get(key):
                converted = crm_time.legacy_local_to_utc(payload[key])
                if converted != payload[key]:
                    payload[key] = converted
                    touched = True
        if touched:
            db.execute("UPDATE sync_digest SET payload=? WHERE rowid=?",
                       (json.dumps(payload, ensure_ascii=False, separators=(",", ":")), entry["rid"]))
            changed += 1
    for entry in db.execute("SELECT key, value FROM stripe_meta WHERE key='summary_at'").fetchall():
        converted = crm_time.legacy_local_to_utc(entry["value"])
        if converted != entry["value"]:
            db.execute("UPDATE stripe_meta SET value=? WHERE key='summary_at'", (converted,))
            changed += 1
    db.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES('timestamps_utc', ?)", (_now(),))
    return changed


# ---------------------------------------------------------------------------
# Models and local admin login
# ---------------------------------------------------------------------------
class LoginIn(BaseModel):
    username: str = Field(max_length=120)
    password: str = Field(max_length=200)


class BaseIn(BaseModel):
    base_url: str = Field(default="", max_length=300)


class CancellationIn(BaseModel):
    tenant_id: int = Field(ge=1)
    effective_date: str = Field(min_length=10, max_length=10)
    reason: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=2000)


class CancellationStatusIn(BaseModel):
    status: str = Field(pattern="^(scheduled|done|withdrawn)$")


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


@app.on_event("startup")
def startup() -> None:
    initialize()


@app.get("/api/healthz")
def healthz() -> dict:
    with closing(connect()) as db:
        db.execute("SELECT 1").fetchone()
    return {"ok": True, "database": "ok"}


@app.get("/api/auth-info")
def auth_info() -> dict:
    # Only the demo hint is public: the administrator name stays behind the login.
    return {"demo_mode": DEMO_MODE}


@app.post("/api/login")
def login(payload: LoginIn, request: Request) -> JSONResponse:
    remote = request.client.host if request.client else "unknown"
    if DEMO_MODE and remote not in ("127.0.0.1", "::1", "localhost"):
        # Without CRM_PASSWORD the password is the well-known demo value, so it
        # must never be usable from another machine.
        raise HTTPException(403, "デモモードはこの端末からのみ利用できます。CRM_PASSWORD を設定してください")
    if not _login_allowed(remote):
        raise HTTPException(429, "ログイン試行が多すぎます。しばらく待ってから再試行してください")
    if not hmac.compare_digest(payload.username, ADMIN_USER) or not hmac.compare_digest(payload.password, PASSWORD):
        _record_login_failure(remote)
        raise HTTPException(401, "ユーザー名またはパスワードが違います")
    _clear_login_failures(remote)
    token, csrf = _new_session()
    response = JSONResponse({"ok": True, "csrf": csrf})
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL, path="/", secure=_cookie_secure(request),
                        httponly=True, samesite="lax")
    return response


@app.post("/api/logout")
def logout(request: Request) -> JSONResponse:
    _require(request, write=True)
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_cookie_secure(request),
                           httponly=True, samesite="lax")
    return response


@app.get("/api/me")
def me(request: Request) -> dict:
    session = _require(request)
    return {"sub": session["sub"], "name": session.get("name", ""), "csrf": session["csrf"], "demo_mode": DEMO_MODE}


@app.get("/")
def index(request: Request):
    if not _session(request):
        return RedirectResponse("/login", status_code=303)
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/login")
def login_page(request: Request):
    if _session(request):
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "login.html", media_type="text/html")


# ---------------------------------------------------------------------------
# TUTI admin session
# ---------------------------------------------------------------------------
def _stored_session(db: sqlite3.Connection) -> Optional[dict]:
    row = db.execute("SELECT base_url, token_enc, connected_at FROM admin_auth WHERE id=1").fetchone()
    if not row:
        return None
    try:
        token = decrypt(data_key(), row["token_enc"])
    except SecretError:
        return None
    return {"base_url": row["base_url"], "token": token, "connected_at": row["connected_at"], "source": "sso"}


def current_auth(db: sqlite3.Connection) -> Optional[dict]:
    """Return the active admin credential (env override wins)."""
    if env_session():
        return {"base_url": admin_api.base_url(env_base()), "token": env_session(),
                "connected_at": "", "source": "environment"}
    return _stored_session(db)


def _client(db: sqlite3.Connection) -> admin_api.AdminClient:
    auth = current_auth(db)
    if not auth:
        raise HTTPException(409, "TUTIに接続していません。SSOでログインしてください")
    return admin_api.AdminClient(auth["base_url"], auth["token"])


def _sync_state(db: sqlite3.Connection) -> dict:
    rows = db.execute("SELECT scope, fetched_at, error, total FROM sync_state").fetchall()
    return {row["scope"]: {"fetched_at": row["fetched_at"], "error": row["error"], "total": row["total"]}
            for row in rows}


def _mark_sync(db: sqlite3.Connection, scope: str, error: str = "", total: int = 0) -> None:
    db.execute("INSERT INTO sync_state (scope, fetched_at, error, total) VALUES (?,?,?,?) "
               "ON CONFLICT(scope) DO UPDATE SET fetched_at=excluded.fetched_at, error=excluded.error, total=excluded.total",
               (scope, _now(), error, total))


def _int_value(value, default: int = 0) -> int:
    """Coerce an API value without letting bad input turn a sync into a 500."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _actor(session: dict) -> str:
    return str(session.get("name") or session.get("sub") or "管理者")[:120]


def _cancel_date(value: str) -> str:
    """Keep cancellation dates as plain JST calendar days, not timestamps."""
    try:
        parsed = date.fromisoformat((value or "").strip())
    except ValueError as exc:
        raise HTTPException(422, "解約日は YYYY-MM-DD 形式で入力してください") from exc
    if not 2000 <= parsed.year <= 2100:
        raise HTTPException(422, "解約日が範囲外です")
    return parsed.isoformat()


def _cancel_item(db: sqlite3.Connection, cancel_id: int) -> Optional[dict]:
    row = db.execute("""
      SELECT c.*, COALESCE(t.name, "") AS tenant_name, COALESCE(t.slug, "") AS tenant_slug
      FROM cancellations c LEFT JOIN tenants t ON t.tenant_id=c.tenant_id
      WHERE c.id=?
    """, (cancel_id,)).fetchone()
    return dict(row) if row else None


def _warn_days() -> int:
    """The operator's expiry window, shared with the notification e-mail."""
    return notify.settings()["warn_days"]


def _license_state(row: dict, warn_days: Optional[int] = None) -> str:
    """Classify a licence on the operator's calendar (JST).

    "expires_at" is UTC, but "expires today" means today in JST. The list and
    the alert e-mail use the same CRM_EXPIRY_WARN_DAYS window, so a licence
    never shows as 期限間近 in one place and 有効 in the other.
    """
    if row.get("revoked_at"):
        return "revoked"
    if not row.get("active"):
        return "paused"
    remaining = crm_time.days_until(str(row.get("expires_at") or ""))
    if remaining is None:
        return "active"
    if remaining < 0:
        return "expired"
    window = _warn_days() if warn_days is None else warn_days
    return "expiring" if remaining <= window else "active"


@app.get("/api/connection")
def connection(request: Request) -> dict:
    _require(request)
    with closing(connect()) as db:
        auth = current_auth(db)
        state = _sync_state(db)
        tenants = db.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]
    return {
        "connected": bool(auth),
        "base_url": auth["base_url"] if auth else admin_api.base_url(env_base()),
        "connected_at": auth["connected_at"] if auth else "",
        "source": auth["source"] if auth else "",
        "loopback": admin_sso.loopback_available(),
        "tenants": tenants,
        "sync": state,
        "last_sync": max((item["fetched_at"] for item in state.values()), default=""),
        "env_configured": bool(env_session()),
    }


@app.post("/api/connection/start")
def connection_start(payload: BaseIn, request: Request) -> dict:
    _require(request, write=True)
    if env_session():
        raise HTTPException(400, "TUTI_ADMIN_SESSION が設定されています。環境変数を外すとSSOログインを使えます")
    try:
        base = admin_api.base_url(payload.base_url or env_base())
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    flow = admin_sso.start(base)
    return {"state": flow["state"], "url": flow["url"], "expires_in": flow["expires_in"]}


@app.get("/api/connection/poll")
def connection_poll(request: Request, state: str = "") -> dict:
    _require(request)
    if not state:
        raise HTTPException(400, "state が必要です")
    result = admin_sso.poll(state)
    if result.get("status") == "complete":
        token = result["token"]
        base = result.get("base_url") or ""
        with closing(connect()) as db:
            client = admin_api.AdminClient(base or current_base(db), token)
            try:
                client.check()
            except admin_api.AdminApiError as error:
                raise HTTPException(400, f"管理者セッションを確認できません: {error}") from error
            db.execute("INSERT INTO admin_auth (id, base_url, token_enc, connected_at) VALUES (1,?,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET base_url=excluded.base_url, token_enc=excluded.token_enc, "
                       "connected_at=excluded.connected_at",
                       (client.base, encrypt(data_key(), token), _now()))
            db.commit()
        return {"status": "connected"}
    return result


def current_base(db: sqlite3.Connection) -> str:
    auth = current_auth(db)
    return auth["base_url"] if auth else admin_api.base_url(env_base())


@app.post("/api/connection/disconnect")
def connection_disconnect(request: Request) -> dict:
    _require(request, write=True)
    admin_sso.cancel_all()
    with closing(connect()) as db:
        db.execute("DELETE FROM admin_auth")
        for table in ("tenants", "licenses", "invoices", "sync_state", "sync_digest"):
            db.execute(f"DELETE FROM {table}")
        db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------
DIGEST_LIMIT = 8


def _snapshot(db: sqlite3.Connection) -> dict:
    """Copy the cached rows so the next sync can report what changed."""
    return {
        "tenants": {row["tenant_id"]: dict(row) for row in db.execute("SELECT * FROM tenants")},
        "licenses": {row["license_id"]: dict(row) for row in db.execute("SELECT * FROM licenses")},
        "invoices": {row["invoice_id"]: dict(row) for row in db.execute("SELECT * FROM invoices")},
    }


def _diff_scope(previous: dict, current: dict, describe, changed) -> dict:
    """Compare one scope; ``changed`` returns None when a row is unchanged."""
    added = [describe(current[key]) for key in current.keys() - previous.keys()]
    removed = [describe(previous[key]) for key in previous.keys() - current.keys()]
    updated = []
    for key in current.keys() & previous.keys():
        delta = changed(previous[key], current[key])
        if delta:
            updated.append({"id": key, **describe(current[key]), "before": delta[0], "after": delta[1]})
    added.sort(key=lambda row: row["id"], reverse=True)
    removed.sort(key=lambda row: row["id"], reverse=True)
    updated.sort(key=lambda row: row["id"], reverse=True)
    return {"added": added, "removed": removed, "changed": updated,
            "counts": {"added": len(added), "removed": len(removed), "changed": len(updated)}}


def _build_digest(db: sqlite3.Connection, previous: dict, succeeded, previous_at: str) -> dict:
    """Describe what a sync changed, per scope that actually completed."""
    current = _snapshot(db)
    tenant_names = {row["tenant_id"]: row["name"] for row in current["tenants"].values()}
    for row in previous["tenants"].values():
        tenant_names.setdefault(row["tenant_id"], row["name"])
    scopes: dict = {}
    if "tenants" in succeeded:
        scopes["tenants"] = _diff_scope(
            previous["tenants"], current["tenants"],
            lambda row: {"id": row["tenant_id"], "name": row["name"], "slug": row["slug"]},
            lambda before, after: None if (before["status"], before["name"]) == (after["status"], after["name"])
            else (before["status"], after["status"]))
    if "licenses" in succeeded:
        scopes["licenses"] = _diff_scope(
            previous["licenses"], current["licenses"],
            lambda row: {"id": row["license_id"], "label": row["label"],
                         "tenant": tenant_names.get(row["tenant_id"], ""), "state": row["state"]},
            lambda before, after: None if before["state"] == after["state"]
            else (before["state"], after["state"]))
    if "invoices" in succeeded:
        scopes["invoices"] = _diff_scope(
            previous["invoices"], current["invoices"],
            lambda row: {"id": row["invoice_id"], "number": row["invoice_number"],
                         "customer": row["customer_name"], "status": row["status"],
                         "total_yen": row["total_yen"]},
            lambda before, after: None if (before["status"], before["total_yen"]) == (after["status"], after["total_yen"])
            else (f"{before['status']}/{before['total_yen']}", f"{after['status']}/{after['total_yen']}"))
    totals = {scope: sum(value["counts"].values()) for scope, value in scopes.items()}
    return {"at": _now(), "previous_at": previous_at, "scopes": scopes, "totals": totals,
            "changed": sum(totals.values())}


def _public_digest(digest: dict) -> dict:
    """Trim detail lists so a large first sync cannot bloat the dashboard."""
    scopes = {}
    for scope, value in (digest.get("scopes") or {}).items():
        trimmed = {key: value[key][:DIGEST_LIMIT] for key in ("added", "removed", "changed")}
        scopes[scope] = {**trimmed, "counts": value["counts"]}
    return {"at": digest.get("at", ""), "previous_at": digest.get("previous_at", ""),
            "scopes": scopes, "totals": digest.get("totals", {}),
            "changed": digest.get("changed", 0),
            "truncated": any(value["counts"][key] > DIGEST_LIMIT
                             for value in (digest.get("scopes") or {}).values()
                             for key in ("added", "removed", "changed"))}


def _save_digest(db: sqlite3.Connection, digest: dict) -> None:
    db.execute("INSERT INTO sync_digest (id, at, payload) VALUES (1,?,?) "
               "ON CONFLICT(id) DO UPDATE SET at=excluded.at, payload=excluded.payload",
               (digest.get("at", ""), json.dumps(digest, ensure_ascii=False)))


def _load_digest(db: sqlite3.Connection) -> dict:
    row = db.execute("SELECT payload FROM sync_digest WHERE id=1").fetchone()
    if not row:
        return {}
    try:
        return _public_digest(json.loads(row["payload"] or "{}"))
    except (TypeError, ValueError):
        return {}


def _sync_all(db: sqlite3.Connection) -> dict:
    client = _client(db)
    errors: dict[str, str] = {}
    counts = {"tenants": 0, "licenses": 0, "invoices": 0}
    previous = _snapshot(db)
    previous_at = max((item["fetched_at"] for item in _sync_state(db).values()), default="")
    succeeded: set = set()

    tenant_rows: list = []
    try:
        page = 1
        while page <= 20:
            data = client.tenants(page=page, limit=100)
            tenant_rows.extend(data["items"])
            if not data["has_next"]:
                break
            page += 1
    except admin_api.AdminApiError as error:
        errors["tenants"] = str(error)
        _mark_sync(db, "tenants", str(error))
        if error.unauthenticated:
            db.commit()
            return {"ok": False, "expired": True, "counts": counts, "errors": errors}
    else:
        with db:
            db.execute("DELETE FROM tenants")
            for row in tenant_rows:
                db.execute("INSERT OR REPLACE INTO tenants (tenant_id,name,slug,status,environment,plan_code,fetched_at) "
                           "VALUES (?,?,?,?,?,?,?)",
                           (int(row.get("id") or 0), str(row.get("name") or ""), str(row.get("slug") or ""),
                            str(row.get("status") or ""), str(row.get("environment") or ""),
                            str(row.get("plan_code") or ""), _now()))
        counts["tenants"] = len(tenant_rows)
        _mark_sync(db, "tenants", "", len(tenant_rows))
        succeeded.add("tenants")

    license_rows: list = []
    try:
        page = 1
        while page <= 50:
            data = client.licenses(page=page, limit=100)
            license_rows.extend(data["items"])
            if not data["has_next"]:
                break
            page += 1
    except admin_api.AdminApiError as error:
        errors["licenses"] = str(error)
        _mark_sync(db, "licenses", str(error))
    else:
        with db:
            db.execute("DELETE FROM licenses")
            for row in license_rows:
                db.execute(
                    "INSERT OR REPLACE INTO licenses (license_id,tenant_id,label,state,active,max_devices,"
                    "active_sessions,expires_at,revoked_at,created_at,fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (int(row.get("id") or 0), int(row.get("tenant_id") or 0), str(row.get("label") or ""),
                     _license_state(row), 1 if row.get("active") else 0, int(row.get("max_devices") or 1),
                     int(row.get("active_sessions") or 0), str(row.get("expires_at") or ""),
                     str(row.get("revoked_at") or ""), str(row.get("created_at") or ""), _now()))
        counts["licenses"] = len(license_rows)
        _mark_sync(db, "licenses", "", len(license_rows))
        succeeded.add("licenses")

    invoice_rows: list = []
    invoice_summary: dict = {}
    try:
        page = 1
        while page <= 20:
            data = client.invoices(page=page, limit=100)
            invoice_rows.extend(data["items"])
            if not invoice_summary and isinstance(data.get("summary"), dict):
                invoice_summary = data["summary"]
            if not data["has_next"]:
                break
            page += 1
    except admin_api.AdminApiError as error:
        errors["invoices"] = str(error)
        _mark_sync(db, "invoices", str(error))
    else:
        with db:
            db.execute("DELETE FROM invoices")
            for row in invoice_rows:
                db.execute(
                    "INSERT OR REPLACE INTO invoices (invoice_id,tenant_id,invoice_number,billing_period,customer_name,"
                    "status,total_yen,issue_date,due_date,fetched_at,stripe_status,stripe_failure,stripe_updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (int(row.get("id") or 0), int(row.get("account_tenant_id") or 0),
                     str(row.get("invoice_number") or ""), str(row.get("billing_period") or ""),
                     str(row.get("customer_name") or ""), str(row.get("status") or ""),
                     _int_value(row.get("total_yen")), str(row.get("issue_date") or ""),
                     str(row.get("due_date") or ""), _now(),
                     str(row.get("stripe_status") or ""), str(row.get("stripe_failure") or ""),
                     str(row.get("stripe_updated_at") or "")))
            stripe_state.remember_list_summary(db, invoice_summary)
        counts["invoices"] = len(invoice_rows)
        _mark_sync(db, "invoices", "", len(invoice_rows))
        succeeded.add("invoices")

    digest = _build_digest(db, previous, succeeded, previous_at)
    _save_digest(db, digest)
    db.commit()
    state = _sync_state(db)
    return {
        "ok": not errors,
        "expired": any("無効" in message or "期限切れ" in message for message in errors.values()),
        "counts": counts,
        "errors": errors,
        "changes": _public_digest(digest),
        "last_sync": max((item["fetched_at"] for item in state.values()), default=""),
    }


@app.post("/api/sync")
def sync(request: Request) -> dict:
    _require(request, write=True)
    if not _SYNC_LOCK.acquire(blocking=False):
        raise HTTPException(429, "同期が実行中です。少し待って再試行してください")
    try:
        with closing(connect()) as db:
            result = _sync_all(db)
        # Alert on newly expiring licences without blocking the sync response.
        notify.notify_async(connect)
        return result
    finally:
        _SYNC_LOCK.release()


@app.get("/api/notifications")
def notifications(request: Request) -> dict:
    _require(request)
    with closing(connect()) as db:
        try:
            return notify.status(db)
        except sqlite3.Error:
            return {"configured": {"slack": False, "email": False}, "warn_days": notify.DEFAULT_WARN_DAYS,
                    "min_interval_hours": notify.DEFAULT_MIN_INTERVAL_HOURS,
                    "counts": {"expiring": 0, "expired": 0}, "last_sent_at": ""}


@app.get("/api/invoices/{invoice_id}/payments")
def invoice_payments(invoice_id: int, request: Request, refresh: int = 0) -> dict:
    """Payment attempts for one invoice, straight from the billing admin API.

    ``refresh=1`` re-reads ``action=payment_status`` (read-only) and updates the
    local cache. Nothing here reconciles, refunds or settles a payment.
    """
    _require(request)
    with closing(connect()) as db:
        row = db.execute("SELECT * FROM invoices WHERE invoice_id=?", (int(invoice_id),)).fetchone()
        if not row:
            raise HTTPException(404, "請求書が見つかりません")
        invoice = dict(row)
        result = None
        if refresh:
            _require(request, write=True)
            result = stripe_state.refresh_invoice(db, _client(db), invoice_id)
            if not result.get("ok"):
                raise HTTPException(502, result.get("error") or "決済状態を取得できませんでした")
        payments = [dict(item) for item in stripe_state.load_payments(db, invoice_id)]
        checked_at = stripe_state.payments_checked_at(db, invoice_id)
        configured = stripe_state.get_meta(db, "configured") == "1"
    for payment in payments:
        payment["label"] = stripe_state.label(payment.get("status") or "")
        payment["rank"] = stripe_state.rank(payment.get("status") or "")
        payment["failure_label"] = stripe_state.failure_label(payment.get("failure_code") or "")
    latest = payments[0] if payments else {}
    return {
        "invoice": invoice,
        "payments": payments,
        "checked_at": checked_at,
        "stripe_configured": (result or {}).get("stripe_configured", configured),
        "mismatch": (result or {}).get("mismatch") or stripe_state.mismatch(invoice, payments),
        "dashboard_url": stripe_state.dashboard_url(
            str(invoice.get("invoice_number") or ""),
            (result or {}).get("mode") or str(latest.get("mode") or ""),
            str(latest.get("payment_id") or "")),
        "failure_label": stripe_state.failure_label(str(invoice.get("stripe_failure") or "")),
    }


@app.post("/api/stripe/refresh")
def stripe_refresh(request: Request, limit: int = 20) -> dict:
    """Re-read the payment state of up to 20 open invoices (read-only)."""
    _require(request, write=True)
    with closing(connect()) as db:
        result = stripe_state.refresh_open(db, _client(db), limit=limit)
        result["summary"] = stripe_state.summary(db)
    return result


@app.get("/api/production/health")
def production_status(request: Request, refresh: int = 0) -> dict:
    """Report whether the public license nodes answer ``/ha/health.php``.

    The node list is fixed by the operator's environment; the request can only
    ask for a cache refresh, never pick a URL.
    """
    _require(request)
    if refresh:
        _require(request, write=True)
    try:
        return production_health.snapshot(force=bool(refresh))
    except Exception:
        return {"nodes": [], "checked_at": "", "all_ok": False, "cached": False}


@app.post("/api/notifications/test")
def notifications_test(request: Request) -> dict:
    _require(request, write=True)
    with closing(connect()) as db:
        result = notify.notify_expiring(db, force=True)
    if result.get("skipped") == "no_channels":
        raise HTTPException(400, "通知先が未設定です（CRM_ALERT_SLACK_WEBHOOK または SMTP 設定）")
    if result.get("skipped") == "nothing":
        return {**result, "message": "期限間近・期限切れのライセンスはありません"}
    if not result.get("ok"):
        raise HTTPException(502, " / ".join(result.get("errors") or ["通知に失敗しました"]))
    return result


# ---------------------------------------------------------------------------
# Views over the cached admin data
# ---------------------------------------------------------------------------
def _tenant_rows(db: sqlite3.Connection, sort: str = "") -> list:
    order = TENANT_SORTS.get(sort, TENANT_SORTS[""])
    rows = db.execute(f"""
      SELECT t.*,
        (SELECT COUNT(*) FROM licenses l WHERE l.tenant_id=t.tenant_id) AS licenses,
        (SELECT COUNT(*) FROM licenses l WHERE l.tenant_id=t.tenant_id AND l.state IN ('active','expiring')) AS active_licenses,
        (SELECT COUNT(*) FROM licenses l WHERE l.tenant_id=t.tenant_id AND l.state='expiring') AS expiring_licenses,
        (SELECT COUNT(*) FROM invoices i WHERE i.tenant_id=t.tenant_id AND i.status='issued') AS unpaid_count,
        (SELECT COALESCE(SUM(i.total_yen),0) FROM invoices i WHERE i.tenant_id=t.tenant_id AND i.status='issued') AS unpaid_amount,
        (SELECT COALESCE(SUM(i.total_yen),0) FROM invoices i WHERE i.tenant_id=t.tenant_id AND i.status='paid') AS paid_amount,
        (SELECT MIN(c.effective_date) FROM cancellations c WHERE c.tenant_id=t.tenant_id AND c.status='scheduled') AS cancel_date
      FROM tenants t ORDER BY {order}
    """).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/dashboard")
def dashboard(request: Request) -> dict:
    _require(request)
    today = crm_time.today_jst().isoformat()
    with closing(connect()) as db:
        tenants = _tenant_rows(db)
        state = _sync_state(db)
        counts = db.execute("""
          SELECT
            (SELECT COUNT(*) FROM licenses) AS licenses,
            (SELECT COUNT(*) FROM licenses WHERE state IN ('active','expiring')) AS active_licenses,
            (SELECT COUNT(*) FROM licenses WHERE state='expiring') AS expiring_licenses,
            (SELECT COUNT(*) FROM licenses WHERE state='expired') AS expired_licenses,
            (SELECT COUNT(*) FROM invoices WHERE status='issued') AS unpaid_count,
            (SELECT COALESCE(SUM(total_yen),0) FROM invoices WHERE status='issued') AS unpaid_amount,
            (SELECT COUNT(*) FROM invoices WHERE status='issued' AND due_date<>'' AND due_date<?) AS overdue_count,
            (SELECT COALESCE(SUM(total_yen),0) FROM invoices WHERE status='issued' AND due_date<>'' AND due_date<?) AS overdue_amount,
            (SELECT COALESCE(SUM(total_yen),0) FROM invoices WHERE status='paid') AS paid_amount,
            (SELECT COUNT(*) FROM invoices) AS invoices,
            (SELECT COUNT(*) FROM cancellations WHERE status='scheduled') AS cancel_scheduled,
            (SELECT COUNT(*) FROM cancellations WHERE status='done') AS cancel_done,
            (SELECT MIN(effective_date) FROM cancellations WHERE status='scheduled') AS next_cancel_date
        """, (today, today)).fetchone()
        recent = [dict(row) for row in db.execute(
            "SELECT * FROM invoices ORDER BY billing_period DESC, invoice_id DESC LIMIT 6").fetchall()]
        top = [row for row in tenants if row["licenses"]][:8]
        attention = [dict(row) for row in db.execute(
            "SELECT l.*, t.name AS tenant_name FROM licenses l LEFT JOIN tenants t ON t.tenant_id=l.tenant_id "
            "WHERE l.state IN ('expiring','expired') "
            "ORDER BY CASE l.state WHEN 'expired' THEN 0 ELSE 1 END, l.expires_at LIMIT 10").fetchall()]
        stripe = stripe_state.summary(db)
        digest = _load_digest(db)
    return {
        "kpis": {
            "tenants": len(tenants),
            "active_tenants": sum(1 for row in tenants if row["status"] == "active"),
            "licenses": counts["licenses"],
            "active_licenses": counts["active_licenses"],
            "expiring_licenses": counts["expiring_licenses"],
            "expired_licenses": counts["expired_licenses"],
            "invoices": counts["invoices"],
            "unpaid_count": counts["unpaid_count"],
            "unpaid_amount": counts["unpaid_amount"],
            "overdue_count": counts["overdue_count"],
            "overdue_amount": counts["overdue_amount"],
            "paid_amount": counts["paid_amount"],
        },
        "cancellations": {
            "scheduled": counts["cancel_scheduled"],
            "done": counts["cancel_done"],
            "next": counts["next_cancel_date"] or "",
        },
        "warn_days": _warn_days(),
        "tenants": top,
        "recent_invoices": recent,
        "attention": attention,
        "stripe": stripe,
        "digest": digest,
        "sync": state,
        "last_sync": max((item["fetched_at"] for item in state.values()), default=""),
    }


@app.get("/api/tenants")
def tenants(request: Request, q: str = "", sort: str = "") -> dict:
    _require(request)
    needle = (q or "").strip().lower()
    with closing(connect()) as db:
        rows = _tenant_rows(db, sort)
    if needle:
        rows = [row for row in rows if needle in f"{row['name']} {row['slug']}".lower()]
    return {"items": rows, "total": len(rows), "sort": sort if sort in TENANT_SORTS else ""}


@app.get("/api/search")
def search(request: Request, q: str = "", limit: int = 5) -> dict:
    """One query across tenants, licences and invoices for the header palette."""
    _require(request)
    needle = (q or "").strip()
    limit = max(1, min(int(limit or 5), 10))
    empty = {"query": needle, "tenants": [], "licenses": [], "invoices": [], "more": {}}
    if len(needle) < 2:
        return empty
    like = f"%{needle.lower()}%"
    probe = limit + 1
    with closing(connect()) as db:
        tenant_rows = db.execute(
            "SELECT tenant_id, name, slug, status FROM tenants "
            "WHERE lower(name) LIKE ? OR lower(slug) LIKE ? OR CAST(tenant_id AS TEXT)=? "
            "ORDER BY (CASE WHEN CAST(tenant_id AS TEXT)=? THEN 0 ELSE 1 END), name COLLATE NOCASE LIMIT ?",
            (like, like, needle, needle, probe)).fetchall()
        license_rows = db.execute(
            "SELECT l.license_id, l.tenant_id, l.label, l.state, l.expires_at, t.name AS tenant_name "
            "FROM licenses l LEFT JOIN tenants t ON t.tenant_id=l.tenant_id "
            "WHERE lower(l.label) LIKE ? OR CAST(l.license_id AS TEXT)=? OR lower(t.name) LIKE ? "
            "ORDER BY (CASE WHEN CAST(l.license_id AS TEXT)=? THEN 0 ELSE 1 END), l.license_id DESC LIMIT ?",
            (like, needle, like, needle, probe)).fetchall()
        invoice_rows = db.execute(
            "SELECT i.invoice_id, i.tenant_id, i.invoice_number, i.customer_name, i.billing_period, "
            "i.status, i.total_yen, i.due_date FROM invoices i "
            "WHERE lower(i.invoice_number) LIKE ? OR lower(i.customer_name) LIKE ? OR lower(i.billing_period) LIKE ? "
            "ORDER BY i.billing_period DESC, i.invoice_id DESC LIMIT ?",
            (like, like, like, probe)).fetchall()
    results = {
        "tenants": [dict(row) for row in tenant_rows][:limit],
        "licenses": [dict(row) for row in license_rows][:limit],
        "invoices": [dict(row) for row in invoice_rows][:limit],
    }
    return {**empty, **results,
            "more": {"tenants": len(tenant_rows) > limit, "licenses": len(license_rows) > limit,
                     "invoices": len(invoice_rows) > limit}}


@app.get("/api/tenants/{tenant_id}")
def tenant_detail(tenant_id: int, request: Request) -> dict:
    _require(request)
    today = crm_time.today_jst().isoformat()
    with closing(connect()) as db:
        tenant = db.execute("SELECT * FROM tenants WHERE tenant_id=?", (tenant_id,)).fetchone()
        if not tenant:
            raise HTTPException(404, "契約先が見つかりません")
        licenses = [dict(row) for row in db.execute(
            "SELECT * FROM licenses WHERE tenant_id=? ORDER BY license_id DESC", (tenant_id,)).fetchall()]
        invoices = [dict(row) for row in db.execute(
            "SELECT * FROM invoices WHERE tenant_id=? ORDER BY billing_period DESC, invoice_id DESC",
            (tenant_id,)).fetchall()]
        summary = db.execute("""
          SELECT COUNT(*) AS licenses,
            COALESCE(SUM(CASE WHEN state IN ('active','expiring') THEN 1 ELSE 0 END),0) AS active_licenses,
            COALESCE(SUM(CASE WHEN state='expiring' THEN 1 ELSE 0 END),0) AS expiring_licenses
          FROM licenses WHERE tenant_id=?
        """, (tenant_id,)).fetchone()
        billing = db.execute("""
          SELECT COALESCE(SUM(CASE WHEN status='issued' THEN total_yen ELSE 0 END),0) AS unpaid_amount,
                 COUNT(CASE WHEN status='issued' THEN 1 END) AS unpaid_count,
                 COALESCE(SUM(CASE WHEN status='issued' AND due_date<>'' AND due_date<?
                               THEN 1 ELSE 0 END),0) AS overdue_count,
                 COALESCE(SUM(CASE WHEN status='issued' AND due_date<>'' AND due_date<?
                               THEN total_yen ELSE 0 END),0) AS overdue_amount,
                 COALESCE(SUM(CASE WHEN status='paid' THEN total_yen ELSE 0 END),0) AS paid_amount
          FROM invoices WHERE tenant_id=?
        """, (today, today, tenant_id)).fetchone()
        monthly = [dict(row) for row in db.execute("""
          SELECT billing_period, COUNT(*) AS count, COALESCE(SUM(total_yen),0) AS total,
                 COALESCE(SUM(CASE WHEN status='issued' THEN total_yen ELSE 0 END),0) AS unpaid,
                 COALESCE(SUM(CASE WHEN status='paid' THEN total_yen ELSE 0 END),0) AS paid
          FROM invoices WHERE tenant_id=? GROUP BY billing_period
          ORDER BY billing_period DESC LIMIT 12
        """, (tenant_id,)).fetchall()]
        cancellations = [dict(row) for row in db.execute("""
          SELECT * FROM cancellations WHERE tenant_id=?
          ORDER BY CASE status WHEN 'scheduled' THEN 0 WHEN 'done' THEN 1 ELSE 2 END,
                   effective_date DESC, id DESC
        """, (tenant_id,)).fetchall()]
        notes = [dict(row) for row in db.execute(
            "SELECT * FROM tenant_notes WHERE tenant_id=? ORDER BY id DESC LIMIT 50",
            (tenant_id,)).fetchall()]
    return {
        "tenant": dict(tenant),
        "summary": {**dict(summary), **dict(billing)},
        "warn_days": _warn_days(),
        "licenses": licenses,
        "invoices": invoices,
        "monthly": monthly,
        "cancellations": cancellations,
        "open_cancellation": next((row for row in cancellations if row["status"] == "scheduled"), None),
        "notes": notes,
    }


TENANT_SORTS = {
    "": "t.name COLLATE NOCASE, t.tenant_id",
    "name": "t.name COLLATE NOCASE, t.tenant_id",
    "name_desc": "t.name COLLATE NOCASE DESC, t.tenant_id DESC",
    "licenses": "licenses DESC, t.name COLLATE NOCASE",
    "licenses_asc": "licenses ASC, t.name COLLATE NOCASE",
    "expiring": "expiring_licenses DESC, t.name COLLATE NOCASE",
    "expiring_asc": "expiring_licenses ASC, t.name COLLATE NOCASE",
    "unpaid": "unpaid_amount DESC, t.name COLLATE NOCASE",
    "unpaid_asc": "unpaid_amount ASC, t.name COLLATE NOCASE",
}
LICENSE_SORTS = {
    "": "l.license_id DESC",
    "id": "l.license_id DESC",
    "id_asc": "l.license_id ASC",
    "expires_asc": ("CASE WHEN l.expires_at IS NULL OR l.expires_at='' THEN 1 ELSE 0 END, "
                    "l.expires_at ASC, l.license_id DESC"),
    "expires_desc": ("CASE WHEN l.expires_at IS NULL OR l.expires_at='' THEN 1 ELSE 0 END, "
                     "l.expires_at DESC, l.license_id DESC"),
    "sessions": "l.active_sessions DESC, l.license_id DESC",
    "sessions_asc": "l.active_sessions ASC, l.license_id DESC",
    "recent": "l.created_at DESC, l.license_id DESC",
    "recent_asc": "l.created_at ASC, l.license_id DESC",
    "tenant": "t.name COLLATE NOCASE, l.license_id DESC",
}
INVOICE_SORTS = {
    "": "i.billing_period DESC, i.invoice_id DESC",
    "period": "i.billing_period DESC, i.invoice_id DESC",
    "period_asc": "i.billing_period ASC, i.invoice_id ASC",
    "due_asc": ("CASE WHEN i.due_date IS NULL OR i.due_date='' THEN 1 ELSE 0 END, "
                "i.due_date ASC, i.invoice_id DESC"),
    "due_desc": ("CASE WHEN i.due_date IS NULL OR i.due_date='' THEN 1 ELSE 0 END, "
                 "i.due_date DESC, i.invoice_id DESC"),
    "amount_desc": "i.total_yen DESC, i.invoice_id DESC",
    "amount_asc": "i.total_yen ASC, i.invoice_id DESC",
    "customer": "i.customer_name COLLATE NOCASE, i.invoice_id DESC",
}


@app.get("/api/licenses")
def licenses(request: Request, q: str = "", state: str = "", tenant_id: int = 0, page: int = 1,
             limit: int = 50, sort: str = "") -> dict:
    _require(request)
    page = max(1, min(int(page or 1), 100_000))
    limit = max(1, min(int(limit or 50), 200))
    needle = (q or "").strip().lower()
    where, args = [], []
    if state in LICENSE_STATES:
        where.append("l.state=?")
        args.append(state)
    if tenant_id:
        where.append("l.tenant_id=?")
        args.append(tenant_id)
    if needle:
        where.append("(CAST(l.license_id AS TEXT) LIKE ? OR l.label LIKE ? OR t.name LIKE ? OR t.slug LIKE ?)")
        args.extend([f"%{needle}%"] * 4)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    offset = (max(1, page) - 1) * limit
    with closing(connect()) as db:
        total = db.execute(f"SELECT COUNT(*) FROM licenses l LEFT JOIN tenants t ON t.tenant_id=l.tenant_id{clause}",
                           tuple(args)).fetchone()[0]
        rows = db.execute(
            "SELECT l.*, t.name AS tenant_name, t.slug AS tenant_slug FROM licenses l "
            f"LEFT JOIN tenants t ON t.tenant_id=l.tenant_id{clause} "
            f"ORDER BY {LICENSE_SORTS.get(sort, LICENSE_SORTS[''])} LIMIT ? OFFSET ?",
            tuple(args) + (limit, offset)).fetchall()
    return {"items": [dict(row) for row in rows], "total": total, "page": max(1, page),
            "limit": limit, "sort": sort if sort in LICENSE_SORTS else "", "warn_days": _warn_days()}


STRIPE_FILTERS = {
    "open": ("creating", "open"),
    "failed": ("failed",),
    "expired": ("expired",),
    "completed": ("completed",),
    "none": ("",),
}


@app.get("/api/invoices")
def invoices(request: Request, q: str = "", status: str = "", tenant_id: int = 0, page: int = 1,
             limit: int = 50, sort: str = "", stripe: str = "", overdue: int = 0) -> dict:
    _require(request)
    page = max(1, min(int(page or 1), 100_000))
    limit = max(1, min(int(limit or 50), 200))
    needle = (q or "").strip().lower()
    today = crm_time.today_jst().isoformat()
    where, args = [], []
    if status in ("draft", "issued", "paid", "void"):
        where.append("i.status=?")
        args.append(status)
    if tenant_id:
        where.append("i.tenant_id=?")
        args.append(tenant_id)
    if overdue:
        # Issued, still open, and past its due date on the operator calendar.
        where.append("i.status='issued' AND i.due_date<>'' AND i.due_date<?")
        args.append(today)
    if stripe in STRIPE_FILTERS:
        values = STRIPE_FILTERS[stripe]
        where.append("i.stripe_status IN (" + ",".join("?" * len(values)) + ")")
        args.extend(values)
    if needle:
        where.append("(i.invoice_number LIKE ? OR i.customer_name LIKE ? OR t.slug LIKE ?)")
        args.extend([f"%{needle}%"] * 3)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    offset = (max(1, page) - 1) * limit
    with closing(connect()) as db:
        total = db.execute(f"SELECT COUNT(*) FROM invoices i LEFT JOIN tenants t ON t.tenant_id=i.tenant_id{clause}",
                           tuple(args)).fetchone()[0]
        rows = db.execute(
            "SELECT i.*, t.slug AS tenant_slug FROM invoices i "
            f"LEFT JOIN tenants t ON t.tenant_id=i.tenant_id{clause} "
            f"ORDER BY {INVOICE_SORTS.get(sort, INVOICE_SORTS[''])} LIMIT ? OFFSET ?",
            tuple(args) + (limit, offset)).fetchall()
        summary = db.execute("""
          SELECT COALESCE(SUM(CASE WHEN status='draft' THEN 1 ELSE 0 END),0) AS draft,
                 COALESCE(SUM(CASE WHEN status='issued' THEN 1 ELSE 0 END),0) AS issued,
                 COALESCE(SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END),0) AS paid,
                 COALESCE(SUM(CASE WHEN status='void' THEN 1 ELSE 0 END),0) AS void,
                 COALESCE(SUM(CASE WHEN status='paid' THEN total_yen ELSE 0 END),0) AS paid_total,
                 COALESCE(SUM(CASE WHEN status='issued' AND due_date<>'' AND due_date<?
                               THEN 1 ELSE 0 END),0) AS overdue,
                 COALESCE(SUM(CASE WHEN status='issued' AND due_date<>'' AND due_date<?
                               THEN total_yen ELSE 0 END),0) AS overdue_total
          FROM invoices
        """, (today, today)).fetchone()
        stripe_summary = stripe_state.summary(db)
    return {"items": [dict(row) for row in rows], "total": total, "page": max(1, page),
            "limit": limit, "summary": {**dict(summary), "stripe": stripe_summary},
            "sort": sort if sort in INVOICE_SORTS else "",
            "stripe": stripe if stripe in STRIPE_FILTERS else "",
            "overdue": bool(overdue)}


# ---------------------------------------------------------------------------
# Cancellations and customer notes (stored locally in the CRM)
# ---------------------------------------------------------------------------
@app.get("/api/cancellations")
def cancellations(request: Request, status: str = "", tenant_id: int = 0) -> dict:
    _require(request)
    today = crm_time.today_jst().isoformat()
    where, args = [], []
    if status in CANCELLATION_LABELS:
        where.append("c.status=?")
        args.append(status)
    if tenant_id:
        where.append("c.tenant_id=?")
        args.append(tenant_id)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    month = today[:7]
    with closing(connect()) as db:
        rows = db.execute(f"""
          SELECT c.*, COALESCE(t.name, '') AS tenant_name, COALESCE(t.slug, '') AS tenant_slug
          FROM cancellations c LEFT JOIN tenants t ON t.tenant_id=c.tenant_id{clause}
          ORDER BY CASE c.status WHEN 'scheduled' THEN 0 WHEN 'done' THEN 1 ELSE 2 END,
                   CASE WHEN c.status='scheduled' THEN c.effective_date END ASC,
                   c.effective_date DESC, c.id DESC
        """, tuple(args)).fetchall()
        # Keep the page metrics global: filtering the table must not make a
        # scheduled cancellation look absent (and re-enable a conflicting
        # restore action).
        totals = db.execute("""
          SELECT COALESCE(SUM(CASE WHEN status='scheduled' THEN 1 ELSE 0 END),0) AS scheduled,
                 COALESCE(SUM(CASE WHEN status='done' THEN 1 ELSE 0 END),0) AS done,
                 COALESCE(SUM(CASE WHEN status='withdrawn' THEN 1 ELSE 0 END),0) AS withdrawn,
                 COALESCE(SUM(CASE WHEN status='done' AND substr(effective_date,1,7)=?
                              THEN 1 ELSE 0 END),0) AS done_this_month
          FROM cancellations
        """, (month,)).fetchone()
    items = []
    for row in rows:
        item = dict(row)
        item["due"] = item["status"] == "scheduled" and item["effective_date"] < today
        items.append(item)
    summary = dict(totals)
    return {"items": items, "summary": summary, "today": today,
            "status": status if status in CANCELLATION_LABELS else "", "tenant_id": tenant_id}


@app.post("/api/cancellations")
def create_cancellation(payload: CancellationIn, request: Request) -> dict:
    session = _require(request, write=True)
    effective = _cancel_date(payload.effective_date)
    now = _now()
    with closing(connect()) as db:
        if not db.execute("SELECT 1 FROM tenants WHERE tenant_id=?", (payload.tenant_id,)).fetchone():
            raise HTTPException(404, "契約先が見つかりません")
        if db.execute("SELECT 1 FROM cancellations WHERE tenant_id=? AND status='scheduled'",
                      (payload.tenant_id,)).fetchone():
            raise HTTPException(409, "この契約先にはすでに解約予定があります")
        try:
            cursor = db.execute(
                "INSERT INTO cancellations (tenant_id, effective_date, reason, note, status, "
                "created_at, updated_at, created_by) VALUES (?,?,?,?,'scheduled',?,?,?)",
                (payload.tenant_id, effective, payload.reason.strip(), payload.note.strip(),
                 now, now, _actor(session)))
            db.commit()
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "この契約先にはすでに解約予定があります") from exc
        item = _cancel_item(db, cursor.lastrowid)
    return {"ok": True, "item": item}


@app.post("/api/cancellations/{cancel_id}/status")
def update_cancellation(cancel_id: int, payload: CancellationStatusIn, request: Request) -> dict:
    _require(request, write=True)
    with closing(connect()) as db:
        row = db.execute("SELECT tenant_id FROM cancellations WHERE id=?", (cancel_id,)).fetchone()
        if not row:
            raise HTTPException(404, "解約予定が見つかりません")
        if payload.status == "scheduled":
            other = db.execute(
                "SELECT 1 FROM cancellations WHERE tenant_id=? AND status='scheduled' AND id<>?",
                (row["tenant_id"], cancel_id)).fetchone()
            if other:
                raise HTTPException(409, "この契約先にはすでに解約予定があります")
        db.execute("UPDATE cancellations SET status=?, updated_at=? WHERE id=?",
                   (payload.status, _now(), cancel_id))
        db.commit()
        item = _cancel_item(db, cancel_id)
    return {"ok": True, "item": item}


@app.delete("/api/cancellations/{cancel_id}")
def delete_cancellation(cancel_id: int, request: Request) -> dict:
    _require(request, write=True)
    with closing(connect()) as db:
        cursor = db.execute("DELETE FROM cancellations WHERE id=?", (cancel_id,))
        db.commit()
    if not cursor.rowcount:
        raise HTTPException(404, "解約予定が見つかりません")
    return {"ok": True}


@app.post("/api/tenants/{tenant_id}/notes")
def add_tenant_note(tenant_id: int, payload: NoteIn, request: Request) -> dict:
    session = _require(request, write=True)
    body = payload.body.strip()
    if not body:
        raise HTTPException(422, "メモを入力してください")
    with closing(connect()) as db:
        if not db.execute("SELECT 1 FROM tenants WHERE tenant_id=?", (tenant_id,)).fetchone():
            raise HTTPException(404, "契約先が見つかりません")
        cursor = db.execute(
            "INSERT INTO tenant_notes (tenant_id, body, created_at, created_by) VALUES (?,?,?,?)",
            (tenant_id, body, _now(), _actor(session)))
        db.commit()
        item = dict(db.execute("SELECT * FROM tenant_notes WHERE id=?", (cursor.lastrowid,)).fetchone())
    return {"ok": True, "item": item}


@app.delete("/api/tenants/{tenant_id}/notes/{note_id}")
def delete_tenant_note(tenant_id: int, note_id: int, request: Request) -> dict:
    _require(request, write=True)
    with closing(connect()) as db:
        cursor = db.execute("DELETE FROM tenant_notes WHERE id=? AND tenant_id=?", (note_id, tenant_id))
        db.commit()
    if not cursor.rowcount:
        raise HTTPException(404, "メモが見つかりません")
    return {"ok": True}


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
def _csv_cell(value) -> str:
    """Neutralise spreadsheet formula injection (CWE-1236) in exported cells."""
    text = "" if value is None else str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def _csv_response(rows: list, header: list, filename: str) -> StreamingResponse:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([_csv_cell(cell) for cell in header])
    writer.writerows([[_csv_cell(cell) for cell in row] for row in rows])
    return StreamingResponse(
        iter([("\ufeff" + buffer.getvalue()).encode("utf-8")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{urllib.parse.quote(filename)}"'},
    )


@app.get("/api/export/licenses.csv")
def export_licenses(request: Request, q: str = "", state: str = "", tenant_id: int = 0) -> StreamingResponse:
    """Same filters as the licence list, so a filtered screen exports as seen."""
    _require(request)
    needle = (q or "").strip().lower()
    where, args = [], []
    if state in LICENSE_STATES:
        where.append("l.state=?")
        args.append(state)
    if tenant_id:
        where.append("l.tenant_id=?")
        args.append(int(tenant_id))
    if needle:
        where.append("(CAST(l.license_id AS TEXT) LIKE ? OR l.label LIKE ? OR t.name LIKE ? OR t.slug LIKE ?)")
        args.extend([f"%{needle}%"] * 4)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    args = tuple(args)
    with closing(connect()) as db:
        rows = db.execute(
            "SELECT l.*, t.name AS tenant_name FROM licenses l LEFT JOIN tenants t ON t.tenant_id=l.tenant_id "
            + clause + " ORDER BY t.name, l.license_id", args).fetchall()
    data = [[row["tenant_name"] or "", row["license_id"], row["label"], STATE_LABELS.get(row["state"], row["state"]),
             row["max_devices"], row["active_sessions"], row["expires_at"] or "", row["created_at"] or ""]
            for row in rows]
    suffix = f"-{STATE_LABELS.get(state, state)}" if state in LICENSE_STATES else ""
    if tenant_id:
        suffix += f"-tenant{int(tenant_id)}"
    filename = f"TUTIライセンス{suffix}.csv"
    return _csv_response(data, ["契約先", "ライセンスID", "ラベル", "状態", "端末上限", "接続中端末", "有効期限", "発行日"],
                         filename)


@app.get("/api/export/invoices.csv")
def export_invoices(request: Request, status: str = "", tenant_id: int = 0, stripe: str = "",
                    q: str = "", overdue: int = 0) -> StreamingResponse:
    """Same filters as the invoice list, so a filtered screen exports as seen.

    Stripe columns are included because the list shows them: an operator
    reconciling payouts should not have to open the UI to learn why an invoice
    is still open.
    """
    _require(request)
    today = crm_time.today_jst().isoformat()
    where, args = [], []
    if status in INVOICE_LABELS:
        where.append("i.status=?")
        args.append(status)
    if tenant_id:
        where.append("i.tenant_id=?")
        args.append(int(tenant_id))
    if overdue:
        where.append("i.status='issued' AND i.due_date<>'' AND i.due_date<?")
        args.append(today)
    if stripe in STRIPE_FILTERS:
        values = STRIPE_FILTERS[stripe]
        where.append("i.stripe_status IN (" + ",".join("?" * len(values)) + ")")
        args.extend(values)
    needle = (q or "").strip().lower()
    if needle:
        where.append("(i.invoice_number LIKE ? OR i.customer_name LIKE ? OR t.slug LIKE ?)")
        args.extend([f"%{needle}%"] * 3)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with closing(connect()) as db:
        rows = db.execute(
            "SELECT i.*, t.name AS tenant_name FROM invoices i LEFT JOIN tenants t ON t.tenant_id=i.tenant_id "
            f"{clause} ORDER BY i.billing_period DESC, i.invoice_id DESC", tuple(args)).fetchall()
    data = [[row["tenant_name"] or row["customer_name"], row["invoice_number"], row["billing_period"], row["total_yen"],
             INVOICE_LABELS.get(row["status"], row["status"]), row["issue_date"] or "", row["due_date"] or "",
             stripe_state.STATUS_LABELS.get(row["stripe_status"], row["stripe_status"] or ""),
             stripe_state.FAILURE_LABELS.get(row["stripe_failure"], row["stripe_failure"] or ""),
             crm_time.to_jst(row["stripe_updated_at"])]
            for row in rows]
    suffix = f"-{INVOICE_LABELS.get(status, status)}" if status in INVOICE_LABELS else ""
    if tenant_id:
        suffix += f"-tenant{int(tenant_id)}"
    if stripe in STRIPE_FILTERS:
        suffix += f"-{stripe}"
    if overdue:
        suffix += "-overdue"
    return _csv_response(data, ["契約先", "請求番号", "対象月", "金額", "状態", "発行日", "支払期限",
                                "決済状態", "決済失敗理由", "決済更新 (JST)"],
                         f"TUTI請求書{suffix}.csv")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
