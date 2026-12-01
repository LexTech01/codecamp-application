"""Outbound pipeline effects: audit-log rows and notifications.

These helpers append model rows to the current session (``ActivityLog`` and
``Notification``). They never commit — the caller owns the commit and the
``StaleDataError`` retry around it. This keeps the commit boundary inside the
routes and lets several side effects share one transaction.

Email is a separate concern: see :mod:`app.utils.email` (the single remote
seam) and :mod:`app.utils.messaging` (idempotent claims for scheduled sends).
"""
from datetime import datetime, timezone

from app import db
from app.models.activity import ActivityLog
from app.models.notification import Notification
from app.utils.webpush import is_push_configured


def log(user_id, action, details=None):
    """Append an audit-log entry to the session."""
    db.session.add(ActivityLog(user_id=user_id, action=action, details=details))


def notify(user_id, title, message, link=None, *, push=False, dedupe_key=None):
    """Append a notification row to the session."""
    push_requested = bool(push and is_push_configured())
    notif = Notification(
        user_id=user_id,
        title=title,
        message=message,
        link=link,
        dedupe_key=dedupe_key,
        push_requested=push_requested,
        push_status="pending" if push_requested else "not_requested",
        push_updated_at=datetime.now(timezone.utc) if push_requested else None,
    )
    db.session.add(notif)
    return notif


def transition(user_id, *, action, details=None, title=None, message=None, link=None, push=False, dedupe_key=None):
    """Record one pipeline transition: an audit entry plus an optional notice.

    Appends the audit log for ``action`` and, when ``title``/``message`` are
    given, also appends a notification for ``user_id``. Nothing is committed.
    """
    log(user_id, action, details)
    if title or message:
        return notify(user_id, title, message, link, push=push, dedupe_key=dedupe_key)
    return None