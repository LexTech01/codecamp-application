"""Tests for admin user management and bulk applicant actions."""
from io import BytesIO
from html.parser import HTMLParser
import pytest
from app import db
from app.models.user import User
from app.models.application import Application
from app.models.notification import Notification
from app.models.cohort import Cohort
from app.models.assessment import Assessment, TestAttempt
from app.models.interview import InterviewSlot, InterviewBooking
from app.pipeline import pipeline
from datetime import date, datetime, timedelta, timezone


def _create_admin(app, email="admin@test.com"):
    with app.app_context():
        u = User(email=email, first_name="Admin", last_name="One", role="admin")
        u.set_password("password123")
        db.session.add(u)
        db.session.commit()
        return u.id


def _create_student(app, email="stu@test.com", first="Stu", last="Dent"):
    with app.app_context():
        u = User(email=email, first_name=first, last_name=last, role="student")
        u.set_password("password123")
        db.session.add(u)
        db.session.commit()
        return u.id


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True
        sess["_sess_v"] = 1


class _InputAttributesParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs = {}

    def handle_starttag(self, tag, attrs):
        if tag == "input":
            attributes = dict(attrs)
            name = attributes.get("name")
            if name:
                self.inputs[name] = attributes


def _submit_application(app, user_id, program="Software Engineering", stage="submitted"):
    with app.app_context():
        a = Application(
            user_id=user_id,
            is_submitted=True,
            pipeline_stage=stage,
            status=stage,
            field_of_study=program,
        )
        db.session.add(a)
        db.session.commit()
        return a.id


# ── User management ─────────────────────────────────────────────


def test_users_page_lists_all(app, client):
    admin_id = _create_admin(app)
    _create_student(app)
    _login(client, admin_id)
    resp = client.get("/admin/users")
    assert resp.status_code == 200
    assert b"stu@test.com" in resp.data
    assert b'class="admin-account-avatar"' in resp.data
    assert b'data-fallback-image="/static/images/default-avatar.svg"' in resp.data


def test_applicant_detail_renders_interview_decision(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app, "det@test.com")
    app_id = _submit_application(app, stu_id, stage="interview_scheduled")
    _login(client, admin_id)
    resp = client.get(f"/admin/applicants/{app_id}")
    assert resp.status_code == 200
    assert b"Manage on Interviews page" in resp.data
    assert b'admin-account-avatar--large' in resp.data


def test_admin_dashboard_shows_only_five_recent_applicants(app, client):
    admin_id = _create_admin(app, "recent-admin@test.com")
    now = datetime.now(timezone.utc)
    with app.app_context():
        for index in range(7):
            user = User(
                email=f"recent-applicant-{index}@test.com",
                first_name="Recent",
                last_name=f"Applicant{index}",
                role="student",
            )
            user.set_password("password123")
            db.session.add(user)
            db.session.flush()
            db.session.add(
                Application(
                    user_id=user.id,
                    is_submitted=True,
                    pipeline_stage="submitted",
                    submitted_at=now - timedelta(minutes=index),
                )
            )
        db.session.commit()

    _login(client, admin_id)
    response = client.get("/admin/dashboard")

    assert response.status_code == 200
    recent_section = response.get_data(as_text=True).split(
        "Recent Applicants", 1
    )[1].split("</table>", 1)[0]
    for index in range(5):
        assert f"Applicant{index}" in recent_section
    for index in range(5, 7):
        assert f"Applicant{index}" not in recent_section


@pytest.mark.parametrize(
    ("account_id", "gender", "expected_avatar"),
    [
        (1, "Female", "avatar-female-2.webp"),
        (2, "Female", "avatar-female-1.webp"),
        (1, "Male", "avatar-male-2.webp"),
        (2, "Male", "avatar-male-1.webp"),
        (1, None, "default-avatar.svg"),
    ],
)
def test_default_account_avatar_matches_gender(account_id, gender, expected_avatar):
    user = User(id=account_id, avatar="default-avatar.svg")

    assert user.avatar_for_gender(gender) == expected_avatar


def test_saved_account_avatar_overrides_gender_default():
    user = User(id=1, avatar="custom-profile.webp")

    assert user.avatar_for_gender("Female") == "custom-profile.webp"


def test_applicants_filter_matches_current_pipeline(app, client):
    admin_id = _create_admin(app)
    review_id = _create_student(
        app, "review@test.com", first="Review", last="Applicant"
    )
    submitted_id = _create_student(
        app, "submitted@test.com", first="Submitted", last="Applicant"
    )
    test_id = _create_student(
        app, "test@test.com", first="Test", last="Applicant"
    )
    _submit_application(app, review_id, stage="under_review")
    _submit_application(app, submitted_id, stage="submitted")
    _submit_application(app, test_id, stage="test_invited")
    _login(client, admin_id)

    response = client.get("/admin/applicants?group=new")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert '<option value="new" selected>New Applicants</option>' in html
    assert "Review Applicant" in html
    assert "Submitted Applicant" in html
    assert "Test Applicant" not in html
    assert '<span class="badge badge-warning">Under Review</span>' in html
    for pipeline_group in pipeline.KANBAN_MAP:
        assert f'<option value="{pipeline_group}"' in html


def test_applicants_can_switch_between_programs(app, client):
    admin_id = _create_admin(app, "program-switch-admin@test.com")
    software_id = _create_student(app, "software-applicant@test.com", "Sofia", "Code")
    data_id = _create_student(app, "data-applicant@test.com", "Dara", "Science")
    _submit_application(app, software_id, program="Software Engineering")
    _submit_application(app, data_id, program="Data Science")
    with app.app_context():
        Application.query.filter_by(user_id=software_id).one().gender = "Female"
        Application.query.filter_by(user_id=data_id).one().gender = "Male"
        account_created = User.query.get(data_id).created_at.strftime("%b %d, %Y")
        db.session.commit()
    _login(client, admin_id)

    response = client.get("/admin/applicants?program=Data%20Science")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Data Science" in html
    assert "Dara Science" in html
    assert "Sofia Code" not in html
    assert f"Account created {account_created}" in html
    assert 'class="admin-applicant-row"' in html
    assert 'data-applicant-href="/admin/applicants/' in html
    assert 'class="admin-applicant-name"' in html
    assert "js/admin-applicants.js" in html
    assert "Software Engineering" in html
    assert 'src="/static/images/avatar-male-' in html
    assert 'aria-label="Filter applicants by program"' in html
    assert 'aria-current="page"' in html

    all_programs_html = client.get("/admin/applicants").get_data(as_text=True)
    assert "Dara Science" in all_programs_html
    assert "Sofia Code" in all_programs_html
    assert "<th>Program</th>" in all_programs_html
    assert 'src="/static/images/avatar-female-' in all_programs_html


def test_kanban_groups_cover_all_pipeline_stages(pipeline):
    grouped_stages = [
        stage
        for stages in pipeline.KANBAN_MAP.values()
        for stage in stages
    ]
    assert sorted(grouped_stages) == sorted(pipeline.STAGES)


def test_interviews_page_renders(client, app):
    admin_id = _create_admin(app, "iv-admin@test.com")
    _login(client, admin_id)
    resp = client.get("/admin/interviews")
    assert resp.status_code == 200
    assert b"Interview Management" in resp.data

    parser = _InputAttributesParser()
    parser.feed(resp.get_data(as_text=True))
    assert "disabled" not in parser.inputs["slot_date"]
    assert "Weekly recurring" not in resp.get_data(as_text=True)
    assert "start_date" not in parser.inputs
    assert "weeks" not in parser.inputs


def test_admin_upcoming_slots_show_seven_active_future_slots(client, app):
    admin_id = _create_admin(app, "iv-upcoming@test.com")
    student_id = _create_student(app, "iv-upcoming-student@test.com")
    today = datetime.now(timezone.utc).date()
    past_slot_date = today - timedelta(days=1)
    future_slot_dates = [today + timedelta(days=day) for day in range(1, 10)]
    unavailable_slot_date = today + timedelta(days=10)
    booked_slot_date = today + timedelta(days=11)
    with app.app_context():
        db.session.add(
            Application(
                user_id=student_id,
                pipeline_stage="interview_scheduled",
                is_submitted=True,
            )
        )
        db.session.add(
            InterviewSlot(
                interviewer_id=admin_id,
                slot_date=past_slot_date,
                start_time=datetime.strptime("09:00", "%H:%M").time(),
                end_time=datetime.strptime("10:00", "%H:%M").time(),
                is_available=False,
            )
        )
        db.session.add_all(
            [
                InterviewSlot(
                    interviewer_id=admin_id,
                    slot_date=slot_date,
                    start_time=datetime.strptime("09:00", "%H:%M").time(),
                    end_time=datetime.strptime("10:00", "%H:%M").time(),
                )
                for slot_date in future_slot_dates
            ]
        )
        db.session.add(
            InterviewSlot(
                interviewer_id=admin_id,
                slot_date=unavailable_slot_date,
                start_time=datetime.strptime("09:00", "%H:%M").time(),
                end_time=datetime.strptime("10:00", "%H:%M").time(),
                is_available=False,
            )
        )
        booked_slot = InterviewSlot(
            interviewer_id=admin_id,
            slot_date=booked_slot_date,
            start_time=datetime.strptime("09:00", "%H:%M").time(),
            end_time=datetime.strptime("10:00", "%H:%M").time(),
            is_available=False,
        )
        db.session.add(booked_slot)
        db.session.flush()
        db.session.add(
            InterviewBooking(
                user_id=student_id,
                slot_id=booked_slot.id,
                status="scheduled",
            )
        )
        db.session.commit()

    _login(client, admin_id)
    response = client.get("/admin/interviews")

    assert response.status_code == 200
    upcoming_section = response.get_data(as_text=True).split(
        "Upcoming Slots", 1
    )[1].split("Bookings", 1)[0]
    for slot_date in future_slot_dates[:7]:
        assert slot_date.strftime("%b %d, %Y") in upcoming_section
    assert upcoming_section.count("Open") == 7
    for slot_date in [
        past_slot_date,
        *future_slot_dates[7:],
        unavailable_slot_date,
        booked_slot_date,
    ]:
        assert slot_date.strftime("%b %d, %Y") not in upcoming_section


def test_promote_student_to_admin(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app)
    _login(client, admin_id)
    resp = client.post(f"/admin/users/{stu_id}/role", data={"role": "admin"})
    assert resp.status_code == 302
    with app.app_context():
        assert User.query.get(stu_id).role == "admin"


def test_demote_student_self_blocked(app, client):
    admin_id = _create_admin(app)
    _login(client, admin_id)
    resp = client.post(f"/admin/users/{admin_id}/role", data={"role": "student"})
    assert resp.status_code == 302
    with app.app_context():
        assert User.query.get(admin_id).role == "admin"


def test_deactivate_student(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app)
    _login(client, admin_id)
    resp = client.post(f"/admin/users/{stu_id}/deactivate", data={"reason": "spam"})
    assert resp.status_code == 302
    with app.app_context():
        u = User.query.get(stu_id)
        assert u.is_active is False
        assert u.deactivated_reason == "spam"
        assert u.deactivated_at is not None


def test_reactivate_student(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app)
    _login(client, admin_id)
    client.post(f"/admin/users/{stu_id}/deactivate", data={"reason": ""})
    resp = client.post(f"/admin/users/{stu_id}/reactivate")
    assert resp.status_code == 302
    with app.app_context():
        u = User.query.get(stu_id)
        assert u.is_active is True
        assert u.deactivated_reason is None


def test_deactivated_user_cannot_be_admin_acted_on_self(app, client):
    admin_id = _create_admin(app)
    _login(client, admin_id)
    resp = client.post(f"/admin/users/{admin_id}/deactivate", data={"reason": ""})
    assert resp.status_code == 302
    with app.app_context():
        assert User.query.get(admin_id).is_active is True


# ── Bulk actions ────────────────────────────────────────────────


def test_bulk_move_to_under_review(app, client):
    admin_id = _create_admin(app)
    s1 = _create_student(app, "s1@test.com")
    s2 = _create_student(app, "s2@test.com")
    a1 = _submit_application(app, s1)
    a2 = _submit_application(app, s2)
    _login(client, admin_id)
    resp = client.post("/admin/applicants/bulk-action", data={
        "app_ids": [str(a1), str(a2)],
        "action": "move_to_under_review",
    })
    assert resp.status_code == 302
    with app.app_context():
        assert Application.query.get(a1).pipeline_stage == "under_review"
        assert Application.query.get(a2).pipeline_stage == "under_review"


def test_bulk_reject_with_reason(app, client):
    admin_id = _create_admin(app)
    s1 = _create_student(app, "r1@test.com")
    a1 = _submit_application(app, s1)
    _login(client, admin_id)
    resp = client.post("/admin/applicants/bulk-action", data={
        "app_ids": [str(a1)],
        "action": "reject",
        "reason": "Not eligible",
    })
    assert resp.status_code == 302
    with app.app_context():
        app_obj = Application.query.get(a1)
        assert app_obj.pipeline_stage == "rejected"
        assert app_obj.rejection_reason == "Not eligible"


def test_bulk_action_creates_notification(app, client):
    admin_id = _create_admin(app)
    s1 = _create_student(app, "n@test.com")
    a1 = _submit_application(app, s1)
    _login(client, admin_id)
    client.post("/admin/applicants/bulk-action", data={
        "app_ids": [str(a1)],
        "action": "move_to_under_review",
    })
    with app.app_context():
        assert Notification.query.filter_by(user_id=s1).count() == 1


def test_bulk_action_no_selection(app, client):
    admin_id = _create_admin(app)
    _login(client, admin_id)
    resp = client.post("/admin/applicants/bulk-action", data={"action": "reject"})
    assert resp.status_code == 302


def test_bulk_action_bad_ids_no_500(app, client):
    admin_id = _create_admin(app)
    _login(client, admin_id)
    resp = client.post("/admin/applicants/bulk-action", data={
        "app_ids": ["not-a-number", "999999"],
        "action": "move_to_under_review",
    })
    assert resp.status_code == 302


# ── Interview pass/fail/waitlist decisions ─────────────────────────────


def test_reinstate_rejected_to_test(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app, "reins@test.com")
    app_id = _submit_application(app, stu_id, stage="rejected")
    _login(client, admin_id)
    resp = client.post(f"/admin/applicants/{app_id}/update-stage",
                       data={"pipeline_stage": "test_invited"})
    assert resp.status_code == 302
    with app.app_context():
        assert Application.query.get(app_id).pipeline_stage == "test_invited"


def test_interview_mark_passed_moves_to_accepted(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app, "pass@test.com")
    app_id = _submit_application(app, stu_id, stage="interview_completed")
    with app.app_context():
        assessment = Assessment(title="Test", pass_score=70)
        db.session.add(assessment)
        db.session.commit()
        db.session.add(TestAttempt(
            user_id=stu_id,
            assessment_id=assessment.id,
            passed=True,
            completed_at=datetime.now(),
        ))
        slot = InterviewSlot(
            interviewer_id=admin_id,
            slot_date=date.today() + timedelta(days=1),
            start_time=datetime.strptime("09:00", "%H:%M").time(),
            end_time=datetime.strptime("10:00", "%H:%M").time(),
        )
        db.session.add(slot)
        db.session.commit()
        db.session.add(InterviewBooking(
            user_id=stu_id,
            slot_id=slot.id,
            status="completed",
        ))
        db.session.commit()
    _login(client, admin_id)
    resp = client.post(f"/admin/applicants/{app_id}/update-stage",
                       data={"pipeline_stage": "accepted"})
    assert resp.status_code == 302
    with app.app_context():
        assert Application.query.get(app_id).pipeline_stage == "accepted"


def test_acceptance_without_completed_interview_is_blocked(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app, "blocked@test.com")
    app_id = _submit_application(app, stu_id, stage="test_completed")
    with app.app_context():
        assessment = Assessment(title="Test", pass_score=70)
        db.session.add(assessment)
        db.session.commit()
        db.session.add(TestAttempt(
            user_id=stu_id,
            assessment_id=assessment.id,
            passed=True,
            completed_at=datetime.now(),
        ))
        db.session.commit()
    _login(client, admin_id)
    resp = client.post(f"/admin/applicants/{app_id}/update-stage",
                       data={"pipeline_stage": "accepted"})
    assert resp.status_code == 302
    with app.app_context():
        assert Application.query.get(app_id).pipeline_stage == "test_completed"


def test_interview_mark_failed_rejects(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app, "fail@test.com")
    app_id = _submit_application(app, stu_id, stage="interview_scheduled")
    _login(client, admin_id)
    resp = client.post(f"/admin/applicants/{app_id}/update-stage", data={
        "pipeline_stage": "rejected",
        "rejection_reason": "Did not meet interview bar",
    })
    assert resp.status_code == 302
    with app.app_context():
        app_obj = Application.query.get(app_id)
        assert app_obj.pipeline_stage == "rejected"
        assert app_obj.rejection_reason == "Did not meet interview bar"


def test_interview_cannot_waitlist(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app, "wl@test.com")
    app_id = _submit_application(app, stu_id, stage="interview_scheduled")
    _login(client, admin_id)
    resp = client.post(f"/admin/applicants/{app_id}/update-stage",
                       data={"pipeline_stage": "waitlisted"})
    assert resp.status_code == 302
    with app.app_context():
        assert Application.query.get(app_id).pipeline_stage == "interview_scheduled"


# ── Cohort assignment without JS ───────────────────────────────────────


def test_assign_unassigned_form_driven(app, client):
    admin_id = _create_admin(app)
    stu_id = _create_student(app, "asg@test.com")
    app_id = _submit_application(app, stu_id, stage="accepted")
    with app.app_context():
        cohort = Cohort(name="Cohort Alpha")
        db.session.add(cohort)
        db.session.commit()
        cohort_id = cohort.id
    _login(client, admin_id)
    resp = client.post("/admin/cohorts/assign-unassigned", data={
        "cohort_id": str(cohort_id),
        "app_ids": [str(app_id)],
    })
    assert resp.status_code == 302
    with app.app_context():
        app_obj = Application.query.get(app_id)
        assert app_obj.cohort_name == "Cohort Alpha"
        assert app_obj.pipeline_stage == "onboarding"


def test_cohort_assignment_notifies_only_when_membership_changes(app, client, monkeypatch):
    admin_id = _create_admin(app, "cohort-notify-admin@test.com")
    student_id = _create_student(app, "cohort-notify-student@test.com")
    app_id = _submit_application(app, student_id, stage="accepted")
    with app.app_context():
        cohort = Cohort(name="Cohort Notify")
        db.session.add(cohort)
        db.session.commit()
        cohort_id = cohort.id

    queued = []
    monkeypatch.setattr(
        "app.tasks.notifications.queue_notification_task",
        lambda task, *args: queued.append((task.name, args)),
    )
    _login(client, admin_id)

    first = client.post(f"/admin/cohorts/{cohort_id}/assign", data={"app_ids": [str(app_id)]})
    second = client.post(f"/admin/cohorts/{cohort_id}/assign", data={"app_ids": [str(app_id)]})

    assert first.status_code == second.status_code == 302
    with app.app_context():
        notices = Notification.query.filter_by(user_id=student_id, title="Added to a Cohort").all()
        assert len(notices) == 1
        assert notices[0].message.endswith("Check your dashboard for cohort updates and next steps.")
    assert len(queued) == 1
    assert queued[0][0] == "app.tasks.notifications.cohort_assignment"


def test_admin_cohort_message_reaches_current_members_in_app_and_email(app, client, monkeypatch):
    admin_id = _create_admin(app, "cohort-message-admin@test.com")
    first_student = _create_student(app, "cohort-message-one@test.com")
    second_student = _create_student(app, "cohort-message-two@test.com")
    with app.app_context():
        cohort = Cohort(name="Cohort Broadcast")
        db.session.add(cohort)
        db.session.flush()
        for student_id in (first_student, second_student):
            db.session.add(Application(
                user_id=student_id,
                is_submitted=True,
                pipeline_stage="onboarding",
                cohort_name=cohort.name,
            ))
        db.session.commit()
        cohort_id = cohort.id

    queued = []
    monkeypatch.setattr(
        "app.tasks.notifications.queue_notification_task",
        lambda task, *args: queued.append((task.name, args)),
    )
    _login(client, admin_id)

    response = client.post(
        f"/admin/cohorts/{cohort_id}/notify",
        data={"title": "Schedule update", "message": "Classes start Monday."},
    )

    assert response.status_code == 302
    with app.app_context():
        assert Notification.query.filter_by(title="Schedule update").count() == 2
    assert len(queued) == 2
    assert {args[0] for _task_name, args in queued} == {first_student, second_student}


def test_assign_unassigned_bad_cohort(app, client):
    admin_id = _create_admin(app)
    _login(client, admin_id)
    resp = client.post("/admin/cohorts/assign-unassigned", data={
        "cohort_id": "0",
        "app_ids": ["1"],
    })
    assert resp.status_code == 404


# ── Spreadsheet export ──────────────────────────────────────────

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _read_export(resp):
    from openpyxl import load_workbook
    return load_workbook(BytesIO(resp.data)).active


def test_export_applicants_xlsx(app, client):
    admin_id = _create_admin(app)
    s1 = _create_student(app, "csv@test.com", first="Csv", last="User")
    a1 = _submit_application(app, s1, program="Networking")
    _login(client, admin_id)
    resp = client.get("/admin/applicants/export.xlsx")
    assert resp.status_code == 200
    assert XLSX_MIME in resp.headers["Content-Type"]
    ws = _read_export(resp)
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    assert rows[0][0] == "First Name"
    assert any(r[2] == "csv@test.com" for r in rows)
    # Columns auto-expand so full headers are fully visible
    from openpyxl.utils import get_column_letter
    for i, name in enumerate(rows[0], start=1):
        width = ws.column_dimensions[get_column_letter(i)].width
        assert width is not None and width >= len(str(name))


def test_export_applicants_xlsx_contains_application_details(app, client):
    admin_id = _create_admin(app)
    s1 = _create_student(app, "full@test.com", first="Full", last="Details")
    with app.app_context():
        a = Application(
            user_id=s1,
            is_submitted=True,
            pipeline_stage="test_invited",
            status="test_invited",
            date_of_birth="2000-01-01",
            age=26,
            gender="Female",
            city="Lagos",
            country="Nigeria",
            referral_source="Friend",
            campus_location="CodeCamp Accra",
            field_of_study="Software Engineering",
            referral_code="FAYA",
            previous_student="No, I'm new to Cellusys CodeCamp",
            current_status="Graduate",
            profession="Computer Science",
            institution="Unilag",
            why_cellusys="Great program",
            career_goals="Become an engineer",
            can_commit=True,
        )
        db.session.add(a)
        db.session.commit()
    _login(client, admin_id)
    resp = client.get("/admin/applicants/export.xlsx")
    ws = _read_export(resp)
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    header = [str(v) for v in rows[0]]
    assert "Date of Birth" in header
    assert "Referral Source" in header
    assert "Campus" in header
    assert "Can Commit" in header
    assert "Why Cellusys" in header
    assert "Career Goals" in header
    assert len(header) == 22
    for inactive in (
        "Motivation", "Languages Known", "Address",
        "Nationality", "Education Level", "GPA", "Stage", "Test Score",
        "Submitted At", "Cellusys Student", "Applying For",
    ):
        assert inactive not in header
    row = next(r for r in rows if r[2] == "full@test.com")
    data = dict(zip(header, [str(v) if v is not None else "" for v in row]))
    assert data["First Name"] == "Full"
    assert data["WhatsApp Number"] == ""
    assert data["Date of Birth"] == "2000-01-01"
    assert data["Gender"] == "Female"
    assert data["Referral Source"] == "Friend"
    assert data["Campus"] == "CodeCamp Accra"
    assert data["Course"] == "Software Engineering"
    assert data["Referral Code"] == "FAYA"
    assert data["Current Status"] == "Graduate"
    assert data["Profession"] == "Computer Science"
    assert data["Institution"] == "Unilag"
    assert data["Why Cellusys"] == "Great program"
    assert data["Career Goals"] == "Become an engineer"
    assert data["Can Commit"] == "Yes"
    # Widths sized to fit the longest header + value
    assert ws.column_dimensions["B"].width >= 8  # Last Name
    assert ws.column_dimensions["C"].width >= 13  # full@test.com email


def test_export_respects_stage_filter(app, client):
    admin_id = _create_admin(app)
    s1 = _create_student(app, "keep@test.com")
    s2 = _create_student(app, "out@test.com")
    a1 = _submit_application(app, s1, stage="submitted")
    _submit_application(app, s2, stage="rejected")
    _login(client, admin_id)
    resp = client.get("/admin/applicants/export.xlsx?stage=submitted")
    ws = _read_export(resp)
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    emails = [str(r[2]) for r in rows[1:]]
    assert "keep@test.com" in emails
    assert "out@test.com" not in emails


def test_export_cohort_xlsx_handles_special_name(app, client):
    admin_id = _create_admin(app)
    s1 = _create_student(app, "roster@test.com", first="Ro", last="Ster")
    with app.app_context():
        db.session.add(Application(
            user_id=s1, is_submitted=True, pipeline_stage="accepted",
            status="accepted", cohort_name="Cohort: [Special]/One",
        ))
        db.session.add(Cohort(
            name="Cohort: [Special]/One",
            description="Tests export with Excel-forbidden characters",
        ))
        db.session.commit()
    _login(client, admin_id)
    resp = client.get("/admin/cohorts/1/export")
    assert resp.status_code == 200
    assert XLSX_MIME in resp.headers["Content-Type"]
    assert "Cohort__[Special]_One_roster.xlsx" in resp.headers["Content-Disposition"]
    ws = _read_export(resp)
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    assert rows[0][0] == "First Name"
    assert any(r[2] == "roster@test.com" for r in rows)
