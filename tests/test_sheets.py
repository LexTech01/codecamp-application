"""Tests for the one-row-per-applicant Google Sheets mirror."""
from datetime import date, datetime, time, timezone

from app import db
from app.models.application import Application
from app.models.assessment import Assessment, TestAttempt as Attempt
from app.models.interview import InterviewBooking, InterviewSlot
from app.models.user import User
from app.utils.sheets import (
    SHEET_HEADERS,
    _write_row,
    application_sheet_row,
    queue_application_sync,
)


def _applicant_with_activity(app):
    with app.app_context():
        user = User(
            email="sheet.student@example.com",
            first_name="Sheet",
            last_name="Student",
            phone="+233200000001",
        )
        user.set_password("password")
        db.session.add(user)
        db.session.flush()

        applicant = Application(
            user_id=user.id,
            is_submitted=True,
            date_of_birth="2000-01-02",
            age=26,
            gender="Female",
            city="Accra",
            country="Ghana",
            referral_source="Friend",
            campus_location="CodeCamp Accra",
            field_of_study="Software Engineering",
            previous_student="No, I'm new to Cellusys CodeCamp",
            current_status="Student",
            profession="Developer",
            institution="Example University",
            why_cellusys="Learn to build software",
            career_goals="Become a developer",
            can_commit=True,
            pipeline_stage="interview_scheduled",
            submitted_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            test_attempts=2,
        )
        db.session.add(applicant)
        db.session.flush()

        assessment = Assessment(title="Aptitude Assessment", pass_score=70)
        db.session.add(assessment)
        db.session.flush()
        attempt = Attempt(
            user_id=user.id,
            assessment_id=assessment.id,
            score=85,
            passed=True,
            completed_at=datetime(2026, 1, 2, 12, tzinfo=timezone.utc),
        )
        slot = InterviewSlot(
            interviewer_id=user.id,
            slot_date=date(2026, 1, 10),
            start_time=time(9, 30),
            end_time=time(10, 0),
            is_available=False,
        )
        db.session.add_all([attempt, slot])
        db.session.flush()
        booking = InterviewBooking(
            user_id=user.id,
            slot_id=slot.id,
            status="approved",
            updated_at=datetime(2026, 1, 3, tzinfo=timezone.utc),
        )
        db.session.add(booking)
        db.session.commit()
        return applicant.id, user.id


def test_sheet_schema_and_row_include_application_exam_and_interview(app):
    application_id, _user_id = _applicant_with_activity(app)
    with app.app_context():
        applicant = db.session.get(Application, application_id)
        row = application_sheet_row(applicant)
        mapped = dict(zip(SHEET_HEADERS, row))

        assert len(SHEET_HEADERS) == len(row) == 38
        assert SHEET_HEADERS[0] == "Application ID"
        assert "Pass Mark (%)" not in SHEET_HEADERS
        assert "Time Zone" not in SHEET_HEADERS
        assert "Interviewer" not in SHEET_HEADERS
        assert "Meeting Link" not in SHEET_HEADERS
        assert mapped["Application ID"] == application_id
        assert mapped["Assessment Name"] == "Aptitude Assessment"
        assert mapped["Exam Score (%)"] == 85
        assert mapped["Exam Result"] == "Passed"
        assert mapped["Exam Attempt Count"] == 2
        assert mapped["Interview Status"] == "Approved"
        assert mapped["Interview Date"] == "2026-01-10"
        assert mapped["Start Time"] == "09:30 AM"
        assert mapped["End Time"] == "10:00 AM"


class _MemoryWorksheet:
    def __init__(self, values):
        self.values = values
        self.updates = []
        self.appends = []
        self.clears = []

    def get_all_values(self):
        return self.values

    def update(self, values, range_name, value_input_option):
        self.updates.append((values, range_name, value_input_option))
        if range_name == "A1":
            self.values = values
        elif range_name.startswith("A"):
            row_index = int(range_name.split(":")[0][1:])
            while len(self.values) < row_index:
                self.values.append([])
            self.values[row_index - 1] = values[0]

    def append_row(self, values, value_input_option):
        self.appends.append((values, value_input_option))
        self.values.append(values)

    def batch_clear(self, ranges):
        self.clears.extend(ranges)


def test_sheet_upsert_updates_existing_application_row_without_duplicate():
    existing = [SHEET_HEADERS, ["42"] + [""] * (len(SHEET_HEADERS) - 1)]
    tab = _MemoryWorksheet(existing)
    row = [42, "A"] + [""] * (len(SHEET_HEADERS) - 2)

    _write_row(tab, row, application_id=42, user_id=7)

    assert not tab.appends
    assert tab.updates[-1][1] == f"A2:{'AL'}2"


def test_sheet_upsert_appends_new_application_once():
    tab = _MemoryWorksheet([SHEET_HEADERS])
    row = [42, "A"] + [""] * (len(SHEET_HEADERS) - 2)

    _write_row(tab, row, application_id=42, user_id=7)
    _write_row(tab, row, application_id=42, user_id=7)

    assert len(tab.appends) == 1


def test_legacy_passed_applicant_sheet_is_rebuilt_from_current_applications(app):
    application_id, user_id = _applicant_with_activity(app)
    legacy_header = ["User ID", "Email", "First name"]
    tab = _MemoryWorksheet([legacy_header, [str(user_id), "old@example.com", "Old"]])

    with app.app_context():
        applicant = db.session.get(Application, application_id)
        _write_row(tab, application_sheet_row(applicant), application_id, user_id)

    assert tab.values[0] == SHEET_HEADERS
    assert len(tab.values) == 2
    assert tab.values[1][SHEET_HEADERS.index("Application ID")] == application_id
    assert tab.values[1][SHEET_HEADERS.index("Email")] == "sheet.student@example.com"


def test_queue_application_sync_uses_retryable_task(app, monkeypatch):
    queued = []
    monkeypatch.setattr(
        "app.tasks.sheets.sync_application_task.delay",
        lambda application_id: queued.append(application_id),
    )
    app.config.update(
        GOOGLE_SHEETS_ENABLED=True,
        GOOGLE_SHEETS_SPREADSHEET_ID="sheet-id",
        GOOGLE_SHEETS_CREDENTIALS_JSON='{"type":"service_account"}',
    )

    with app.app_context():
        assert queue_application_sync(123) is True

    assert queued == [123]


def test_admin_can_queue_full_sheet_sync(app, client, monkeypatch):
    admin = User(email="sheets.admin@example.com", first_name="Sheet", last_name="Admin", role="admin")
    admin.set_password("password")
    with app.app_context():
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id
    with client.session_transaction() as session:
        session["_user_id"] = str(admin_id)
        session["_fresh"] = True
        session["_sess_v"] = 1

    app.config.update(
        GOOGLE_SHEETS_ENABLED=True,
        GOOGLE_SHEETS_SPREADSHEET_ID="sheet-id",
        GOOGLE_SHEETS_CREDENTIALS_JSON='{"type":"service_account"}',
    )
    queued = []
    monkeypatch.setattr(
        "app.tasks.sheets.sync_all_applications_task.delay",
        lambda: queued.append(True),
    )

    response = client.post("/admin/applicants/sync-google-sheet")

    assert response.status_code == 302
    assert queued == [True]
    with client.session_transaction() as session:
        assert any("sync started" in message.lower() for _category, message in session.get("_flashes", []))


def test_admin_sheet_sync_rejects_missing_configuration(app, client):
    admin = User(email="sheets.unconfigured@example.com", first_name="Sheet", last_name="Admin", role="admin")
    admin.set_password("password")
    with app.app_context():
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id
    with client.session_transaction() as session:
        session["_user_id"] = str(admin_id)
        session["_fresh"] = True
        session["_sess_v"] = 1

    response = client.post("/admin/applicants/sync-google-sheet")

    assert response.status_code == 302
    assert "sync-google-sheet" not in response.location

