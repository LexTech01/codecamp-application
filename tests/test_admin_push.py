"""Admin browser-push subscription and delivery tests."""
import json

from app import db
from app.models.notification import Notification
from app.models.push_subscription import PushSubscription
from app.models.user import User
from app.tasks.push import send_push_notification
from app.utils.webpush import endpoint_hash


def _create_user(app, email, role):
    with app.app_context():
        user = User(
            email=email,
            first_name="Push",
            last_name="Tester",
            role=role,
        )
        user.set_password("password123")
        db.session.add(user)
        db.session.commit()
        return user.id


def _login(client, user_id):
    with client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True
        session["_sess_v"] = 1


def test_push_config_is_admin_only_and_never_returns_private_key(client, app):
    admin_id = _create_user(app, "push-admin@test.com", "admin")
    student_id = _create_user(app, "push-student@test.com", "student")
    app.config.update(
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
        VAPID_SUBJECT="mailto:push@test.com",
    )

    assert client.get("/admin/push/config").status_code == 302
    _login(client, admin_id)
    response = client.get("/admin/push/config")

    assert response.status_code == 200
    assert response.get_json() == {
        "enabled": True,
        "public_key": "public-key",
        "subscription_count": 0,
    }
    assert b"private-key" not in response.data
    _login(client, student_id)
    assert client.get("/api/push/config").status_code == 200
    assert client.get("/api/push/config").get_json()["enabled"] is True


def test_push_control_hides_notification_settings_fetch_error(client):
    response = client.get("/static/js/admin-push.js")

    assert response.status_code == 200
    assert b"Could not check notification settings. Reload to try again." not in response.data


def test_student_can_register_and_remove_a_subscription(client, app):
    student_id = _create_user(app, "push-student-save@test.com", "student")
    app.config.update(
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
        VAPID_SUBJECT="mailto:push@test.com",
    )
    _login(client, student_id)
    subscription = {
        "endpoint": "https://fcm.googleapis.com/fcm/send/student-token",
        "keys": {"p256dh": "A" * 87, "auth": "B" * 22},
    }

    assert client.post("/api/push/subscriptions", json=subscription).status_code == 200
    with app.app_context():
        saved = PushSubscription.query.one()
        assert saved.user_id == student_id

    assert client.delete(
        "/api/push/subscriptions",
        json={"endpoint": subscription["endpoint"]},
    ).status_code == 200
    with app.app_context():
        assert PushSubscription.query.count() == 0


def test_admin_can_register_and_remove_a_valid_subscription(client, app):
    admin_id = _create_user(app, "push-save@test.com", "admin")
    app.config.update(
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
        VAPID_SUBJECT="mailto:push@test.com",
    )
    _login(client, admin_id)
    subscription = {
        "endpoint": "https://fcm.googleapis.com/fcm/send/subscription-token",
        "keys": {"p256dh": "A" * 87, "auth": "B" * 22},
    }

    response = client.post("/admin/push/subscriptions", json=subscription)

    assert response.status_code == 200
    with app.app_context():
        saved = PushSubscription.query.one()
        assert saved.user_id == admin_id
        assert saved.endpoint_hash == endpoint_hash(subscription["endpoint"])

    assert client.post("/admin/push/subscriptions", json=subscription).status_code == 200
    with app.app_context():
        assert PushSubscription.query.count() == 1

    response = client.delete(
        "/admin/push/subscriptions",
        json={"endpoint": subscription["endpoint"]},
    )
    assert response.status_code == 200
    with app.app_context():
        assert PushSubscription.query.count() == 0


def test_subscription_endpoint_rejects_non_push_hosts(client, app):
    admin_id = _create_user(app, "push-invalid@test.com", "admin")
    app.config.update(
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
        VAPID_SUBJECT="mailto:push@test.com",
    )
    _login(client, admin_id)

    response = client.post("/admin/push/subscriptions", json={
        "endpoint": "https://attacker.example/push",
        "keys": {"p256dh": "A" * 87, "auth": "B" * 22},
    })

    assert response.status_code == 400
    with app.app_context():
        assert PushSubscription.query.count() == 0


def test_admin_cannot_claim_another_admins_subscription(client, app):
    first_admin_id = _create_user(app, "push-owner@test.com", "admin")
    second_admin_id = _create_user(app, "push-claimant@test.com", "admin")
    endpoint = "https://fcm.googleapis.com/fcm/send/owned-subscription"
    with app.app_context():
        db.session.add(PushSubscription(
            user_id=first_admin_id,
            endpoint=endpoint,
            endpoint_hash=endpoint_hash(endpoint),
            p256dh="A" * 87,
            auth="B" * 22,
        ))
        db.session.commit()
    app.config.update(
        VAPID_PUBLIC_KEY="public-key",
        VAPID_PRIVATE_KEY="private-key",
        VAPID_SUBJECT="mailto:push@test.com",
    )
    _login(client, second_admin_id)

    response = client.post("/admin/push/subscriptions", json={
        "endpoint": endpoint,
        "keys": {"p256dh": "A" * 87, "auth": "B" * 22},
    })

    assert response.status_code == 409
    with app.app_context():
        saved = PushSubscription.query.one()
        assert saved.user_id == first_admin_id


def test_push_delivery_is_sent_once_without_network(monkeypatch, app):
    with app.app_context():
        app.config.update(
            VAPID_PUBLIC_KEY="public-key",
            VAPID_PRIVATE_KEY="private-key",
            VAPID_SUBJECT="mailto:push@test.com",
        )
        admin = User(
            email="push-delivery@test.com",
            first_name="Push",
            last_name="Admin",
            role="admin",
        )
        admin.set_password("password123")
        db.session.add(admin)
        db.session.flush()
        notification = Notification(
            user_id=admin.id,
            title="New Application",
            message="A new application is ready.",
            link="/admin/applicants",
            push_requested=True,
            push_status="pending",
        )
        endpoint = "https://fcm.googleapis.com/fcm/send/test-token"
        db.session.add_all([
            notification,
            PushSubscription(
                user_id=admin.id,
                endpoint=endpoint,
                endpoint_hash=endpoint_hash(endpoint),
                p256dh="A" * 87,
                auth="B" * 22,
            ),
        ])
        db.session.commit()
        notification_id = notification.id

    calls = []

    def fake_send(subscription, payload):
        calls.append((subscription.endpoint, json.loads(payload)))

    monkeypatch.setattr("app.tasks.push._send_payload", fake_send)

    with app.app_context():
        assert send_push_notification.run(notification_id) == {"sent": 1, "expired": 0}
        assert send_push_notification.run(notification_id) == {"skipped": "sent"}
        saved = db.session.get(Notification, notification_id)
        assert saved.push_status == "sent"
        assert saved.push_attempts == 1

    assert len(calls) == 1
    assert calls[0][1]["url"] == "/admin/applicants"


def test_push_delivery_removes_expired_subscription(monkeypatch, app):
    from app.tasks.push import PushDeliveryError

    with app.app_context():
        app.config.update(
            VAPID_PUBLIC_KEY="public-key",
            VAPID_PRIVATE_KEY="private-key",
            VAPID_SUBJECT="mailto:push@test.com",
        )
        admin = User(
            email="push-expired@test.com",
            first_name="Push",
            last_name="Admin",
            role="admin",
        )
        admin.set_password("password123")
        db.session.add(admin)
        db.session.flush()
        notification = Notification(
            user_id=admin.id,
            title="New Application",
            message="A new application is ready.",
            push_requested=True,
            push_status="pending",
        )
        endpoint = "https://fcm.googleapis.com/fcm/send/expired-token"
        db.session.add_all([
            notification,
            PushSubscription(
                user_id=admin.id,
                endpoint=endpoint,
                endpoint_hash=endpoint_hash(endpoint),
                p256dh="A" * 87,
                auth="B" * 22,
            ),
        ])
        db.session.commit()
        notification_id = notification.id

    def expired(subscription, payload):
        raise PushDeliveryError("Expired endpoint.", 410)

    monkeypatch.setattr("app.tasks.push._send_payload", expired)

    with app.app_context():
        result = send_push_notification.run(notification_id)
        assert result == {"skipped": "skipped", "expired": 1}
        assert PushSubscription.query.count() == 0
        assert db.session.get(Notification, notification_id).push_status == "skipped"


def test_service_worker_is_available_at_root_scope(client):
    response = client.get("/service-worker.js")

    assert response.status_code == 200
    assert response.headers["Service-Worker-Allowed"] == "/"
    assert "no-cache" in response.headers["Cache-Control"]
    assert b"notificationclick" in response.data
