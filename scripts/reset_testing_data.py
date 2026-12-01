"""Clear test applicant data while preserving admin accounts and site content.

Run in the target environment with its DATABASE_URL configured:

    python -m scripts.reset_testing_data

The default is a read-only count preview. To apply the reset, pass ``--apply``
and type the confirmation phrase when prompted. The operation only runs on
PostgreSQL, keeps all admin accounts and their password hashes, retains
announcements/cohorts/gallery, and replaces the assessment catalog with the
local built-in assessment and questions.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import or_, text

from app import create_app, db
from app.data.puzzle_questions import PUZZLE_ASSESSMENT, PUZZLE_QUESTIONS
from app.models.activity import ActivityLog
from app.models.announcement import Announcement, AnnouncementRead
from app.models.assessment import Assessment, Question, TestAttempt
from app.models.application import Application
from app.models.contact import ContactMessage
from app.models.interview import (
    InterviewBooking,
    InterviewSlot,
    InterviewerProfile,
)
from app.models.notification import Notification
from app.models.outbound_message import OutboundMessage
from app.models.push_subscription import PushSubscription
from app.models.user import User


CONFIRMATION = "CLEAR TEST APPLICANT DATA"
RESET_MARKER = "one-time applicant reset"


def _non_admin_filter():
    return or_(User.role.is_(None), User.role != "admin")


def reset_preview():
    non_admin_ids = db.session.query(User.id).filter(_non_admin_filter()).subquery()
    return {
        "non-admin user accounts": User.query.filter(_non_admin_filter()).count(),
        "applications": Application.query.count(),
        "assessment attempts": TestAttempt.query.count(),
        "interview bookings": InterviewBooking.query.count(),
        "interview slots owned by non-admins": InterviewSlot.query.filter(
            InterviewSlot.interviewer_id.in_(non_admin_ids)
        ).count(),
        "contact messages": ContactMessage.query.count(),
        "notifications": Notification.query.count(),
        "activity log entries": ActivityLog.query.count(),
        "outbound messages": OutboundMessage.query.count(),
        "non-admin push subscriptions": PushSubscription.query.filter(
            PushSubscription.user_id.in_(non_admin_ids)
        ).count(),
        "assessments to replace with the local built-in assessment": max(
            Assessment.query.count(), 1
        ),
    }


def _print_preview():
    counts = reset_preview()
    print("Reset preview (counts only; no personal data displayed):")
    for label, count in counts.items():
        print(f"  {label}: {count}")
    print("  announcements, cohorts, and gallery: preserved")
    print("  admin accounts and password hashes: preserved")
    print("  assessment: replaced with local built-in assessment")


def _replace_assessments():
    assessment = Assessment.query.filter_by(
        title=PUZZLE_ASSESSMENT["title"]
    ).order_by(Assessment.id).first()

    if assessment is None:
        assessment = Assessment(title=PUZZLE_ASSESSMENT["title"])
        db.session.add(assessment)
        db.session.flush()

    for other in Assessment.query.filter(Assessment.id != assessment.id).all():
        Question.query.filter_by(assessment_id=other.id).delete(
            synchronize_session=False
        )
        db.session.delete(other)

    Question.query.filter_by(assessment_id=assessment.id).delete(
        synchronize_session=False
    )
    assessment.title = PUZZLE_ASSESSMENT["title"]
    assessment.description = PUZZLE_ASSESSMENT["description"]
    assessment.duration_minutes = PUZZLE_ASSESSMENT["duration_minutes"]
    assessment.pass_score = PUZZLE_ASSESSMENT["pass_score"]
    assessment.is_active = True

    for order_num, item in enumerate(PUZZLE_QUESTIONS, start=1):
        options = item["options"]
        db.session.add(Question(
            assessment_id=assessment.id,
            question_text=item["text"],
            options=list(options),
            option_a=options[0] if len(options) > 0 else None,
            option_b=options[1] if len(options) > 1 else None,
            option_c=options[2] if len(options) > 2 else None,
            option_d=options[3] if len(options) > 3 else None,
            correct_answer=item.get("correct_answer"),
            question_image=item.get("question_image"),
            option_images=item.get("option_images") or [None] * len(options),
            points=10,
            order_num=order_num,
        ))


def reset_already_completed():
    return ActivityLog.query.filter_by(
        action="test_data_reset", details=RESET_MARKER
    ).first() is not None


def apply_reset(actor_user_id=None):
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Refusing to reset: the live database must be PostgreSQL.")
    if reset_already_completed():
        raise RuntimeError("The one-time applicant data reset has already completed.")

    admin_count = User.query.filter_by(role="admin").count()
    if admin_count == 0:
        raise RuntimeError("No admin account exists; refusing to reset the database.")

    # Keep applicant writes from arriving midway through the cleanup. This
    # lock is held only for the short reset transaction.
    db.session.execute(text(
        "LOCK TABLE users, applications, test_attempts, interview_bookings, "
        "interview_slots, contact_messages, notifications, activity_logs, "
        "outbound_messages, push_subscriptions, announcement_reads, "
        "announcements, interviewer_profiles, assessments, questions "
        "IN SHARE ROW EXCLUSIVE MODE"
    ))

    non_admin_ids = db.session.query(User.id).filter(_non_admin_filter()).subquery()

    # Remove applicant and test history before deleting user accounts.
    AnnouncementRead.query.delete(synchronize_session=False)
    TestAttempt.query.delete(synchronize_session=False)
    InterviewBooking.query.delete(synchronize_session=False)
    Application.query.delete(synchronize_session=False)
    Notification.query.delete(synchronize_session=False)
    ActivityLog.query.delete(synchronize_session=False)
    OutboundMessage.query.delete(synchronize_session=False)
    ContactMessage.query.delete(synchronize_session=False)
    PushSubscription.query.filter(
        PushSubscription.user_id.in_(non_admin_ids)
    ).delete(synchronize_session=False)

    # Preserve public announcements while removing authorship references to
    # accounts that are about to be removed.
    Announcement.query.filter(
        Announcement.author_id.in_(non_admin_ids)
    ).update({Announcement.author_id: None}, synchronize_session=False)

    InterviewSlot.query.filter(
        InterviewSlot.interviewer_id.in_(non_admin_ids)
    ).delete(synchronize_session=False)
    InterviewSlot.query.update(
        {InterviewSlot.is_available: True}, synchronize_session=False
    )
    InterviewerProfile.query.filter(
        InterviewerProfile.user_id.in_(non_admin_ids)
    ).delete(synchronize_session=False)
    User.query.filter(_non_admin_filter()).delete(synchronize_session=False)

    _replace_assessments()
    if actor_user_id is None:
        actor_user_id = User.query.filter_by(role="admin").order_by(User.id).first().id
    db.session.add(ActivityLog(
        user_id=actor_user_id,
        action="test_data_reset",
        details=RESET_MARKER,
    ))
    db.session.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the reset after showing counts and confirming interactively.",
    )
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        if db.engine.dialect.name != "postgresql":
            raise SystemExit(
                "Refusing to run: this reset is intended for the live PostgreSQL database."
            )

        _print_preview()
        if not args.apply:
            print("Preview only. No records were changed. Add --apply to continue.")
            return

        if reset_already_completed():
            print("The one-time applicant data reset has already completed.")
            return

        if input(f'Type "{CONFIRMATION}" to continue: ').strip() != CONFIRMATION:
            print("Confirmation did not match. No records were changed.")
            return

        try:
            apply_reset()
        except Exception:
            db.session.rollback()
            raise

        print("Reset complete. Admin accounts and site content were preserved.")
        print(f"Installed {len(PUZZLE_QUESTIONS)} local assessment questions.")


if __name__ == "__main__":
    main()
