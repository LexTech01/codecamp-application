"""Idempotent email delivery for interview and cohort notifications."""
import logging
from datetime import datetime, timezone

from app import db
from app.celery_app import celery
from app.models.application import Application
from app.models.assessment import TestAttempt
from app.models.interview import InterviewBooking, InterviewSlot
from app.models.user import User
from app.utils.messaging import claim_outbound_message, deliver_outbound_message

log = logging.getLogger("cellusys.notifications")


def queue_notification_task(task, *args):
    """Queue email work, with an inline fallback if the broker is unavailable."""
    try:
        return task.delay(*args)
    except Exception:
        log.exception("Could not queue %s; attempting delivery inline", task.name)
        try:
            return task.run(*args)
        except Exception:
            log.exception("Inline delivery failed for %s", task.name)
            return None


def _send_once(user, *, kind, dedupe_key, subject, text_body):
    if not user or not user.is_active or not user.email:
        return False
    message = claim_outbound_message(
        user_id=user.id,
        recipient=user.email,
        kind=kind,
        dedupe_key=dedupe_key,
        subject=subject,
        body=text_body,
    )
    if message is None:
        return False
    if not deliver_outbound_message(message, text_body):
        raise RuntimeError(f"Email delivery failed for {kind}")
    return True


def _current_applicant(application_id):
    application = db.session.get(Application, int(application_id))
    if not application or not application.is_submitted:
        return None
    if application.pipeline_stage not in ("test_completed", "interview_scheduled"):
        return None
    last_attempt = TestAttempt.query.filter_by(user_id=application.user_id).order_by(
        TestAttempt.completed_at.desc(), TestAttempt.id.desc()
    ).first()
    if not last_attempt or not last_attempt.passed or not last_attempt.completed_at:
        return None
    existing_booking = InterviewBooking.query.filter_by(
        user_id=application.user_id,
    ).filter(InterviewBooking.status.in_(("scheduled", "approved", "completed"))).first()
    if existing_booking:
        return None
    return application


def _available_slots_exist(now=None):
    now = now or datetime.now(timezone.utc)
    today = now.date()
    current_time = now.time().replace(tzinfo=None)
    return InterviewSlot.query.filter(
        InterviewSlot.is_available.is_(True),
        InterviewSlot.slot_date >= today,
        ~InterviewSlot.booking.has(InterviewBooking.status != "cancelled"),
    ).filter(
        db.or_(InterviewSlot.slot_date > today, InterviewSlot.start_time > current_time)
    ).first() is not None


@celery.task(
    bind=True,
    name="app.tasks.notifications.interview_no_slots",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 5},
)
def email_student_no_interview_slots(self, application_id, interview_url):
    """Tell an eligible student there are no interview times open yet."""
    application = _current_applicant(application_id)
    if not application or _available_slots_exist():
        return False

    user = application.user
    text_body = (
        f"Hi {user.first_name},\n\n"
        "You have passed the aptitude test and can schedule an interview, but "
        "there are no interview slots available right now. We will email you "
        "when the next interview slots are added.\n\n"
        f"You can check your interview page here: {interview_url}\n\n"
        "Cellusys CodeCamp"
    )
    return _send_once(
        user,
        kind="interview_no_slots",
        dedupe_key=f"interview-no-slots:{application.id}",
        subject="Cellusys CodeCamp — Interview Slots Not Available Yet",
        text_body=text_body,
    )


@celery.task(
    bind=True,
    name="app.tasks.notifications.interview_slots_available",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 5},
)
def email_students_interview_slots_available(self, batch_key, interview_url):
    """Email eligible, unscheduled students about one newly created slot batch."""
    if not _available_slots_exist():
        return 0

    applications = Application.query.filter(
        Application.is_submitted.is_(True),
        Application.pipeline_stage.in_(("test_completed", "interview_scheduled")),
    ).order_by(Application.id).all()
    sent = 0
    for candidate in applications:
        eligible = _current_applicant(candidate.id)
        if not eligible:
            continue
        user = eligible.user
        body = (
            f"Hi {user.first_name},\n\n"
            "New interview slots are now available. Sign in to choose a time "
            "that works for you. Slots are first come, first served, so a time "
            "may be taken before you book.\n\n"
            f"View available interview times: {interview_url}\n\n"
            "Cellusys CodeCamp"
        )
        if _send_once(
            user,
            kind="interview_slots_available",
            dedupe_key=f"interview-slots:{batch_key}:{eligible.id}",
            subject="Cellusys CodeCamp — Interview Slots Are Available",
            text_body=body,
        ):
            sent += 1
    log.info("Interview slot batch %s emailed to %s eligible applicants", batch_key, sent)
    return sent


@celery.task(
    bind=True,
    name="app.tasks.notifications.cohort_assignment",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 5},
)
def email_student_cohort_assignment(self, application_id, cohort_name, assignment_key, dashboard_url):
    application = db.session.get(Application, int(application_id))
    if not application or application.cohort_name != cohort_name:
        return False
    assigned_at = application.cohort_assigned_at
    if assigned_at is None:
        return False
    if assigned_at.tzinfo is None:
        assigned_at = assigned_at.replace(tzinfo=timezone.utc)
    if assigned_at.astimezone(timezone.utc).isoformat() != assignment_key:
        return False
    user = application.user
    body = (
        f"Hi {user.first_name},\n\n"
        f"You have been added to {cohort_name}. Sign in to your dashboard "
        "to view your program updates and next steps.\n\n"
        f"Dashboard: {dashboard_url}\n\n"
        "Cellusys CodeCamp"
    )
    return _send_once(
        user,
        kind="cohort_assignment",
        dedupe_key=f"cohort-assignment:{application.id}:{assignment_key}",
        subject=f"Cellusys CodeCamp — Added to {cohort_name}",
        text_body=body,
    )


@celery.task(
    bind=True,
    name="app.tasks.notifications.cohort_message",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 5},
)
def email_cohort_message_member(self, user_id, cohort_name, title, message, broadcast_key, dashboard_url):
    user = db.session.get(User, int(user_id))
    if not user or not Application.query.filter_by(
        user_id=user.id,
        cohort_name=cohort_name,
    ).first():
        return False
    body = (
        f"Hi {user.first_name},\n\n"
        f"Message from Cellusys CodeCamp — {cohort_name}\n"
        f"{title}\n\n{message}\n\n"
        f"Sign in to your dashboard to see cohort updates: {dashboard_url}\n\n"
        "Cellusys CodeCamp"
    )
    return _send_once(
        user,
        kind="cohort_message",
        dedupe_key=f"cohort-message:{broadcast_key}:{user.id}",
        subject=f"{cohort_name}: {title}",
        text_body=body,
    )
