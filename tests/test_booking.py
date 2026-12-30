"""Integration tests for interview booking lifecycle."""
from datetime import datetime, date, timedelta, timezone
from app import db
from app.models.user import User
from app.models.application import Application
from app.models.assessment import Assessment, TestAttempt
from app.models.interview import InterviewSlot, InterviewBooking
from app.models.notification import Notification


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True
        sess["_sess_v"] = 1


def _make_scheduled_booking(app, admin_email, student_email, stage="interview_scheduled"):
    with app.app_context():
        admin = User(email=admin_email, first_name="Admin", last_name="X", role="admin")
        admin.set_password("pass")
        student = User(email=student_email, first_name="Stu", last_name="Y", role="student")
        student.set_password("pass")
        db.session.add_all([admin, student])
        db.session.commit()
        admin_id = admin.id
        student_id = student.id
        app_record = Application(
            user_id=student_id, pipeline_stage=stage, is_submitted=True,
        )
        slot = InterviewSlot(
            interviewer_id=admin_id, slot_date=date.today() + timedelta(days=3),
            start_time=datetime.strptime("09:00", "%H:%M").time(),
            end_time=datetime.strptime("10:00", "%H:%M").time(),
        )
        db.session.add_all([app_record, slot])
        db.session.commit()
        slot_id = slot.id
        assessment = Assessment(title="Test", pass_score=70)
        db.session.add(assessment)
        db.session.commit()
        db.session.add(TestAttempt(
            user_id=student_id,
            assessment_id=assessment.id,
            passed=True,
            completed_at=datetime.now(timezone.utc),
        ))
        booking = InterviewBooking(user_id=student_id, slot_id=slot_id, status="scheduled")
        slot.is_available = False
        db.session.add(booking)
        db.session.commit()
        return admin_id, booking.id


def test_create_slot(client, app):
    with app.app_context():
        admin = User(email="admin@test.com", first_name="Admin", last_name="User",
                     role="admin")
        admin.set_password("pass")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    _login(client, admin_id)
    resp = client.post("/admin/interviews/slots", data={
        "slot_date": (date.today() + timedelta(days=7)).isoformat(),
        "times": ["09:00-10:00", "10:00-11:00"],
    })
    assert resp.status_code == 302

    with app.app_context():
        slots = InterviewSlot.query.all()
        assert len(slots) == 2


def test_admin_can_create_custom_time_slots(client, app):
    with app.app_context():
        admin = User(
            email="admin-custom-time@test.com",
            first_name="Admin",
            last_name="User",
            role="admin",
        )
        admin.set_password("pass")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    _login(client, admin_id)
    slot_date = date.today() + timedelta(days=7)
    response = client.post(
        "/admin/interviews/slots",
        data={
            "slot_date": slot_date.isoformat(),
            "start_times": ["09:30", "13:15"],
            "end_times": ["10:15", "14:00"],
        },
    )

    assert response.status_code == 302
    with app.app_context():
        slots = InterviewSlot.query.filter_by(slot_date=slot_date).order_by(
            InterviewSlot.start_time
        ).all()
        assert [
            (slot.start_time.strftime("%H:%M"), slot.end_time.strftime("%H:%M"))
            for slot in slots
        ] == [("09:30", "10:15"), ("13:15", "14:00")]


def test_admin_custom_time_rejects_end_before_start(client, app):
    with app.app_context():
        admin = User(
            email="admin-invalid-time@test.com",
            first_name="Admin",
            last_name="User",
            role="admin",
        )
        admin.set_password("pass")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    _login(client, admin_id)
    response = client.post(
        "/admin/interviews/slots",
        data={
            "slot_date": (date.today() + timedelta(days=7)).isoformat(),
            "start_times": ["14:00"],
            "end_times": ["13:00"],
        },
    )

    assert response.status_code == 302
    with app.app_context():
        assert InterviewSlot.query.count() == 0


def test_cancel_booking_frees_slot(client, app):
    with app.app_context():
        admin = User(email="admin2@test.com", first_name="A", last_name="B",
                     role="admin")
        admin.set_password("p")
        student = User(email="stu@test.com", first_name="S", last_name="T",
                       role="student")
        student.set_password("p")
        db.session.add_all([admin, student])
        db.session.commit()
        admin_id = admin.id

        slot = InterviewSlot(
            interviewer_id=admin_id, slot_date=date.today() + timedelta(days=5),
            start_time=datetime.strptime("09:00", "%H:%M").time(),
            end_time=datetime.strptime("10:00", "%H:%M").time(),
        )
        db.session.add(slot)
        db.session.commit()
        slot_id = slot.id

        booking = InterviewBooking(
            user_id=student.id, slot_id=slot_id, status="scheduled",
        )
        slot.is_available = False
        db.session.add(booking)
        db.session.commit()
        booking_id = booking.id

    _login(client, admin_id)
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"status": "cancelled"})
    assert resp.status_code == 302

    with app.app_context():
        updated = InterviewBooking.query.get(booking_id)
        assert updated.status == "cancelled"
        slot = InterviewSlot.query.get(slot_id)
        assert slot.is_available is True


def _approve_booking(client, booking_id):
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"status": "approved"})
    assert resp.status_code == 302
    return resp


def test_approve_interview(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "approve@test.com", "stu-approve@test.com"
    )
    _login(client, admin_id)
    resp = _approve_booking(client, booking_id)

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        assert booking.status == "approved"
        notif = Notification.query.filter_by(
            user_id=booking.user_id, title="Interview Approved"
        ).first()
        assert notif is not None


def test_approved_booking_locked_for_student(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "locked-admin@test.com", "locked-student@test.com"
    )
    _login(client, admin_id)
    _approve_booking(client, booking_id)

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        student_id = booking.user_id

    _login(client, student_id)

    page = client.get("/student/interview")
    assert page.status_code == 200
    assert b"Interview approved" in page.data
    assert b"cannot reschedule or cancel" in page.data
    assert b"id=\"rescheduleBooking\"" not in page.data
    assert b"id=\"cancelBooking\"" not in page.data

    cancel = client.post(f"/api/interview/cancel/{booking_id}")
    assert cancel.status_code == 409

    dates = client.get("/api/interview/available-dates")
    assert dates.status_code == 403

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        assert booking.status == "approved"


def test_empty_interview_schedule_explains_new_slots_will_be_emailed(client, app):
    with app.app_context():
        student = User(email="empty-slots@test.com", first_name="Empty", last_name="Slots")
        student.set_password("pass")
        db.session.add(student)
        db.session.flush()
        application = Application(
            user_id=student.id,
            is_submitted=True,
            pipeline_stage="test_completed",
        )
        assessment = Assessment(title="Aptitude", pass_score=70)
        db.session.add_all([application, assessment])
        db.session.flush()
        db.session.add(TestAttempt(
            user_id=student.id,
            assessment_id=assessment.id,
            score=85,
            passed=True,
            completed_at=datetime.now(timezone.utc),
        ))
        db.session.commit()
        student_id = student.id

    _login(client, student_id)

    response = client.get("/student/interview")

    assert response.status_code == 200
    assert b"No interview slots are available right now." in response.data
    assert b"We\xe2\x80\x99ll email you when new interview times are added." in response.data


def test_interviews_page_renders_approved_booking(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "render@test.com", "stu-render@test.com"
    )
    _login(client, admin_id)
    _approve_booking(client, booking_id)
    resp = client.get("/admin/interviews")
    assert resp.status_code == 200
    assert b"approved" in resp.data
    assert b"Passed" in resp.data
    assert b"Failed" in resp.data
    assert b"Waitlisted" not in resp.data
    assert b"Rating" not in resp.data


def test_interviews_page_shows_scheduled_actions(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "render2@test.com", "stu-render2@test.com"
    )
    _login(client, admin_id)
    resp = client.get("/admin/interviews")
    assert resp.status_code == 200
    assert b"Approve Interview" in resp.data
    assert b"Cancel Booking" in resp.data
    assert b"Decision recorded" not in resp.data


def test_decision_requires_approved(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "gate2@test.com", "stu-gate2@test.com"
    )
    _login(client, admin_id)
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"result": "passed"})
    assert resp.status_code == 302

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        assert booking.status == "scheduled"
        app_record = Application.query.filter_by(user_id=booking.user_id).first()
        assert app_record.pipeline_stage == "interview_scheduled"


def test_booking_passed_accepts_and_records(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "pass@test.com", "stu-pass@test.com"
    )
    with app.app_context():
        before = Application.query.filter(
            Application.user_id == InterviewBooking.query.get(booking_id).user_id
        ).first().version
    _login(client, admin_id)
    _approve_booking(client, booking_id)
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"result": "passed"})
    assert resp.status_code == 302

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        assert booking.status == "completed"
        app_record = Application.query.filter_by(user_id=booking.user_id).first()
        assert app_record.pipeline_stage == "accepted"
        assert app_record.version == before + 1


def test_booking_failed_rejects_with_reason(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "fail@test.com", "stu-fail@test.com"
    )
    _login(client, admin_id)
    _approve_booking(client, booking_id)
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"result": "failed", "rejection_reason": "Poor fit"})
    assert resp.status_code == 302

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        assert booking.status == "completed"
        app_record = Application.query.filter_by(user_id=booking.user_id).first()
        assert app_record.pipeline_stage == "rejected"
        assert app_record.rejection_reason == "Poor fit"
        assert app_record.can_reapply is False


def test_booking_waitlist_rejected_after_approval(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "wl@test.com", "stu-wl@test.com"
    )
    _login(client, admin_id)
    _approve_booking(client, booking_id)
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"result": "waitlisted"})
    assert resp.status_code == 302

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        assert booking.status == "approved"
        app_record = Application.query.filter_by(user_id=booking.user_id).first()
        assert app_record.pipeline_stage == "interview_scheduled"


def test_notes_only_save_allowed(client, app):
    admin_id, booking_id = _make_scheduled_booking(
        app, "notes@test.com", "stu-notes@test.com"
    )
    _login(client, admin_id)
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"status": "scheduled", "admin_notes": "solid"})
    assert resp.status_code == 302

    with app.app_context():
        booking = InterviewBooking.query.get(booking_id)
        assert booking.status == "scheduled"
        assert booking.admin_notes == "solid"
        app_record = Application.query.filter_by(user_id=booking.user_id).first()
        assert app_record.pipeline_stage == "interview_scheduled"


def test_book_requires_passed_test(client, app):
    with app.app_context():
        admin = User(email="admin-gate@test.com", first_name="A", last_name="G", role="admin")
        admin.set_password("p")
        student = User(email="stu-gate@test.com", first_name="S", last_name="G", role="student")
        student.set_password("p")
        db.session.add_all([admin, student])
        db.session.commit()
        admin_id = admin.id
        student_id = student.id
        assessment = Assessment(title="Gate Test", pass_score=70.0)
        db.session.add(assessment)
        slot = InterviewSlot(
            interviewer_id=admin_id,
            slot_date=date.today() + timedelta(days=3),
            start_time=datetime.strptime("10:00", "%H:%M").time(),
            end_time=datetime.strptime("10:30", "%H:%M").time(),
        )
        db.session.add(slot)
        db.session.commit()
        slot_id = slot.id
        assessment_id = assessment.id

    _login(client, student_id)

    resp = client.get("/api/interview/available-dates")
    assert resp.status_code == 403

    resp = client.post("/api/interview/book", json={"slot_id": slot_id})
    assert resp.status_code == 403

    with app.app_context():
        app_record = Application(user_id=student_id, pipeline_stage="test_completed", is_submitted=True)
        attempt = TestAttempt(
            user_id=student_id, assessment_id=assessment_id,
            passed=True, score=80.0,
            completed_at=datetime.now(timezone.utc),
        )
        db.session.add_all([app_record, attempt])
        db.session.commit()

    resp = client.post("/api/interview/book", json={"slot_id": slot_id})
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True
    with app.app_context():
        notice = Notification.query.filter_by(
            user_id=admin_id,
            title="Interview Booked",
        ).one()
        assert "was booked" in notice.message


def test_elapsed_slot_hidden(client, app):
    with app.app_context():
        admin = User(email="admin-elapsed@test.com", first_name="E", last_name="G", role="admin")
        admin.set_password("p")
        student = User(email="stu-elapsed@test.com", first_name="E", last_name="G", role="student")
        student.set_password("p")
        db.session.add_all([admin, student])
        db.session.commit()
        admin_id = admin.id
        student_id = student.id
        app_record = Application(user_id=student_id, pipeline_stage="interview_scheduled", is_submitted=True)
        past_slot = InterviewSlot(
            interviewer_id=admin_id,
            slot_date=date.today(),
            start_time=datetime.strptime("00:01", "%H:%M").time(),
            end_time=datetime.strptime("00:31", "%H:%M").time(),
        )
        db.session.add_all([app_record, past_slot])
        db.session.commit()

    _login(client, student_id)
    resp = client.get(f"/api/interview/slots/{date.today().isoformat()}")
    assert resp.status_code == 200
    assert resp.get_json()["slots"] == []

    resp = client.get("/api/interview/available-dates")
    assert resp.status_code == 200
    assert date.today().isoformat() not in resp.get_json()["dates"]


def test_future_slots_beyond_30_days_are_visible(client, app):
    with app.app_context():
        admin = User(
            email="admin-far-slot@test.com",
            first_name="A",
            last_name="F",
            role="admin",
        )
        admin.set_password("p")
        student = User(
            email="student-far-slot@test.com",
            first_name="S",
            last_name="F",
            role="student",
        )
        student.set_password("p")
        db.session.add_all([admin, student])
        db.session.flush()
        db.session.add(
            Application(
                user_id=student.id,
                pipeline_stage="interview_scheduled",
                is_submitted=True,
            )
        )
        db.session.commit()
        admin_id = admin.id
        student_id = student.id
        slot_date = (date.today() + timedelta(days=45)).isoformat()

    _login(client, admin_id)
    create_resp = client.post(
        "/admin/interviews/slots",
        data={"slot_date": slot_date, "times": ["09:00-10:00"]},
    )
    assert create_resp.status_code == 302
    with app.app_context():
        slot = InterviewSlot.query.filter_by(slot_date=date.fromisoformat(slot_date)).one()
        assert slot.is_available is True
        slot_id = slot.id

    _login(client, student_id)
    dates_resp = client.get("/api/interview/available-dates")
    assert dates_resp.status_code == 200
    assert slot_date in dates_resp.get_json()["dates"]

    slots_resp = client.get(f"/api/interview/slots/{slot_date}")
    assert slots_resp.status_code == 200
    assert [item["id"] for item in slots_resp.get_json()["slots"]] == [slot_id]


def test_cancelled_booking_slot_is_visible_again(client, app):
    with app.app_context():
        admin = User(
            email="admin-released-slot@test.com",
            first_name="A",
            last_name="R",
            role="admin",
        )
        admin.set_password("p")
        student = User(
            email="student-released-slot@test.com",
            first_name="S",
            last_name="R",
            role="student",
        )
        student.set_password("p")
        db.session.add_all([admin, student])
        db.session.flush()
        db.session.add(
            Application(
                user_id=student.id,
                pipeline_stage="interview_scheduled",
                is_submitted=True,
            )
        )
        slot = InterviewSlot(
            interviewer_id=admin.id,
            slot_date=date.today() + timedelta(days=7),
            start_time=datetime.strptime("09:00", "%H:%M").time(),
            end_time=datetime.strptime("10:00", "%H:%M").time(),
            is_available=True,
        )
        db.session.add(slot)
        db.session.flush()
        db.session.add(
            InterviewBooking(user_id=student.id, slot_id=slot.id, status="cancelled")
        )
        db.session.commit()
        student_id = student.id
        slot_id = slot.id
        slot_date = slot.slot_date.isoformat()

    _login(client, student_id)
    dates_resp = client.get("/api/interview/available-dates")
    assert dates_resp.status_code == 200
    assert slot_date in dates_resp.get_json()["dates"]

    slots_resp = client.get(f"/api/interview/slots/{slot_date}")
    assert slots_resp.status_code == 200
    assert [item["id"] for item in slots_resp.get_json()["slots"]] == [slot_id]


def test_create_slot_rejects_overlap(client, app):
    with app.app_context():
        admin = User(email="admin-overlap@test.com", first_name="O", last_name="V", role="admin")
        admin.set_password("p")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id
        slot = InterviewSlot(
            interviewer_id=admin_id,
            slot_date=date.today() + timedelta(days=9),
            start_time=datetime.strptime("09:00", "%H:%M").time(),
            end_time=datetime.strptime("10:00", "%H:%M").time(),
        )
        db.session.add(slot)
        db.session.commit()

    _login(client, admin_id)
    resp = client.post("/admin/interviews/slots", data={
        "slot_date": (date.today() + timedelta(days=9)).isoformat(),
        "times": ["09:30-10:30"],
    })
    assert resp.status_code == 302

    with app.app_context():
        assert InterviewSlot.query.count() == 1  # overlapping slot not created


def test_create_slots_capped_at_four_per_day(client, app):
    with app.app_context():
        admin = User(email="admin-cap@test.com", first_name="C", last_name="A",
                     role="admin")
        admin.set_password("p")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    _login(client, admin_id)
    target = (date.today() + timedelta(days=6)).isoformat()
    resp = client.post("/admin/interviews/slots", data={
        "slot_date": target,
        "times": [
            "12:00-13:00", "14:00-15:00", "16:00-17:00", "18:00-19:00",
            "20:00-21:00",
        ],
    })
    assert resp.status_code == 302

    with app.app_context():
        slots = InterviewSlot.query.all()
        assert len(slots) == 4  # fifth slot rejected by the daily cap
        for s in slots:
            assert s.start_time < datetime.strptime("19:00", "%H:%M").time()


def test_creating_interview_slots_queues_availability_email_batch(client, app, monkeypatch):
    with app.app_context():
        admin = User(email="slot-batch-admin@test.com", first_name="Slot", last_name="Admin", role="admin")
        admin.set_password("pass")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id
    _login(client, admin_id)
    queued = []
    monkeypatch.setattr(
        "app.tasks.notifications.queue_notification_task",
        lambda task, *args: queued.append((task.name, args)),
    )

    response = client.post("/admin/interviews/slots", data={
        "slot_date": (date.today() + timedelta(days=6)).isoformat(),
        "times": ["09:00-09:30", "10:00-10:30"],
    })

    assert response.status_code == 302
    assert len(queued) == 1
    assert queued[0][0] == "app.tasks.notifications.interview_slots_available"


def test_cancel_completed_reverts_stage(client, app):
    with app.app_context():
        admin = User(email="admin-cmp@test.com", first_name="C", last_name="M",
                     role="admin")
        admin.set_password("p")
        student = User(email="stu-cmp@test.com", first_name="C2", last_name="M2",
                       role="student")
        student.set_password("p")
        db.session.add_all([admin, student])
        db.session.commit()
        admin_id = admin.id
        student_id = student.id

        app_record = Application(
            user_id=student_id, pipeline_stage="interview_completed", is_submitted=True,
        )
        slot = InterviewSlot(
            interviewer_id=admin_id, slot_date=date.today() + timedelta(days=2),
            start_time=datetime.strptime("15:00", "%H:%M").time(),
            end_time=datetime.strptime("16:00", "%H:%M").time(),
        )
        db.session.add_all([app_record, slot])
        db.session.commit()
        slot_id = slot.id

        booking = InterviewBooking(
            user_id=student_id, slot_id=slot_id, status="completed",
        )
        db.session.add(booking)
        db.session.commit()
        booking_id = booking.id

    _login(client, admin_id)
    resp = client.post(f"/admin/interviews/booking/{booking_id}/update",
                       data={"status": "cancelled"})
    assert resp.status_code == 302

    with app.app_context():
        app_record = Application.query.filter_by(user_id=student_id).first()
        assert app_record.pipeline_stage == "test_completed"


def test_rebook_after_cancel(client, app):
    """Regression: after cancelling, the same slot must be bookable again.

    Previously the UNIQUE slot_id constraint on interview_bookings caused a
    new booking row to raise IntegrityError → HTTP 500.
    """
    with app.app_context():
        admin = User(email="admin-rebook@test.com", first_name="R", last_name="B", role="admin")
        admin.set_password("p")
        student = User(email="stu-rebook@test.com", first_name="S", last_name="R", role="student")
        student.set_password("p")
        db.session.add_all([admin, student])
        db.session.commit()
        admin_id = admin.id
        student_id = student.id

        assessment = Assessment(title="Rebook Test", pass_score=70.0)
        app_record = Application(user_id=student_id, pipeline_stage="test_completed", is_submitted=True)
        slot = InterviewSlot(
            interviewer_id=admin_id,
            slot_date=date.today() + timedelta(days=4),
            start_time=datetime.strptime("13:00", "%H:%M").time(),
            end_time=datetime.strptime("13:30", "%H:%M").time(),
        )
        db.session.add_all([assessment, app_record, slot])
        db.session.commit()
        slot_id = slot.id
        assessment_id = assessment.id

        attempt = TestAttempt(
            user_id=student_id, assessment_id=assessment_id,
            passed=True, score=80.0, completed_at=datetime.now(timezone.utc),
        )
        db.session.add(attempt)
        db.session.commit()

    _login(client, student_id)

    resp = client.post("/api/interview/book", json={"slot_id": slot_id})
    assert resp.status_code == 200
    booking_id = resp.get_json()["booking_id"]

    resp = client.post(f"/api/interview/cancel/{booking_id}")
    assert resp.status_code == 200

    # Re-booking the now-freed slot must succeed, not 500.
    resp = client.post("/api/interview/book", json={"slot_id": slot_id})
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True

    with app.app_context():
        # Exactly one booking row for the slot, now scheduled again.
        bookings = InterviewBooking.query.filter_by(slot_id=slot_id).all()
        assert len(bookings) == 1
        assert bookings[0].status == "scheduled"
