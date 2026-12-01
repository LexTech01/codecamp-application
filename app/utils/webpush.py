"""Helpers for opt-in admin browser push notifications."""
import hashlib
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from flask import current_app
from app import db
from kombu.exceptions import OperationalError

log = logging.getLogger("cellusys.webpush")

_ALLOWED_PUSH_HOSTS = (
    "fcm.googleapis.com",
    "push.services.mozilla.com",
    "notify.windows.com",
    "web.push.apple.com",
)


def is_push_configured():
    """Return whether the server has the key material required to deliver push."""
    return bool(
        current_app.config.get("VAPID_PUBLIC_KEY")
        and current_app.config.get("VAPID_PRIVATE_KEY")
        and current_app.config.get("VAPID_SUBJECT")
    )


def endpoint_hash(endpoint):
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def valid_push_endpoint(endpoint):
    """Restrict browser-supplied push URLs to HTTPS push-service hosts."""
    if not isinstance(endpoint, str) or len(endpoint) > 2048:
        return False
    try:
        parsed = urlsplit(endpoint)
        host = (parsed.hostname or "").lower().rstrip(".")
        return (
            parsed.scheme == "https"
            and parsed.port in (None, 443)
            and not parsed.username
            and not parsed.password
            and parsed.fragment == ""
            and any(host == allowed or host.endswith("." + allowed) for allowed in _ALLOWED_PUSH_HOSTS)
        )
    except ValueError:
        return False


def enqueue_push(notification_ids):
    """Queue committed notifications; the reminder sweep recovers broker outages."""
    from sqlalchemy import or_

    from app.models.notification import Notification
    from app.tasks.push import send_push_notification

    if not notification_ids:
        return
    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(minutes=15)
    rows = Notification.query.filter(
        Notification.id.in_(notification_ids),
        Notification.push_requested.is_(True),
        or_(
            Notification.push_status == "pending",
            (
                Notification.push_status.in_(("queued", "retrying", "sending"))
                & (Notification.push_updated_at < stale_before)
            ),
        ),
    ).all()
    queued_ids = [row.id for row in rows]
    for row in rows:
        row.push_status = "queued"
        row.push_updated_at = now
    if rows:
        db.session.commit()

    for notification_id in queued_ids:
        try:
            send_push_notification.delay(notification_id)
        except (OperationalError, OSError):
            log.exception(
                "Could not queue browser push for notification %s; the next sweep will retry",
                notification_id,
            )
            Notification.query.filter_by(
                id=notification_id,
                push_status="queued",
            ).update({
                "push_status": "pending",
                "push_updated_at": datetime.now(timezone.utc),
            })
            db.session.commit()
