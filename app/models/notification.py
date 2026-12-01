"""User notifications."""
from datetime import datetime, timezone
from app import db


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text)
    link = db.Column(db.String(255))
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    dedupe_key = db.Column(db.String(200), unique=True, nullable=True)
    push_requested = db.Column(db.Boolean, nullable=False, default=False)
    push_status = db.Column(db.String(20), nullable=False, default="not_requested")
    push_attempts = db.Column(db.Integer, nullable=False, default=0)
    push_error = db.Column(db.String(500))
    push_updated_at = db.Column(db.DateTime(timezone=True))
    # Subscription IDs that have already received a push, plus permanent
    # failures. This lets retries target only devices that still need delivery.
    push_completed_subscription_ids = db.Column(db.JSON, nullable=False, default=list)
    push_failed_subscription_ids = db.Column(db.JSON, nullable=False, default=list)
