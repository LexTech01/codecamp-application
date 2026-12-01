"""Admin browser-push subscription endpoints."""
import base64
import binascii
import re
from datetime import datetime, timezone

from flask import current_app, jsonify, request
from flask_login import current_user, login_required

from app import db, limiter
from app.models.push_subscription import PushSubscription
from app.routes.admin import admin_bp
from app.utils.decorators import admin_required
from app.utils.webpush import endpoint_hash, is_push_configured, valid_push_endpoint

_BASE64URL = re.compile(r"^[A-Za-z0-9_-]+$")


def _valid_key(value, expected_length):
    if not isinstance(value, str) or not _BASE64URL.fullmatch(value):
        return False
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        return False
    return len(decoded) == expected_length


@admin_bp.route("/push/config")
@login_required
@admin_required
def push_config():
    enabled = is_push_configured()
    return jsonify({
        "enabled": enabled,
        "public_key": current_app.config["VAPID_PUBLIC_KEY"] if enabled else "",
        "subscription_count": PushSubscription.query.filter_by(
            user_id=current_user.id
        ).count(),
    })


@admin_bp.route("/push/subscriptions", methods=["POST"])
@login_required
@admin_required
@limiter.limit("30 per hour")
def save_push_subscription():
    if not is_push_configured():
        return jsonify({"error": "Browser push is not configured on this server."}), 503
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "A subscription object is required."}), 400
    endpoint = data.get("endpoint")
    keys = data.get("keys")
    if not valid_push_endpoint(endpoint):
        return jsonify({"error": "The browser push endpoint is invalid."}), 400
    if not isinstance(keys, dict):
        return jsonify({"error": "Subscription keys are required."}), 400
    p256dh = keys.get("p256dh")
    auth = keys.get("auth")
    if not _valid_key(p256dh, 65) or not _valid_key(auth, 16):
        return jsonify({"error": "The browser push keys are invalid."}), 400

    hashed_endpoint = endpoint_hash(endpoint)
    subscription = PushSubscription.query.filter_by(
        endpoint_hash=hashed_endpoint
    ).first()
    now = datetime.now(timezone.utc)
    if subscription is not None and subscription.user_id != current_user.id:
        return jsonify({"error": "This browser subscription is already in use."}), 409
    if subscription is None:
        subscription = PushSubscription(
            endpoint=endpoint,
            endpoint_hash=hashed_endpoint,
            p256dh=p256dh,
            auth=auth,
            user_id=current_user.id,
            created_at=now,
        )
        db.session.add(subscription)
    else:
        subscription.endpoint = endpoint
        subscription.p256dh = p256dh
        subscription.auth = auth
        subscription.user_id = current_user.id
    subscription.updated_at = now
    db.session.commit()
    return jsonify({"success": True})


@admin_bp.route("/push/subscriptions", methods=["DELETE"])
@login_required
@admin_required
@limiter.limit("30 per hour")
def remove_push_subscription():
    data = request.get_json(silent=True)
    endpoint = data.get("endpoint") if isinstance(data, dict) else None
    if not valid_push_endpoint(endpoint):
        return jsonify({"error": "The browser push endpoint is invalid."}), 400
    subscription = PushSubscription.query.filter_by(
        endpoint_hash=endpoint_hash(endpoint),
        user_id=current_user.id,
    ).first()
    if subscription is not None:
        db.session.delete(subscription)
        db.session.commit()
    return jsonify({"success": True})
