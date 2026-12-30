"""Google Sheets mirror for submitted applicants and recruitment progress."""
import json
import logging
import os
from datetime import datetime, time, timezone

from flask import current_app

log = logging.getLogger("cellusys.sheets")

SHEET_HEADERS = [
    "Application ID", "First Name", "Last Name", "Email", "WhatsApp Number",
    "Date of Birth", "Age", "Gender", "City", "Country", "Referral Source",
    "Campus", "Course", "Referral Code", "Previous Student", "Previous Course",
    "Previous Cohort", "Current Status", "Profession", "Institution",
    "Why Cellusys", "Career Goals", "Can Commit", "Application Stage",
    "Application Submitted At", "Application Updated At", "Assessment Name",
    "Exam Score (%)", "Exam Result", "Exam Completed At", "Exam Attempt Count",
    "Booking ID", "Interview Status", "Interview Date", "Start Time", "End Time",
    "Interview Decision", "Interview Updated At",
]
_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
_client = None


def _format_datetime(value):
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _format_time(value):
    return value.strftime("%I:%M %p") if isinstance(value, time) else ""


def application_sheet_row(app_record):
    """Return one complete, stable-width sheet row for a submitted application."""
    from app.models.assessment import TestAttempt
    from app.models.interview import InterviewBooking

    user = app_record.user
    attempt = (
        TestAttempt.query.filter_by(user_id=app_record.user_id)
        .filter(TestAttempt.completed_at.isnot(None))
        .order_by(TestAttempt.completed_at.desc(), TestAttempt.id.desc())
        .first()
    )
    booking = (
        InterviewBooking.query.filter_by(user_id=app_record.user_id)
        .order_by(InterviewBooking.updated_at.desc(), InterviewBooking.id.desc())
        .first()
    )
    assessment_name = attempt.assessment.title if attempt and attempt.assessment else ""
    exam_result = "Not taken" if attempt is None else ("Passed" if attempt.passed else "Failed")
    interview_status = booking.status.title() if booking else "Not scheduled"
    interview_decision = ""
    if booking and booking.status == "completed":
        if app_record.pipeline_stage == "accepted":
            interview_decision = "Passed"
        elif app_record.pipeline_stage == "rejected":
            interview_decision = "Failed"
    slot = booking.slot if booking else None

    return [
        app_record.id,
        user.first_name or "", user.last_name or "", user.email or "", user.phone or "",
        app_record.date_of_birth or "", app_record.age if app_record.age is not None else "",
        app_record.gender or "", app_record.city or "", app_record.country or "",
        app_record.referral_source or "", app_record.campus_location or "",
        app_record.field_of_study or "", app_record.referral_code or "",
        app_record.previous_student or "", app_record.previous_course or "",
        app_record.previous_cohort or "", app_record.current_status or "",
        app_record.profession or "", app_record.institution or "", app_record.why_cellusys or "",
        app_record.career_goals or "",
        ("Yes" if app_record.can_commit else "No") if app_record.can_commit is not None else "",
        app_record.pipeline_stage or "", _format_datetime(app_record.submitted_at),
        _format_datetime(app_record.updated_at), assessment_name,
        attempt.score if attempt and attempt.score is not None else "", exam_result,
        _format_datetime(attempt.completed_at) if attempt else "",
        app_record.test_attempts or 0, booking.id if booking else "", interview_status,
        slot.slot_date.isoformat() if slot and slot.slot_date else "",
        _format_time(slot.start_time) if slot else "", _format_time(slot.end_time) if slot else "",
        interview_decision, _format_datetime(booking.updated_at) if booking else "",
    ]


def _load_credentials_info():
    raw = current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_JSON", "")
    if raw:
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as exc:
            log.error("Google Sheets credentials are invalid JSON: %s", exc)
            return None
    path = current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_FILE", "")
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError) as exc:
            log.error("Could not read Google Sheets credentials file: %s", exc)
    log.error("Google Sheets credentials are not configured.")
    return None


def _get_worksheet():
    global _client
    if _client is None:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2.service_account import Credentials
        import gspread
        import requests

        info = _load_credentials_info()
        if not info:
            raise RuntimeError("Google Sheets credentials are not configured.")
        credentials = Credentials.from_service_account_info(info, scopes=_SCOPES)
        session = AuthorizedSession(credentials)
        retry = requests.adapters.Retry(
            total=4, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "POST", "PUT", "PATCH"],
        )
        session.mount("https://", requests.adapters.HTTPAdapter(max_retries=retry))
        _client = gspread.Client(auth=credentials, session=session)
        _client.set_timeout((3.05, 30))

    spreadsheet_id = current_app.config.get("GOOGLE_SHEETS_SPREADSHEET_ID", "")
    if not spreadsheet_id:
        raise RuntimeError("GOOGLE_SHEETS_SPREADSHEET_ID is not configured.")
    spreadsheet = _client.open_by_key(spreadsheet_id)
    tab_name = current_app.config.get("GOOGLE_SHEETS_TAB", "")
    if not tab_name:
        worksheet = spreadsheet.sheet1
    else:
        try:
            worksheet = spreadsheet.worksheet(tab_name)
        except Exception as exc:
            from gspread.exceptions import WorksheetNotFound
            if not isinstance(exc, WorksheetNotFound):
                raise
            worksheet = spreadsheet.add_worksheet(
                title=tab_name, rows="1000", cols=str(len(SHEET_HEADERS))
            )
    if worksheet.col_count < len(SHEET_HEADERS):
        worksheet.resize(cols=len(SHEET_HEADERS))
    return worksheet


def _column_letter(index):
    letter = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        letter = chr(65 + remainder) + letter
    return letter


def _write_row(tab, row, application_id, user_id=None):
    """Idempotently write one row, migrating the previous User ID schema in place."""
    values = tab.get_all_values()
    if not values:
        tab.update(values=[SHEET_HEADERS], range_name="A1", value_input_option="RAW")
        values = [SHEET_HEADERS]
    header = [str(value).strip() for value in values[0]]

    if header != SHEET_HEADERS:
        # Older releases used User ID and only included passed applicants.
        # Rebuild the mirror from the database once so those rows are upgraded
        # consistently and all existing submitted applications are included.
        if "User ID" in header:
            from app.models.application import Application

            applications = Application.query.filter_by(is_submitted=True).order_by(Application.id).all()
            matrix = [SHEET_HEADERS] + [application_sheet_row(app) for app in applications]
            tab.update(values=matrix, range_name="A1", value_input_option="RAW")
            if len(values) > len(matrix):
                end_col = _column_letter(len(SHEET_HEADERS))
                tab.batch_clear([f"A{len(matrix) + 1}:{end_col}{len(values)}"])
            log.info("Migrated legacy Google Sheet with %s submitted applications", len(applications))
            return
        elif header and "Application ID" in header:
            # Preserve a reordered header only when it contains all expected fields.
            if set(SHEET_HEADERS).issubset(set(header)):
                application_index = header.index("Application ID")
                found = next(
                    (idx for idx, old_row in enumerate(values[1:], start=2)
                     if len(old_row) > application_index
                     and str(old_row[application_index]).strip() == str(application_id)),
                    None,
                )
                if found is not None:
                    ordered_row = [row[SHEET_HEADERS.index(name)] for name in header]
                    tab.update(values=[ordered_row], range_name=f"A{found}", value_input_option="RAW")
                    return
                # New records are written in the already-existing column order.
                row = [row[SHEET_HEADERS.index(name)] for name in header]
            else:
                raise RuntimeError("Google Sheet has an unrecognized header layout; refusing to overwrite it.")
        elif any(any(cell for cell in old_row) for old_row in values[1:]):
            raise RuntimeError("Google Sheet has an unrecognized header layout; refusing to overwrite existing rows.")
        else:
            tab.update(values=[SHEET_HEADERS], range_name="A1", value_input_option="RAW")

    app_id_index = SHEET_HEADERS.index("Application ID")
    target_row = next(
        (idx for idx, old_row in enumerate(values[1:], start=2)
         if len(old_row) > app_id_index
         and str(old_row[app_id_index]).strip() == str(application_id)),
        None,
    )
    end_col = _column_letter(len(row))
    if target_row is not None:
        tab.update(values=[row], range_name=f"A{target_row}:{end_col}{target_row}", value_input_option="RAW")
    else:
        tab.append_row(values=row, value_input_option="RAW")


def sync_application_to_sheet(app_record):
    """Synchronously write one submitted application to the configured sheet."""
    if not app_record or not app_record.is_submitted:
        return False
    row = application_sheet_row(app_record)
    _write_row(_get_worksheet(), row, app_record.id, app_record.user_id)
    log.info("Synced application %s to Google Sheets", app_record.id)
    return True


def sync_all_submitted_applications():
    """Backfill the sheet once and reconcile all currently submitted applicants."""
    from app.models.application import Application

    tab = _get_worksheet()
    applications = Application.query.filter_by(is_submitted=True).order_by(Application.id).all()
    matrix = [SHEET_HEADERS] + [application_sheet_row(app) for app in applications]
    old_rows = tab.get_all_values()
    tab.update(values=matrix, range_name="A1", value_input_option="RAW")
    if len(old_rows) > len(matrix):
        end_col = _column_letter(len(SHEET_HEADERS))
        tab.batch_clear([f"A{len(matrix) + 1}:{end_col}{len(old_rows)}"])
    log.info("Reconciled %s submitted applications to Google Sheets", len(applications))
    return len(applications)


def queue_application_sync(application_id):
    """Queue an idempotent background sync after the app transaction commits."""
    if not current_app.config.get("GOOGLE_SHEETS_ENABLED"):
        return False
    if not current_app.config.get("GOOGLE_SHEETS_SPREADSHEET_ID"):
        log.warning("Google Sheets is enabled but the spreadsheet ID is missing.")
        return False
    if not (
        current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_JSON")
        or current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_FILE")
    ):
        log.warning("Google Sheets is enabled but service-account credentials are missing.")
        return False
    from app.tasks.sheets import sync_application_task

    try:
        sync_application_task.delay(int(application_id))
        return True
    except Exception:
        log.exception("Could not queue Google Sheets sync for application %s", application_id)
        return False
