"""Expiry notifications for TUTI CRM (Slack webhook and/or SMTP email).

Thresholds and channels come from the environment:

    CRM_EXPIRY_WARN_DAYS        days ahead to warn about (default 30)
    CRM_ALERT_SLACK_WEBHOOK     Slack incoming webhook URL
    CRM_ALERT_EMAIL_TO          comma separated recipients
    CRM_SMTP_HOST / CRM_SMTP_PORT / CRM_SMTP_USER / CRM_SMTP_PASSWORD
    CRM_SMTP_FROM               sender address (defaults to CRM_SMTP_USER)
    CRM_SMTP_TLS                "1" forces STARTTLS (port 587 does it automatically)
    CRM_ALERT_MIN_INTERVAL_HOURS  minimum hours between identical alerts (default 24)

Notifications are throttled by a fingerprint of the licence set, so a sync every
few minutes does not spam the channel, while a new expiring licence still alerts.
"""

from __future__ import annotations

import hashlib
import json
import os
import smtplib
import sqlite3
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request

import crm_time
from datetime import date, timedelta
from email.message import EmailMessage
from typing import Callable, Optional

DEFAULT_WARN_DAYS = 30
DEFAULT_MIN_INTERVAL_HOURS = 24
HTTP_TIMEOUT_SECONDS = 10
SMTP_TIMEOUT_SECONDS = 15


_INFLIGHT = threading.Lock()


class NotifyError(Exception):
    """A channel failed; the message is safe to show to an operator."""


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(str(os.environ.get(name) or default))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def settings() -> dict:
    recipients = [item.strip() for item in str(os.environ.get("CRM_ALERT_EMAIL_TO") or "").split(",") if item.strip()]
    return {
        "warn_days": _int_env("CRM_EXPIRY_WARN_DAYS", DEFAULT_WARN_DAYS, 1, 365),
        "slack_webhook": str(os.environ.get("CRM_ALERT_SLACK_WEBHOOK") or "").strip(),
        "email_to": recipients,
        "smtp_host": str(os.environ.get("CRM_SMTP_HOST") or "").strip(),
        "smtp_port": _int_env("CRM_SMTP_PORT", 587, 1, 65535),
        "smtp_user": str(os.environ.get("CRM_SMTP_USER") or "").strip(),
        "smtp_password": str(os.environ.get("CRM_SMTP_PASSWORD") or ""),
        "smtp_from": str(os.environ.get("CRM_SMTP_FROM") or "").strip(),
        "smtp_tls": str(os.environ.get("CRM_SMTP_TLS") or "") == "1",
        "min_interval_hours": _int_env("CRM_ALERT_MIN_INTERVAL_HOURS", DEFAULT_MIN_INTERVAL_HOURS, 1, 24 * 30),
    }


def channels(config: Optional[dict] = None) -> dict:
    config = config or settings()
    return {
        "slack": bool(config["slack_webhook"]),
        "email": bool(config["email_to"] and config["smtp_host"]),
    }


def collect(connection: sqlite3.Connection, warn_days: int) -> dict:
    """Return licences expiring within the threshold plus already expired ones."""
    today_date = crm_time.today_jst()
    horizon = (today_date + timedelta(days=warn_days)).isoformat()
    rows = connection.execute(
        """
        SELECT l.license_id, l.label, l.state, l.expires_at, t.name AS tenant_name, t.tenant_id
        FROM licenses l LEFT JOIN tenants t ON t.tenant_id = l.tenant_id
        WHERE l.expires_at <> ''
          AND l.state IN ('active', 'expiring', 'expired')
          AND date(l.expires_at, '+9 hours') <= ?
        ORDER BY l.expires_at, l.tenant_id, l.license_id
        """,
        (horizon,),
    ).fetchall()
    expiring, expired = [], []
    for row in rows:
        item = dict(row)
        # Compare JST calendar days: a licence expiring 20:00Z on the 30th is
        # already the 1st for the operator, so it must not warn a day late.
        expires_date = crm_time.jst_date(item.get("expires_at"))
        if expires_date is None:
            continue
        if expires_date < today_date:
            expired.append(item)
        else:
            expiring.append(item)
    return {"expiring": expiring, "expired": expired, "horizon": horizon, "warn_days": warn_days}


def fingerprint(items: dict) -> str:
    parts = [f"{row['license_id']}:{str(row.get('expires_at') or '')[:10]}" for row in items["expiring"]]
    parts += [f"!{row['license_id']}:{str(row.get('expires_at') or '')[:10]}" for row in items["expired"]]
    payload = "|".join(sorted(parts)) + f"#{items['warn_days']}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compose(items: dict) -> tuple[str, str]:
    expiring, expired = items["expiring"], items["expired"]
    today_date = crm_time.today_jst()
    subject = f"[TUTI CRM] 期限間近 {len(expiring)}件 / 期限切れ {len(expired)}件"
    lines = []
    if expiring:
        lines.append(f"■ {items['warn_days']}日以内に期限を迎えるライセンス: {len(expiring)}件")
        for row in expiring:
            days = crm_time.days_until(row.get("expires_at"))
            expires_jst = crm_time.jst_date(row.get("expires_at"))
            lines.append(f"・{row.get('tenant_name') or '（不明）'} / #{row['license_id']} {row.get('label') or '（ラベルなし）'}"
                         f" — {expires_jst.isoformat() if expires_jst else ''}（残り {days}日）")
    if expired:
        if lines:
            lines.append("")
        lines.append(f"■ 期限切れ: {len(expired)}件")
        for row in expired:
            expires_jst = crm_time.jst_date(row.get("expires_at"))
            lines.append(f"・{row.get('tenant_name') or '（不明）'} / #{row['license_id']} {row.get('label') or '（ラベルなし）'}"
                         f" — {expires_jst.isoformat() if expires_jst else ''}")
    if not lines:
        lines.append("期限間近・期限切れのライセンスはありません。")
    lines.append("")
    lines.append("TUTI CRM の管理API同期結果に基づく自動通知です。")
    return subject, "\n".join(lines)


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def _validated_url(url: str) -> str:
    """Only allow an https webhook (http is tolerated for loopback testing)."""
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    if parsed.username or parsed.password or not parsed.hostname:
        raise NotifyError("Slack Webhook のURLが不正です")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTS):
        raise NotifyError("Slack Webhook は https:// のURLを指定してください")
    return url


def send_slack(webhook: str, text: str) -> None:
    _validated_url(webhook)
    body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        webhook,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "TUTI-CRM/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            response.read(1024)
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise NotifyError(f"Slack通知に失敗しました: {error}") from error


def send_email(config: dict, subject: str, text: str) -> None:
    sender = config["smtp_from"] or config["smtp_user"]
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(config["email_to"])
    message.set_content(text)
    port = config["smtp_port"]
    implicit_tls = port == 465
    starttls = config["smtp_tls"] or port == 587
    authenticate = bool(config["smtp_user"] and config["smtp_password"])
    if authenticate and not (implicit_tls or starttls):
        # Never put the SMTP password on the wire in clear text.
        raise NotifyError("SMTP認証にはSTARTTLS(587)またはSMTPS(465)が必要です（CRM_SMTP_TLS=1 で強制できます）")
    try:
        context = ssl.create_default_context()
        if implicit_tls:
            client = smtplib.SMTP_SSL(config["smtp_host"], port, timeout=SMTP_TIMEOUT_SECONDS, context=context)
        else:
            client = smtplib.SMTP(config["smtp_host"], port, timeout=SMTP_TIMEOUT_SECONDS)
        with client as smtp:
            smtp.ehlo()
            if starttls:
                smtp.starttls(context=context)
                smtp.ehlo()
            if authenticate:
                smtp.login(config["smtp_user"], config["smtp_password"])
            smtp.send_message(message)
    except (smtplib.SMTPException, OSError, ValueError) as error:
        raise NotifyError(f"メール通知に失敗しました: {error}") from error


def _state(connection: sqlite3.Connection) -> Optional[dict]:
    row = connection.execute(
        "SELECT last_sent_at, last_fingerprint FROM notification_state WHERE id=1"
    ).fetchone()
    return dict(row) if row else None


def _save_state(connection: sqlite3.Connection, sent_at: str, fingerprint_value: str, result: dict) -> None:
    connection.execute(
        "INSERT INTO notification_state (id, last_sent_at, last_fingerprint, last_result) VALUES (1,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET last_sent_at=excluded.last_sent_at, "
        "last_fingerprint=excluded.last_fingerprint, last_result=excluded.last_result",
        (sent_at, fingerprint_value, json.dumps(result, ensure_ascii=False)[:2000]),
    )
    connection.commit()


def notify_expiring(connection: sqlite3.Connection, force: bool = False) -> dict:
    """Send one alert when the licence set changed. Never raises."""
    config = settings()
    active = channels(config)
    items = collect(connection, config["warn_days"])
    counts = {"expiring": len(items["expiring"]), "expired": len(items["expired"])}
    if not counts["expiring"] and not counts["expired"]:
        return {"ok": True, "skipped": "nothing", "counts": counts}
    if not active["slack"] and not active["email"]:
        return {"ok": True, "skipped": "no_channels", "counts": counts}
    digest = fingerprint(items)
    state = _state(connection)
    if state and not force:
        same = str(state.get("last_fingerprint") or "") == digest
        last = str(state.get("last_sent_at") or "")
        if same and last:
            age = crm_time.seconds_since(last)
            elapsed = timedelta(days=1) if age is None else timedelta(seconds=age)
            if elapsed < timedelta(hours=config["min_interval_hours"]):
                return {"ok": True, "skipped": "throttled", "counts": counts}
    subject, text = compose(items)
    slack_text = subject + "\n\n" + text
    sent, errors = {}, []
    if active["slack"]:
        try:
            send_slack(config["slack_webhook"], slack_text)
            sent["slack"] = True
        except NotifyError as error:
            sent["slack"] = False
            errors.append(str(error))
    if active["email"]:
        try:
            send_email(config, subject, text)
            sent["email"] = True
        except NotifyError as error:
            sent["email"] = False
            errors.append(str(error))
    result = {"ok": not errors, "counts": counts, "sent": sent, "errors": errors}
    if any(sent.values()):
        _save_state(connection, crm_time.now_utc(), digest, result)
    return result


def notify_async(connect: Callable[[], sqlite3.Connection]) -> bool:
    """Trigger a notification pass off the request path when a channel exists."""
    if not any(channels().values()):
        return False

    if not _INFLIGHT.acquire(blocking=False):
        return False

    def worker() -> None:
        connection = None
        try:
            connection = connect()
            notify_expiring(connection)
        except Exception:
            pass
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
            _INFLIGHT.release()

    try:
        threading.Thread(target=worker, daemon=True).start()
        return True
    except Exception:
        _INFLIGHT.release()
        return False


def status(connection: sqlite3.Connection) -> dict:
    """Operator view of the notification configuration and last delivery."""
    config = settings()
    active = channels(config)
    items = collect(connection, config["warn_days"])
    state = _state(connection) or {}
    return {
        "configured": active,
        "warn_days": config["warn_days"],
        "min_interval_hours": config["min_interval_hours"],
        "counts": {"expiring": len(items["expiring"]), "expired": len(items["expired"])},
        "last_sent_at": state.get("last_sent_at", ""),
        "smtp_host": config["smtp_host"],
        "email_to_count": len(config["email_to"]),
    }
