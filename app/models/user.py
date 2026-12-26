"""User model with authentication support."""
import hashlib
import secrets
from datetime import datetime, timezone, timedelta
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash
from app import db

DEFAULT_AVATAR = "default-avatar.svg"
GENDER_AVATARS = {
    "female": ("avatar-female-1.webp", "avatar-female-2.webp"),
    "male": ("avatar-male-1.webp", "avatar-male-2.webp"),
}
DEFAULT_AVATARS = frozenset(
    (DEFAULT_AVATAR, *GENDER_AVATARS["female"], *GENDER_AVATARS["male"])
)


def _hash_reset_token(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def find_user_by_reset_token(raw):
    """Look up a user by a raw reset token (stored hashed)."""
    return User.query.filter_by(
        reset_token_hash=_hash_reset_token(raw)
    ).first()


def find_user_by_email_confirm_token(raw):
    """Look up a user by a raw email-confirmation token (stored hashed)."""
    return User.query.filter_by(
        email_confirm_token_hash=_hash_reset_token(raw)
    ).first()


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    first_name = db.Column(db.String(80), nullable=False)
    last_name = db.Column(db.String(80), nullable=False)
    role = db.Column(db.String(20), default="student")
    phone = db.Column(db.String(30))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    deactivated_at = db.Column(db.DateTime, nullable=True)
    deactivated_reason = db.Column(db.String(255), nullable=True)
    avatar = db.Column(db.String(255), default="default-avatar.svg")
    bio = db.Column(db.Text)
    theme = db.Column(db.String(10), default="dark")
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    reset_token_hash = db.Column(db.String(64), unique=True, index=True, nullable=True)
    reset_token_expires_at = db.Column(db.DateTime, nullable=True)

    # Bumped on password reset / email change to invalidate all existing
    # sessions (see load_user in app/__init__.py).
    session_version = db.Column(db.Integer, default=1, nullable=False)

    # Pending email change — applied only after the new address is confirmed.
    pending_email = db.Column(db.String(120), nullable=True)
    email_confirm_token_hash = db.Column(db.String(64), nullable=True, index=True)
    email_confirm_expires_at = db.Column(db.DateTime, nullable=True)

    application = db.relationship("Application", backref="user", uselist=False, lazy=True)
    notifications = db.relationship("Notification", backref="user", lazy="dynamic")
    test_attempts = db.relationship("TestAttempt", backref="user", lazy="dynamic")
    interview_bookings = db.relationship("InterviewBooking", backref="candidate", lazy="dynamic")
    interviewer_profile = db.relationship("InterviewerProfile", backref="user", uselist=False)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password, method="pbkdf2:sha256")

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def avatar_for_gender(self, gender=None):
        stored_avatar = self.avatar or DEFAULT_AVATAR
        if stored_avatar not in DEFAULT_AVATARS:
            return stored_avatar

        if gender is None and self.application:
            gender = self.application.gender
        choices = GENDER_AVATARS.get((gender or "").strip().casefold())
        if choices:
            return choices[(self.id or 0) % len(choices)]
        return DEFAULT_AVATAR

    @property
    def profile_avatar(self):
        return self.avatar_for_gender()

    def generate_reset_token(self):
        raw = secrets.token_urlsafe(48)
        self.reset_token_hash = _hash_reset_token(raw)
        self.reset_token_expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
        return raw

    @property
    def reset_token_valid(self):
        if not self.reset_token_hash or not self.reset_token_expires_at:
            return False
        expires = self.reset_token_expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) < expires

    def clear_reset_token(self):
        self.reset_token_hash = None
        self.reset_token_expires_at = None

    def generate_email_confirm_token(self):
        raw = secrets.token_urlsafe(48)
        self.email_confirm_token_hash = _hash_reset_token(raw)
        self.email_confirm_expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
        return raw

    def clear_email_confirm_token(self):
        self.email_confirm_token_hash = None
        self.email_confirm_expires_at = None
        self.pending_email = None

    @property
    def email_confirm_valid(self):
        if not self.email_confirm_token_hash or not self.email_confirm_expires_at:
            return False
        expires = self.email_confirm_expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) < expires

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def is_admin(self):
        return self.role == "admin"

    def __repr__(self):
        return f"<User {self.email}>"
