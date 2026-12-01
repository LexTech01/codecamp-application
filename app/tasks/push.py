"""Delivery task for opted-in browser push notifications."""
import json
import logging
from datetime import datetime, timedelta, timezone

from flask import current_app
from requests.exceptions import RequestException

from app import db
from app.celery_app import celery
from app.models.notification import Notification
from app.models.push_subscription import PushSubscription
from app.models.user import User

log = logging.getLogger("cellusys.push")


def _now_utc():
    return datetime.now(timezone.utc)


def _as_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _push_error(exc):
    status_code = getattr(exc, "status_code", None)
    if status_code is not None:
        return f"Push service returned HTTP {status_code}.", status_code
    return "Push service could not be reached.", None


def _send_payload(subscription, payload):
    try:
        from pywebpush import WebPushException, webpush
    except ImportError as exc:
        raise PushDeliveryError(
            "The Web Push delivery dependency could not be loaded."
        ) from exc

    try:
        return webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=payload,
            vapid_private_key=current_app.config["VAPID_PRIVATE_KEY"],
            vapid_claims={"sub": current_app.config["VAPID_SUBJECT"]},
            ttl=3600,
            timeout=10,
        )
    except WebPushException as exc:
        error, status_code = _push_error(exc)
        raise PushDeliveryError(error, status_code) from exc
    except RequestException as exc:
        raise PushDeliveryError("Push service could not be reached.") from exc


class PushDeliveryError(Exception):
    """A push delivery failure with an optional push-service HTTP status."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


@celery.task(bind=True, name="app.tasks.push.send_push_notification", max_retries=3)
def send_push_notification(self, notification_id):
    """Deliver one notification to all of its user's active browser subscriptions."""
    now = _now_utc()
    notification = (
        Notification.query.filter_by(id=notification_id).with_for_update().first()
    )
    if notification is None or not notification.push_requested:
        return {"skipped": "not requested"}
    if notification.push_status in ("sent", "skipped", "failed", "not_requested"):
        return {"skipped": notification.push_status}
    if (
        notification.push_status == "sending"
        and notification.push_updated_at
        and _as_utc(notification.push_updated_at) > now - timedelta(minutes=15)
    ):
        return {"skipped": "already sending"}
    if (
        notification.push_status == "retrying"
        and getattr(self.request, "retries", 0) == 0
        and notification.push_updated_at
        and _as_utc(notification.push_updated_at) > now - timedelta(minutes=15)
    ):
        return {"skipped": "retry already queued"}
    if notification.push_attempts >= 3:
        notification.push_status = "failed"
        notification.push_error = "Maximum delivery attempts reached."
        notification.push_updated_at = now
        db.session.commit()
        return {"failed": "maximum attempts reached"}
    if not (
        current_app.config.get("VAPID_PUBLIC_KEY")
        and current_app.config.get("VAPID_PRIVATE_KEY")
        and current_app.config.get("VAPID_SUBJECT")
    ):
        notification.push_status = "skipped"
        notification.push_error = "VAPID configuration is incomplete."
        notification.push_updated_at = now
        db.session.commit()
        return {"skipped": "push is not configured"}

    notification.push_status = "sending"
    notification.push_attempts += 1
    notification.push_updated_at = now
    db.session.commit()

    user = db.session.get(User, notification.user_id)
    if user is None or not user.is_active or user.role not in ("admin", "student"):
        notification.push_status = "skipped"
        notification.push_error = "The notification recipient is not an active admin or student."
        notification.push_updated_at = _now_utc()
        db.session.commit()
        return {"skipped": "recipient is not an active admin"}

    completed_ids = set(notification.push_completed_subscription_ids or [])
    failed_ids = set(notification.push_failed_subscription_ids or [])
    subscriptions = PushSubscription.query.filter_by(user_id=user.id).all()
    subscriptions = [s for s in subscriptions if s.id not in completed_ids]
    if not subscriptions and not completed_ids:
        notification.push_status = "skipped"
        notification.push_error = "No browser subscriptions are registered."
        notification.push_updated_at = _now_utc()
        db.session.commit()
        return {"skipped": "no subscriptions"}

    link = notification.link or (
        "/admin/dashboard" if user.role == "admin" else "/student/dashboard"
    )
    if not link.startswith("/") or link.startswith("//"):
        link = "/admin/dashboard"
    delivered = 0
    expired = 0
    transient_errors = []
    permanent_errors = []

    # Tag lets browsers collapse a duplicate if the provider accepted a send
    # but the worker lost its response before recording success.
    payload = json.dumps({
        "title": notification.title[:120],
        "body": (notification.message or "")[:300],
        "url": link,
        "tag": f"cellusys-notification-{notification.id}",
    })

    for candidate in subscriptions:
        # Recheck ownership under a row lock. A browser can transfer a shared
        # endpoint to another account between task enqueue and delivery.
        subscription = (
            PushSubscription.query.filter_by(id=candidate.id, user_id=user.id)
            .with_for_update().first()
        )
        if subscription is None:
            continue
        try:
            _send_payload(subscription, payload)
            delivered += 1
            completed_ids.add(subscription.id)
            notification.push_completed_subscription_ids = sorted(completed_ids)
            db.session.commit()
        except PushDeliveryError as exc:
            error, status_code = str(exc), exc.status_code
            if status_code in (404, 410):
                db.session.delete(subscription)
                expired += 1
                completed_ids.add(subscription.id)
            elif status_code is None or status_code in (408, 425, 429) or status_code >= 500:
                transient_errors.append(error)
            else:
                permanent_errors.append(error)
                completed_ids.add(subscription.id)
                failed_ids.add(subscription.id)
        except (TypeError, ValueError):
            permanent_errors.append("Push payload or VAPID configuration is invalid.")
            completed_ids.add(subscription.id)
            failed_ids.add(subscription.id)

        notification.push_completed_subscription_ids = sorted(completed_ids)
        notification.push_failed_subscription_ids = sorted(failed_ids)
        db.session.commit()

    notification.push_updated_at = _now_utc()
    notification.push_failed_subscription_ids = sorted(failed_ids)
    if transient_errors and notification.push_attempts < 3:
        notification.push_status = "retrying"
        notification.push_error = "; ".join(transient_errors + permanent_errors)[:500]
        db.session.commit()
        raise self.retry(
            exc=RuntimeError("Temporary browser push delivery failure."),
            countdown=60 * notification.push_attempts,
        )
    if transient_errors:
        notification.push_status = "failed"
        notification.push_error = "; ".join(transient_errors + permanent_errors)[:500]
    elif failed_ids:
        notification.push_status = "failed"
        notification.push_error = "; ".join(permanent_errors)[:500] or "Some devices rejected the notification."
    elif delivered or completed_ids:
        notification.push_status = "sent"
        notification.push_error = None
    else:
        notification.push_status = "skipped"
        notification.push_error = (
            "Expired browser subscriptions were removed."
            if expired
            else "No browser subscriptions accepted the notification."
        )
    db.session.commit()
    if delivered:
        return {"sent": delivered, "expired": expired}
    if notification.push_status == "failed":
        log.error("Push notification %s failed: %s", notification_id, notification.push_error)
        return {"failed": notification.push_error}
    return {"skipped": notification.push_status, "expired": expired}
