"""JSON API endpoints for AJAX interactions."""
import json
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify, url_for, current_app, session
from flask_login import login_required, current_user
from app import db, limiter
from app.models.application import Application
from app.models.assessment import Assessment, Question, TestAttempt, MAX_TEST_ATTEMPTS
from app.models.interview import InterviewSlot, InterviewBooking
from app.models.announcement import AnnouncementRead
from app.models.notification import Notification
from app.utils import outbox
from app.utils.helpers import calculate_score
from app.utils.email import send_mail
from app.utils.sheets import queue_application_sync
from app.utils.webpush import enqueue_push
from app.utils.webpush import endpoint_hash, is_push_configured, valid_push_endpoint
from app.models.push_subscription import PushSubscription
import base64
import binascii
import re

api_bp = Blueprint("api", __name__)

_BASE64URL = re.compile(r"^[A-Za-z0-9_-]+$")


def _valid_push_key(value, expected_length):
    if not isinstance(value, str) or not _BASE64URL.fullmatch(value):
        return False
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        return False
    return len(decoded) == expected_length


@api_bp.route("/push/config")
@login_required
def push_config():
    enabled = is_push_configured()
    return jsonify({
        "enabled": enabled,
        "public_key": current_app.config["VAPID_PUBLIC_KEY"] if enabled else "",
        "subscription_count": PushSubscription.query.filter_by(
            user_id=current_user.id
        ).count(),
    })


@api_bp.route("/push/subscriptions", methods=["POST"])
@login_required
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
    if not _valid_push_key(p256dh, 65) or not _valid_push_key(auth, 16):
        return jsonify({"error": "The browser push keys are invalid."}), 400

    hashed_endpoint = endpoint_hash(endpoint)
    subscription = PushSubscription.query.filter_by(
        endpoint_hash=hashed_endpoint
    ).with_for_update().first()
    now = datetime.now(timezone.utc)
    if subscription is None:
        subscription = PushSubscription(
            user_id=current_user.id,
            endpoint=endpoint,
            endpoint_hash=hashed_endpoint,
            p256dh=p256dh,
            auth=auth,
            created_at=now,
        )
        db.session.add(subscription)
    else:
        # A push endpoint belongs to one browser profile. If another account
        # is now active in that browser, move only this device to that account.
        subscription.user_id = current_user.id
        subscription.endpoint = endpoint
        subscription.p256dh = p256dh
        subscription.auth = auth
    subscription.updated_at = now
    db.session.commit()
    session["push_endpoint_hash"] = hashed_endpoint
    return jsonify({"success": True})


@api_bp.route("/push/subscriptions", methods=["DELETE"])
@login_required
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
    if session.get("push_endpoint_hash") == endpoint_hash(endpoint):
        session.pop("push_endpoint_hash", None)
    return jsonify({"success": True})


def _interviewee_can_book():
    """Return True if the current student may book/reschedule an interview."""
    app_record = Application.query.filter_by(user_id=current_user.id).first()
    if not app_record:
        return False
    if app_record.pipeline_stage == "interview_scheduled":
        approved_booking = InterviewBooking.query.filter_by(
            user_id=current_user.id,
            status="approved",
        ).first()
        if approved_booking:
            return False
        return True
    if app_record.pipeline_stage == "test_completed":
        last_attempt = TestAttempt.query.filter_by(user_id=current_user.id).order_by(
            TestAttempt.completed_at.desc()
        ).first()
        return bool(last_attempt and last_attempt.passed)
    return False


def _local_now():
    """Current wall-clock time (slots are stored in the app's local time — UTC)."""
    now = datetime.now(timezone.utc)
    return now.date(), now.time().replace(tzinfo=None)


def _available_interview_slots_query():
    return InterviewSlot.query.filter(
        InterviewSlot.is_available.is_(True),
        ~InterviewSlot.booking.has(InterviewBooking.status != "cancelled"),
    )


@api_bp.route("/notifications")
@login_required
def get_notifications():
    notifs = Notification.query.filter_by(user_id=current_user.id).order_by(
        Notification.created_at.desc()
    ).limit(20).all()
    return jsonify([
        {
            "id": n.id,
            "title": n.title,
            "message": n.message,
            "link": n.link,
            "is_read": n.is_read,
            "created_at": n.created_at.strftime("%b %d, %Y %I:%M %p"),
        }
        for n in notifs
    ])


@api_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notif_id):
    notif = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    notif.is_read = True
    db.session.commit()
    return jsonify({"success": True})


@api_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify({"success": True})


@api_bp.route("/assessment/<int:assessment_id>/submit", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def submit_assessment(assessment_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
        return jsonify({"error": "Submit answers as a JSON object."}), 400
    try:
        time_taken = int(data.get("time_taken", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Time taken must be a non-negative integer."}), 400
    if time_taken < 0:
        return jsonify({"error": "Time taken must be a non-negative integer."}), 400
    answers = data["answers"]
    assessment = Assessment.query.get_or_404(assessment_id)
    if not current_user.is_active or current_user.role != "student":
        return jsonify({"error": "Only active student accounts can submit assessments."}), 403
    if not assessment.is_active:
        return jsonify({"error": "This assessment is no longer available."}), 404

    app_record = Application.query.filter_by(user_id=current_user.id).first()
    if (
        app_record is None
        or not app_record.is_submitted
        or app_record.pipeline_stage not in ("test_invited", "test_completed")
    ):
        return jsonify({"error": "You are not eligible to take this assessment."}), 403

    # Reject resubmission after a passed attempt — prevents score overwrite.
    last_completed = TestAttempt.query.filter_by(
        user_id=current_user.id, assessment_id=assessment_id
    ).filter(TestAttempt.completed_at.isnot(None)).order_by(
        TestAttempt.completed_at.desc()
    ).first()
    if last_completed and last_completed.passed:
        return jsonify({"error": "Assessment already submitted"}), 400

    # Enforce the retry cap server-side (mirrors take_assessment) so the
    # attempt limit cannot be bypassed by posting directly to this endpoint.
    if app_record and (app_record.test_attempts or 0) >= MAX_TEST_ATTEMPTS:
        return jsonify({
            "error": f"You've used all {MAX_TEST_ATTEMPTS} attempts. Please contact support."
        }), 403

    # A submission must belong to an attempt opened through the assessment page.
    attempt = TestAttempt.query.filter_by(
        user_id=current_user.id, assessment_id=assessment_id
    ).filter(TestAttempt.completed_at.is_(None)).first()
    if not attempt:
        return jsonify({"error": "No active attempt found. Open the assessment before submitting."}), 400
    questions = Question.query.filter_by(assessment_id=assessment_id).all()
    earned = 0
    total = 0
    for q in questions:
        if q.correct_answer is None:
            # Question not yet keyed with an answer — skip it rather than
            # counting it against the applicant.
            continue
        total += q.points
        selected = answers.get(str(q.id))
        if selected is None:
            continue
        try:
            selected = int(selected)
        except (TypeError, ValueError):
            continue
        if selected == q.correct_answer:
            earned += q.points
    score, passed = calculate_score(earned, total, assessment.pass_score)

    # Enforce the time limit server-side. The browser timer is only cosmetic
    # (it can be paused/resumed via localStorage), so the real deadline is
    # when the attempt started plus the assessment duration.
    started = attempt.started_at or datetime.now(timezone.utc)
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    timed_out = False
    duration_minutes = assessment.duration_minutes or 0
    if duration_minutes > 0:
        deadline = started + timedelta(minutes=duration_minutes)
        # Small grace period covers the timer's zero-tick auto-submit plus
        # network latency on the final request.
        timed_out = datetime.now(timezone.utc) > deadline + timedelta(seconds=60)
    if timed_out:
        # A late submission still counts as a consumed attempt (so the cap can't
        # be bypassed by taking unlimited time) and never passes, regardless of
        # how many answers were correct.
        passed = False

    attempt.answers = json.dumps(answers)
    attempt.earned_points = earned
    attempt.total_points = total
    attempt.score = score
    attempt.passed = passed
    attempt.completed_at = datetime.now(timezone.utc)
    attempt.time_taken_seconds = time_taken
    if app_record:
        app_record.test_score = score
        app_record.test_attempts = (app_record.test_attempts or 0) + 1
        app_record.last_test_attempt_date = datetime.now(timezone.utc)

        details = f"Score: {score}% (Attempt {app_record.test_attempts if app_record else 1})"
        if not attempt.passed and app_record.test_attempts >= MAX_TEST_ATTEMPTS:
            app_record.pipeline_stage = "rejected"
            app_record.status = "rejected"
            app_record.rejection_reason = "Not selected after three unsuccessful aptitude test attempts."
            app_record.can_reapply = False
            app_record.version += 1
            outbox.transition(
                current_user.id,
                action="application_rejected",
                details=details,
                title="Application Rejected",
                message="You have used all aptitude test attempts without passing.",
                link=url_for("student.dashboard"),
                push=True,
                dedupe_key=f"student-test-rejection:{app_record.id}",
            )
        elif attempt.passed:
            app_record.pipeline_stage = "test_completed"
            app_record.status = "test_completed"
            outbox.transition(
                current_user.id,
                action="test_completed",
                details=details,
                title="Test Passed!",
                message=f"You scored {score}%. Interview scheduling is now available.",
                link=url_for("student.interview_schedule"),
                push=True,
                dedupe_key=f"student-test-passed:{attempt.id}",
            )
        elif timed_out:
            app_record.pipeline_stage = "test_completed"
            app_record.status = "test_completed"
            outbox.transition(
                current_user.id,
                action="test_completed",
                details=details,
                title="Test Time Expired",
                message=f"Your time for the test ran out. You scored {score}%. You can retake the test.",
                link=url_for("student.assessment_list"),
                push=True,
                dedupe_key=f"student-test-timeout:{attempt.id}",
            )
        else:
            app_record.pipeline_stage = "test_completed"
            app_record.status = "test_completed"
            outbox.transition(
                current_user.id,
                action="test_completed",
                details=details,
                title="Test Completed",
                message=f"You scored {score}%. Minimum pass score is {assessment.pass_score}%. You can retake the test.",
                link=url_for("student.assessment_list"),
                push=True,
                dedupe_key=f"student-test-failed:{attempt.id}",
            )
    else:
        outbox.log(
            current_user.id,
            "test_completed",
            f"Score: {score}% (Attempt {app_record.test_attempts if app_record else 1})",
        )
    db.session.commit()
    if app_record:
        queue_application_sync(app_record.id)
        if attempt.passed:
            from app.tasks.notifications import (
                email_student_no_interview_slots,
                queue_notification_task,
            )
            queue_notification_task(
                email_student_no_interview_slots,
                app_record.id,
                url_for("student.interview_schedule", _external=True),
            )

    push_notification_ids = [
        notification.id
        for notification in Notification.query.filter(
            Notification.user_id == current_user.id,
            Notification.push_status == "pending",
        ).all()
    ]
    if push_notification_ids:
        enqueue_push(push_notification_ids)

    return jsonify({
        "success": True,
        "score": score,
        "passed": attempt.passed,
        "attempt_id": attempt.id,
    })


@api_bp.route("/interview/available-dates")
@login_required
@limiter.limit("60 per minute")
def available_dates():
    if not _interviewee_can_book():
        return jsonify({"error": "Interview not available until the assessment is passed."}), 403
    today, current_time = _local_now()
    slots = _available_interview_slots_query().filter(
        InterviewSlot.slot_date >= today
    ).all()
    dates = sorted({
        s.slot_date.isoformat()
        for s in slots
        if s.slot_date != today or s.start_time > current_time
    })
    return jsonify({"dates": dates})


@api_bp.route("/interview/slots/<date_str>")
@login_required
def slots_for_date(date_str):
    if not _interviewee_can_book():
        return jsonify({"error": "Interview not required until the assessment is passed."}), 403
    today, current_time = _local_now()
    slot_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    slots = _available_interview_slots_query().filter_by(slot_date=slot_date).all()
    available = []
    for s in slots:
        if s.slot_date == today and s.start_time <= current_time:
            continue
        available.append({
            "id": s.id,
            "start": s.start_time.strftime("%H:%M"),
            "end": s.end_time.strftime("%H:%M"),
            "label": s.formatted_time,
        })
    return jsonify({"slots": available})


@api_bp.route("/interview/book", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def book_interview():
    if not _interviewee_can_book():
        return jsonify({"error": "You must pass the assessment before booking an interview."}), 403
    data = request.get_json() or {}
    slot_id = data.get("slot_id")
    today, current_time = _local_now()

    approved_booking = InterviewBooking.query.filter_by(
        user_id=current_user.id,
        status="approved",
    ).first()
    if approved_booking:
        return jsonify({
            "error": "Your interview has been approved and can no longer be rescheduled or cancelled."
        }), 409

    # Atomic check-then-set with a real row lock — prevents double-booking.
    # NOTE: with_for_update() must be combined with filter_by().first(); the
    # legacy Query.get()/get_or_404() ignores the lock clause.
    slot = InterviewSlot.query.filter_by(id=slot_id).with_for_update().first_or_404()
    if InterviewBooking.query.filter_by(slot_id=slot.id, status="scheduled").first():
        db.session.rollback()
        return jsonify({"error": "Slot no longer available"}), 400
    if slot.slot_date < today or (slot.slot_date == today and slot.start_time <= current_time):
        db.session.rollback()
        return jsonify({"error": "This time slot has already passed."}), 400

    # Cancel any other active booking the user currently holds (frees its slot).
    existing = InterviewBooking.query.filter_by(user_id=current_user.id, status="scheduled").first()
    admin_notices = []
    if existing:
        existing.status = "cancelled"
        existing.slot.is_available = True
        old_slot = existing.slot
        admin_notices.append(outbox.notify(
            old_slot.interviewer_id,
            "Interview Booking Changed",
            f"An interview booking for {old_slot.formatted_date} at {old_slot.formatted_time} was changed.",
            url_for("admin.interviews"),
            push=True,
        ))

    # Reuse the slot's existing booking row (it may be a cancelled one) instead
    # of inserting a new row — slot_id is UNIQUE, so a new row would raise
    # IntegrityError and break re-booking after a cancel.
    booking = slot.booking
    if booking is None:
        booking = InterviewBooking(user_id=current_user.id, slot_id=slot.id)
        db.session.add(booking)
    booking.user_id = current_user.id
    booking.status = "scheduled"
    booking.notes = None
    slot.is_available = False
    db.session.add(booking)

    app_record = Application.query.filter_by(user_id=current_user.id).first()
    if app_record:
        app_record.pipeline_stage = "interview_scheduled"
        app_record.status = "interview_scheduled"
        app_record.updated_at = datetime.now(timezone.utc)

    db.session.flush()
    student_notification = outbox.notify(
        current_user.id,
        "Interview Slot Selected",
        f"Your interview slot for {slot.formatted_date} at {slot.formatted_time} is awaiting admin approval.",
        push=True,
        dedupe_key=f"interview-scheduled:{booking.id}:{datetime.now(timezone.utc).isoformat()}",
    )
    admin_notices.append(outbox.notify(
        slot.interviewer_id,
        "Interview Booked",
        f"An interview was booked for {slot.formatted_date} at {slot.formatted_time}.",
        url_for("admin.interviews"),
        push=True,
    ))
    outbox.log(current_user.id, "interview_booked", f"Slot {slot_id}")
    db.session.commit()
    if app_record:
        queue_application_sync(app_record.id)
    enqueue_push([notice.id for notice in admin_notices] + [student_notification.id])
    send_mail(
        recipient=current_user.email,
        subject="Cellusys CodeCamp — Interview Slot Awaiting Approval",
        text_body=(
            f"Hi {current_user.first_name},\n\n"
            f"You selected {slot.formatted_date} at {slot.formatted_time} for your interview.\n"
            f"Your slot is awaiting approval from an admin.\n"
            f"Location: Cellusys Academy, Kwabenya Musuku Roundabout, Accra, Ghana.\n\n"
            f"Log in to your dashboard to see the approval status. You may reschedule or cancel while it is pending.\n\n"
            f"Cellusys CodeCamp"
        ),
        html_body=(
            f"<h2>Interview Slot Selected</h2>"
            f"<p>Hi {current_user.first_name},</p>"
            f"<p>You selected "
            f"<strong>{slot.formatted_date}</strong> at <strong>{slot.formatted_time}</strong>.</p>"
            f"<p>Your slot is awaiting approval from an admin.</p>"
            f"<p>Location: <strong>Cellusys Academy, Kwabenya Musuku Roundabout, Accra, Ghana</strong>.</p>"
            f"<p>Log in to your dashboard to see the approval status. You may reschedule or cancel while it is pending.</p>"
        ),
    )
    return jsonify({
        "success": True,
        "date": slot.formatted_date,
        "time": slot.formatted_time,
        "booking_id": booking.id,
    })


@api_bp.route("/interview/cancel/<int:booking_id>", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def cancel_interview(booking_id):
    booking = InterviewBooking.query.filter_by(id=booking_id, user_id=current_user.id).first_or_404()
    if booking.status == "approved":
        return jsonify({
            "error": "An approved interview cannot be rescheduled or cancelled."
        }), 409
    if booking.status not in ("scheduled",):
        return jsonify({"error": "Only a pending interview booking can be cancelled."}), 400
    booking.status = "cancelled"
    if booking.slot:
        booking.slot.is_available = True
        slot_info = (booking.slot.formatted_date, booking.slot.formatted_time)
        admin_notice = outbox.notify(
            booking.slot.interviewer_id,
            "Interview Cancelled",
            f"An interview booking for {slot_info[0]} at {slot_info[1]} was cancelled.",
            url_for("admin.interviews"),
            push=True,
        )
    else:
        slot_info = None
        admin_notice = None
    app_record = Application.query.filter_by(user_id=current_user.id).first()
    if app_record and app_record.pipeline_stage in ("interview_scheduled", "interview_completed"):
        app_record.pipeline_stage = "test_completed"
        app_record.status = "test_completed"
        app_record.updated_at = datetime.now(timezone.utc)
    db.session.commit()
    if app_record:
        queue_application_sync(app_record.id)
    student_cancel_notice = outbox.notify(
        current_user.id,
        "Interview Cancelled",
        "Your interview booking has been cancelled.",
        url_for("student.interview_schedule"),
        push=True,
        dedupe_key=f"student-interview-cancelled:{booking.id}:{datetime.now(timezone.utc).isoformat()}",
    )
    db.session.commit()
    if admin_notice is not None:
        enqueue_push([admin_notice.id, student_cancel_notice.id])
    if slot_info:
        send_mail(
            recipient=current_user.email,
            subject="Cellusys CodeCamp — Interview Cancelled",
            text_body=(
                f"Hi {current_user.first_name},\n\n"
                f"Your interview on {slot_info[0]} at {slot_info[1]} has been cancelled.\n"
                f"Log in to reschedule at a time that works for you.\n\n"
                f"Cellusys CodeCamp"
            ),
        )
    return jsonify({"success": True})


@api_bp.route("/announcements/<int:ann_id>/read", methods=["POST"])
@login_required
def mark_announcement_read(ann_id):
    existing = AnnouncementRead.query.filter_by(
        user_id=current_user.id, announcement_id=ann_id
    ).first()
    if not existing:
        db.session.add(AnnouncementRead(user_id=current_user.id, announcement_id=ann_id))
        db.session.commit()
    return jsonify({"success": True})


@api_bp.route("/theme", methods=["POST"])
@login_required
def set_theme():
    theme = request.get_json().get("theme", "dark")
    if theme in ("dark", "light"):
        current_user.theme = theme
        db.session.commit()
    return jsonify({"success": True, "theme": current_user.theme})
