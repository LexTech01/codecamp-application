"""Smoke test: every template edited for CSP-safe scripts still renders."""
from app import db
from app.models.user import User
from app.models.application import Application
from app.models.assessment import Assessment, Question, TestAttempt
from app.models.announcement import Announcement
from app.models.gallery import GalleryItem
from datetime import datetime, timezone


def _user(app, role, email, app_stage=None):
    with app.app_context():
        u = User(email=email, first_name="S", last_name="X", role=role)
        u.set_password("p")
        db.session.add(u)
        db.session.flush()
        if app_stage:
            db.session.add(Application(
                user_id=u.id, pipeline_stage=app_stage, status=app_stage,
                is_submitted=True,
            ))
        db.session.commit()
        return u.id


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True
        sess["_sess_v"] = 1


def _make_assessment(app):
    with app.app_context():
        a = Assessment(title="T", duration_minutes=20, pass_score=50.0, is_active=True)
        db.session.add(a)
        db.session.flush()
        db.session.add(Question(assessment_id=a.id, order_num=1, points=10,
                                question_text="Q?", option_a="A", option_b="B",
                                option_c="C", option_d="D", correct_answer=0))
        db.session.commit()
        return a.id


def test_public_pages_render(client, app):
    with app.app_context():
        db.session.add(Announcement(title="Post", content="hello world"))
        db.session.add(GalleryItem(filename="g.jpg", alt="G", category="events"))
        db.session.flush()
        post_id = Announcement.query.first().id
        db.session.commit()

    for path in [
        "/", "/gallery", f"/blog/{post_id}", "/auth/login",
        "/privacy", "/terms", "/offline",
    ]:
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} -> {resp.status_code}"

    landing_html = client.get("/").data
    assert b"css/clay-ui.css" in landing_html
    assert client.get("/static/css/clay-ui.css").status_code == 200
    offline_html = client.get("/offline").get_data(as_text=True)
    assert 'id="offline-retry"' in offline_html
    assert "js/offline.js" in offline_html
    assert "onclick=" not in offline_html
    assert b"/privacy" in landing_html
    assert b"/terms" in landing_html
    assert b'aria-roledescription="carousel"' in landing_html
    assert landing_html.count(b'data-program-slide') == 2
    assert b'aria-label="Previous program"' in landing_html
    assert b'aria-label="Next program"' in landing_html


def test_auth_pages_load_mobile_styles_and_label_fields(client, app):
    user_id = _user(app, "student", "mobile-auth-reset@test.com")
    with app.app_context():
        reset_user = User.query.get(user_id)
        reset_token = reset_user.generate_reset_token()
        db.session.commit()

    pages = {
        "/auth/login": ["email", "password"],
        "/auth/signup": ["first_name", "last_name", "email", "password", "confirm_password"],
        "/auth/forgot-password": ["email"],
        f"/auth/reset-password/{reset_token}": ["password", "confirm_password"],
    }

    for path, fields in pages.items():
        response = client.get(path)
        assert response.status_code == 200, f"{path} -> {response.status_code}"
        html = response.get_data(as_text=True)
        assert html.index("responsive.css") < html.index("auth-mobile.css?v=1")

        for field in fields:
            assert f'<label class="form-label" for="{field}">' in html
            assert f'id="{field}"' in html

    signup_html = client.get("/auth/signup").get_data(as_text=True)
    assert 'class="auth-page auth-page--signup"' in signup_html
    assert 'class="password-toggle" tabindex="-1"' not in signup_html
    assert client.get("/static/css/auth-mobile.css").status_code == 200


def test_pwa_assets_and_manifest_are_available(client):
    manifest = client.get("/static/manifest.webmanifest")
    assert manifest.status_code == 200
    manifest_data = manifest.get_json()
    assert manifest_data["start_url"] == "/"
    assert manifest_data["scope"] == "/"
    assert manifest_data["display"] == "standalone"
    assert manifest_data["icons"][0]["src"] == "/static/images/cellusys-app-icon-192.png"

    for path in [
        "/static/images/cellusys-app-icon-192.png",
        "/static/images/cellusys-app-icon-512.png",
        "/static/images/cellusys-app-maskable-512.png",
        "/static/css/student-app.css",
        "/static/css/clay-ui.css",
        "/static/js/offline.js",
        "/service-worker.js",
        "/offline",
    ]:
        response = client.get(path)
        assert response.status_code == 200, f"{path} -> {response.status_code}"

    landing = client.get("/").get_data(as_text=True)
    assert "components.css?v=4" in landing
    assert "pwa.js?v=4" in landing

    pwa_script = client.get("/static/js/pwa.js").get_data(as_text=True)
    assert "updatefound" in pwa_script
    assert "SKIP_WAITING" in pwa_script

    service_worker = client.get("/service-worker.js").get_data(as_text=True)
    assert 'cellusys-pwa-v10' in service_worker
    assert "/static/css/clay-ui.css?v=1" in service_worker
    assert "/static/js/offline.js" in service_worker
    assert 'event.data?.type === "SKIP_WAITING"' in service_worker


def test_dashboard_take_page_render(client, app):
    uid = _user(app, "student", "smokestudent@test.com", app_stage="test_invited")
    aid = _make_assessment(app)
    _login(client, uid)

    resp = client.get(f"/student/assessment/{aid}/take")
    assert resp.status_code == 200, resp.status_code
    html = resp.get_data(as_text=True)
    assert "questionsData" in html  # not strictly required, sanity check


def test_dashboard_and_admin_pages_render(client, app):
    uid = _user(app, "student", "smokey@test.com", app_stage="test_completed")
    aid = _make_assessment(app)
    _login(client, uid)
    with app.app_context():
        db.session.add(TestAttempt(
            user_id=uid, assessment_id=aid, score=40.0, earned_points=4,
            total_points=10, passed=False, answers="{}", time_taken_seconds=90,
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
        ))
        db.session.add(TestAttempt(
            user_id=uid, assessment_id=aid, score=100.0, earned_points=10,
            total_points=10, passed=True, answers="{}", time_taken_seconds=60,
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
        ))
        db.session.commit()
        passed_attempt_id = TestAttempt.query.filter_by(
            user_id=uid, assessment_id=aid, passed=True
        ).one().id
        failed_attempt_id = TestAttempt.query.filter_by(
            user_id=uid, assessment_id=aid, passed=False
        ).one().id

    for path in ["/student/dashboard", "/student/announcements",
                 "/student/interview"]:
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} -> {resp.status_code}"
    result_response = client.get(
        f"/student/assessment/result/{passed_attempt_id}"
    )
    assert result_response.status_code == 200
    result_html = result_response.get_data(as_text=True)
    assert 'class="result-page is-pass"' in result_html
    assert 'aria-label="Score: 100.0 percent"' in result_html
    assert "Schedule interview" in result_html
    result_hero = result_html.split('<div class="result-hero">', 1)[1].split(
        '<div class="result-score-wrap">', 1
    )[0]
    assert "Schedule interview" in result_hero
    assert "Back to dashboard" not in result_html
    failed_result = client.get(
        f"/student/assessment/result/{failed_attempt_id}"
    )
    assert failed_result.status_code == 200
    failed_html = failed_result.get_data(as_text=True)
    assert 'class="result-page needs-work"' in failed_html
    assert "Retry test (3 left)" in failed_html

    dashboard_html = client.get("/student/dashboard").get_data(as_text=True)
    dashboard_script = client.get("/static/js/dashboard.js").get_data(as_text=True)
    assert 'class="app-layout student-app-layout"' in dashboard_html
    assert 'id="student-greeting">Hello</span>' in dashboard_html
    assert "Good morning" in dashboard_script
    assert 'aria-label="Student app navigation"' in dashboard_html
    assert 'class="student-app-title"' not in dashboard_html
    assert 'href="/student/application"' in dashboard_html
    assert 'href="/student/assessment"' in dashboard_html
    assert 'href="/student/interview"' in dashboard_html
    assert 'href="/student/announcements"' in dashboard_html
    assert "css/admin.css" not in dashboard_html
    assert "Latest updates" not in dashboard_html
    assert dashboard_html.index('class="sd-summary-grid"') > dashboard_html.index(
        'class="sd-content-grid"'
    )

    admin_id = _user(app, "admin", "smokedmin@test.com")
    _login(client, admin_id)
    for path in ["/admin/interviews", "/admin/cohorts", "/admin/pipeline",
                 "/admin/applicants", "/admin/dashboard",
                 "/admin/announcements", "/admin/gallery"]:
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} -> {resp.status_code}"
    for path in ["/admin/announcements", "/admin/gallery"]:
        html = client.get(path).get_data(as_text=True)
        assert "data-image-preview" in html
        assert "data-image-preview-output hidden" in html
        assert "js/image-upload-preview.js" in html
    applicants_html = client.get("/admin/applicants").get_data(as_text=True)
    admin_dashboard_html = client.get("/admin/dashboard").get_data(as_text=True)
    assert 'class="card admin-applicant-filters"' in applicants_html
    assert "css/admin.css" in applicants_html
    assert "css/clay-ui.css" in admin_dashboard_html
    assert 'class="app-layout admin-layout"' in applicants_html
    assert "student-app-nav" not in admin_dashboard_html


def test_student_dashboard_without_application_renders(client, app):
    uid = _user(app, "student", "newstudent@test.com")
    _login(client, uid)

    resp = client.get("/student/dashboard")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "css/clay-ui.css" in html
    assert "Start Your Application" in html
    assert 'class="sd-next-illustration" aria-hidden="true"' in html
    assert "Not started" in html
    assert client.get("/student/application").status_code == 200

    profile_response = client.get("/student/profile")
    assert profile_response.status_code == 200
    profile_html = profile_response.get_data(as_text=True)
    assert 'class="profile-avatar-lg"' in profile_html
    assert 'src="/static/images/default-avatar.svg"' in profile_html
    with app.app_context():
        assert User.query.get(uid).avatar == "default-avatar.svg"


def test_student_dashboard_illustration_tracks_application_stage(client, app):
    uid = _user(
        app, "student", "stage-illustration@test.com", app_stage="test_invited"
    )
    _login(client, uid)

    response = client.get("/student/dashboard")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "sd-next-test_invited" in html
    illustration = html.split('class="sd-next-illustration"', 1)[1].split(
        'class="sd-next-content"', 1
    )[0]
    assert "fa-brain" in illustration
    assert 'class="sd-clay-emblem"' in illustration
    assert "sd-illustration-progress" in illustration

    review_uid = _user(
        app, "student", "stage-review-illustration@test.com", app_stage="under_review"
    )
    _login(client, review_uid)
    review_response = client.get("/student/dashboard")
    assert review_response.status_code == 200
    review_html = review_response.get_data(as_text=True)
    assert "sd-next-under_review" in review_html
    assert "Application Under Review" in review_html
    assert "fa-magnifying-glass" in review_html