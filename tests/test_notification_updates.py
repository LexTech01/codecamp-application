"""Tests for interview availability and cohort email notifications."""
from datetime import date, datetime, time, timedelta, timezone

from app import db
from app.models.application import Application
from app.models.assessment import Assessment, TestAttempt
from app.models.interview import InterviewBooking, InterviewSlot
from app.models.outbound_message import OutboundMessage
from app.models.user import User
from app.tasks.notifications import (
    email_student_no_interview_slots,
    email_student_cohort_assignment,
    email_cohort_message_member,
    email_students_interview_slots_available,
)


def _make_passed_applicant(email, stage="test_completed"):
    user = User(email=email, first_name="Ready", last_name="Applicant", role="student")
    user.set_password("password123")
    db.session.add(user)
    db.session.flush()
    application = Application(
        user_id=user.id,
        is_submitted=True,
        pipeline_stage=stage,
        status=stage,
        submitted_at=datetime.now(timezone.utc),
    )
    assessment = Assessment(title="Aptitude", pass_score=70)
    db.session.add_all([application, assessment])
    db.session.flush()
    db.session.add(TestAttempt(
        user_id=user.id,
        assessment_id=assessment.id,
        score=85,
        passed=True,
        completed_at=datetime.now(timezone.utc),
    ))
    db.session.flush()
    return user, application


def test_no_slots_email_is_sent_once_only_while_no_slots_exist(app):
    with app.app_context():
        _user, application = _make_passed_applicant("no-slots@example.com")
        db.session.commit()

        first = email_student_no_interview_slots.run(application.id, "https://example.test/student/interview")
        second = email_student_no_interview_slots.run(application.id, "https://example.test/student/interview")

        assert first is True
        assert second is False
        message = OutboundMessage.query.filter_by(kind="interview_no_slots").one()
        assert message.recipient == "no-slots@example.com"
        assert "next interview slots" in message.body


def test_no_slots_email_is_skipped_if_a_slot_is_available(app):
    with app.app_context():
        admin = User(email="slot-admin@example.com", first_name="Admin", last_name="One", role="admin")
        admin.set_password("password123")
        db.session.add(admin)
        user, application = _make_passed_applicant("slot-ready@example.com")
        db.session.flush()
        db.session.add(InterviewSlot(
            interviewer_id=admin.id,
            slot_date=date.today() + timedelta(days=2),
            start_time=time(10, 0),
            end_time=time(10, 30),
            is_available=True,
        ))
        db.session.commit()

        result = email_student_no_interview_slots.run(
            application.id, "https://example.test/student/interview"
        )

        assert result is False
        assert OutboundMessage.query.filter_by(user_id=user.id, kind="interview_no_slots").count() == 0


def test_new_slot_batch_emails_only_passed_students_without_bookings(app):
    with app.app_context():
        admin = User(email="batch-admin@example.com", first_name="Admin", last_name="One", role="admin")
        admin.set_password("password123")
        db.session.add(admin)
        eligible, _eligible_app = _make_passed_applicant("eligible@example.com")
        booked, booked_app = _make_passed_applicant("booked@example.com", stage="interview_scheduled")
        db.session.flush()
        slot_date = date.today() + timedelta(days=2)
        open_slot = InterviewSlot(
            interviewer_id=admin.id,
            slot_date=slot_date,
            start_time=time(10, 0),
            end_time=time(10, 30),
            is_available=True,
        )
        booked_slot = InterviewSlot(
            interviewer_id=admin.id,
            slot_date=slot_date,
            start_time=time(11, 0),
            end_time=time(11, 30),
            is_available=False,
        )
        db.session.add_all([open_slot, booked_slot])
        db.session.flush()
        db.session.add(InterviewBooking(user_id=booked.id, slot_id=booked_slot.id, status="scheduled"))
        db.session.commit()

        result = email_students_interview_slots_available.run(
            "batch-1", "https://example.test/student/interview"
        )

        assert result == 1
        notice = OutboundMessage.query.filter_by(kind="interview_slots_available").one()
        assert notice.user_id == eligible.id
        assert notice.recipient == "eligible@example.com"
        assert "first come, first served" in notice.body
        assert OutboundMessage.query.filter_by(user_id=booked.id).count() == 0


def test_cohort_assignment_email_is_idempotent_and_validates_current_assignment(app):
    with app.app_context():
        user = User(email="cohort-email@example.com", first_name="Cohort", last_name="Student")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        assigned_at = datetime.now(timezone.utc)
        application = Application(
            user_id=user.id,
            is_submitted=True,
            pipeline_stage="onboarding",
            cohort_name="Cohort Email",
            cohort_assigned_at=assigned_at,
        )
        db.session.add(application)
        db.session.commit()

        first = email_student_cohort_assignment.run(
            application.id,
            "Cohort Email",
            assigned_at.isoformat(),
            "https://example.test/student/dashboard",
        )
        second = email_student_cohort_assignment.run(
            application.id,
            "Cohort Email",
            assigned_at.isoformat(),
            "https://example.test/student/dashboard",
        )

        assert first is True
        assert second is False
        assert OutboundMessage.query.filter_by(kind="cohort_assignment").one().recipient == user.email


def test_admin_cohort_message_email_records_message_content(app):
    with app.app_context():
        user = User(email="cohort-message@example.com", first_name="Cohort", last_name="Student")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        db.session.add(Application(
            user_id=user.id,
            is_submitted=True,
            pipeline_stage="onboarding",
            cohort_name="Cohort Announcements",
        ))
        db.session.commit()

        sent = email_cohort_message_member.run(
            user.id,
            "Cohort Announcements",
            "Class update",
            "Class begins Monday.",
            "broadcast-1",
            "https://example.test/student/dashboard",
        )

        assert sent is True
        outbound = OutboundMessage.query.filter_by(kind="cohort_message").one()
        assert outbound.subject == "Cohort Announcements: Class update"
        assert "Class begins Monday." in outbound.body

