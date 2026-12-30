"""Applicant management routes."""
from datetime import datetime, timedelta, timezone
from flask import current_app, render_template, redirect, url_for, flash, request, Response
from flask_login import login_required, current_user
from sqlalchemy.orm.exc import StaleDataError
from app import db
from app.models.user import User
from app.models.application import Application
from app.pipeline import pipeline
from app.models.assessment import TestAttempt
from app.models.interview import InterviewBooking
from app.models.notification import Notification
from app.routes.admin import admin_bp
from app.utils.decorators import admin_required
from app.utils import outbox
from app.utils.csv_export import build_export
from app.utils.sheets import queue_application_sync

UNSPECIFIED_PROGRAM = "__unspecified__"


def _applicant_query(q="", group="", stage="", program=""):
    query = Application.query.filter_by(is_submitted=True)
    if q:
        query = query.join(User).filter(
            db.or_(
                User.first_name.ilike(f"%{q}%"),
                User.last_name.ilike(f"%{q}%"),
                User.email.ilike(f"%{q}%"),
            )
        )
    if group:
        query = query.filter(
            Application.pipeline_stage.in_(pipeline.KANBAN_MAP.get(group, []))
        )
    if stage:
        query = query.filter_by(pipeline_stage=stage)
    if program == UNSPECIFIED_PROGRAM:
        query = query.filter(
            db.or_(
                Application.field_of_study.is_(None),
                Application.field_of_study == "",
            )
        )
    elif program:
        query = query.filter_by(field_of_study=program)
    return query


def _apply_stage_change(app_record, new_stage, rejection_reason=None, allow_interview_decision=False):
    """Transition an application to a new pipeline stage, applying side effects.

    Returns True only when the stage actually changed. Returns False when the
    transition is a no-op (same stage) or invalid. Does NOT commit — the caller
    decides when to persist.
    """
    if new_stage not in pipeline.STAGES:
        return False
    if new_stage == app_record.pipeline_stage:
        return False
    if new_stage not in pipeline.available_actions(app_record.pipeline_stage):
        return False
    if new_stage == "accepted":
        passed_attempt = TestAttempt.query.filter_by(
            user_id=app_record.user_id,
            passed=True,
        ).filter(TestAttempt.completed_at.isnot(None)).first()
        booking = InterviewBooking.query.filter_by(user_id=app_record.user_id).first()
        if not passed_attempt or not booking:
            return False
        if allow_interview_decision:
            if booking.status != "approved":
                return False
        elif app_record.pipeline_stage != "interview_completed" or booking.status != "completed":
            return False

    old_stage = app_record.pipeline_stage

    if new_stage == "rejected":
        reason = rejection_reason or ""
        app_record.rejection_reason = reason
        app_record.can_reapply = False

    if new_stage == "waitlisted":
        app_record.can_reapply = True
        app_record.reapply_at = datetime.now(timezone.utc) + timedelta(days=30)

    app_record.pipeline_stage = new_stage
    app_record.status = new_stage
    app_record.version += 1
    app_record.updated_at = datetime.now(timezone.utc)

    notif_title, notif_message = pipeline.notify_content(old_stage, new_stage)
    if new_stage == "rejected":
        notif_message = app_record.rejection_reason or notif_message

    outbox.notify(
        app_record.user_id,
        notif_title,
        notif_message,
        url_for("student.dashboard"),
        push=True,
        dedupe_key=f"student-stage:{app_record.id}:{new_stage}",
    )
    return True


@admin_bp.route("/applicants")
@login_required
@admin_required
def applicants():
    q = request.args.get("q", "")
    group = request.args.get("group", "")
    stage = request.args.get("stage", "")
    program = request.args.get("program", "")
    page = request.args.get("page", 1, type=int)
    per_page = 20
    program_counts = {}
    program_rows = (
        db.session.query(
            Application.field_of_study,
            db.func.count(Application.id),
        )
        .filter_by(is_submitted=True)
        .group_by(Application.field_of_study)
        .all()
    )
    for program_name, count in program_rows:
        key = program_name or UNSPECIFIED_PROGRAM
        program_counts[key] = program_counts.get(key, 0) + count

    program_tabs = [("", "All programs", sum(program_counts.values()))]
    for key, count in sorted(
        program_counts.items(),
        key=lambda item: (item[0] == UNSPECIFIED_PROGRAM, item[0].casefold()),
    ):
        label = "Unspecified" if key == UNSPECIFIED_PROGRAM else key
        program_tabs.append((key, label, count))
    program_label = next(
        (label for value, label, _count in program_tabs if value == program),
        "",
    )

    query = _applicant_query(q=q, group=group, stage=stage, program=program)
    pagination = query.order_by(
        Application.country.asc(),
        Application.city.asc(),
        Application.updated_at.desc(),
    ).paginate(page=page, per_page=per_page, error_out=False)

    return render_template(
        "admin/applicants.html",
        applications=pagination.items,
        pagination=pagination,
        program=program,
        program_label=program_label,
        program_tabs=program_tabs,
        pipeline_groups=[
            (pipeline_group, pipeline.KANBAN_LABELS[pipeline_group])
            for pipeline_group in pipeline.KANBAN_MAP
        ],
        q=q,
        group=group,
        stage=stage,
        group_label=pipeline.KANBAN_LABELS.get(group, ""),
        stage_label=pipeline.status_label(stage) if stage else "",
        google_sheets_ready=(
            current_app.config.get("GOOGLE_SHEETS_ENABLED")
            and bool(current_app.config.get("GOOGLE_SHEETS_SPREADSHEET_ID"))
            and bool(
                current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_JSON")
                or current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_FILE")
            )
        ),
    )


@admin_bp.route("/applicants/sync-google-sheet", methods=["POST"])
@login_required
@admin_required
def sync_google_sheet():
    """Queue a protected, admin-only full sync of submitted applicants."""
    if not current_app.config.get("GOOGLE_SHEETS_ENABLED"):
        flash("Google Sheets sync is turned off. Enable it in the app settings first.", "error")
        return redirect(url_for("admin.applicants"))
    if not current_app.config.get("GOOGLE_SHEETS_SPREADSHEET_ID") or not (
        current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_JSON")
        or current_app.config.get("GOOGLE_SHEETS_CREDENTIALS_FILE")
    ):
        flash("Google Sheets is missing its spreadsheet or service account settings.", "error")
        return redirect(url_for("admin.applicants"))

    try:
        from app.tasks.sheets import sync_all_applications_task

        sync_all_applications_task.delay()
    except Exception:
        current_app.logger.exception("Could not queue admin Google Sheets backfill")
        flash("Could not start the Google Sheets sync. Please try again later.", "error")
    else:
        flash("Google Sheets sync started. It will update the Applicants tab in the background.", "success")
    return redirect(url_for("admin.applicants"))


@admin_bp.route("/applicants/<int:app_id>")
@login_required
@admin_required
def applicant_detail(app_id):
    app_record = Application.query.get_or_404(app_id)

    attempts = TestAttempt.query.filter_by(user_id=app_record.user_id).all()
    booking = InterviewBooking.query.filter_by(user_id=app_record.user_id).first()
    valid_next_stages = pipeline.available_actions(app_record.pipeline_stage)
    return render_template(
        "admin/applicant_detail.html",
        application=app_record,
        attempts=attempts,
        booking=booking,
        stage_options=[app_record.pipeline_stage] + valid_next_stages,
    )


@admin_bp.route("/applicants/<int:app_id>/update-stage", methods=["POST"])
@login_required
@admin_required
def update_stage(app_id):
    app_record = Application.query.get_or_404(app_id)
    new_stage = request.form.get("pipeline_stage")
    reason = request.form.get("rejection_reason", "")

    if new_stage == app_record.pipeline_stage:
        flash("Stage unchanged.", "info")
        return redirect(url_for("admin.applicant_detail", app_id=app_id))

    if new_stage not in pipeline.STAGES:
        flash("Invalid stage.", "error")
        return redirect(url_for("admin.applicant_detail", app_id=app_id))

    if not _apply_stage_change(app_record, new_stage, rejection_reason=reason):
        flash(f"Cannot transition from {app_record.pipeline_stage} to {new_stage}.", "error")
        return redirect(url_for("admin.applicant_detail", app_id=app_id))

    outbox.log(current_user.id, "stage_update", f"App {app_id} -> {new_stage}")
    try:
        db.session.commit()
        queue_application_sync(app_record.id)
        from app.utils.webpush import enqueue_push
        push_ids = [
            row.id
            for row in Notification.query.filter(
                Notification.user_id == app_record.user_id,
                Notification.push_status == "pending",
            ).all()
        ]
        if push_ids:
            enqueue_push(push_ids)
        flash(f"Stage updated to {app_record.status_label}.", "success")
    except StaleDataError:
        db.session.rollback()
        flash("Conflict: another admin modified this application. Please reload and try again.", "error")
    return redirect(url_for("admin.applicant_detail", app_id=app_id))


@admin_bp.route("/applicants/bulk-action", methods=["POST"])
@login_required
@admin_required
def bulk_action():
    app_ids = request.form.getlist("app_ids")
    action = request.form.get("action", "")
    redirect_args = {"q": request.form.get("q", ""), "stage": request.form.get("stage", "")}
    if not app_ids:
        flash("No applicants selected.", "warning")
        return redirect(url_for("admin.applicants", **redirect_args))

    if action.startswith("move_to_"):
        new_stage = action.replace("move_to_", "", 1)
        if new_stage not in pipeline.STAGES:
            flash("Invalid move target.", "error")
            return redirect(url_for("admin.applicants", **redirect_args))
        changed = 0
        changed_user_ids = []
        for app_id in app_ids:
            try:
                app_record = Application.query.get(int(app_id))
            except (TypeError, ValueError):
                continue
            if app_record and _apply_stage_change(app_record, new_stage):
                changed += 1
                changed_user_ids.append(app_record.user_id)
        db.session.commit()
        if changed_user_ids:
            from app.utils.webpush import enqueue_push
            push_ids = [
                row.id
                for row in Notification.query.filter(
                    Notification.user_id.in_(changed_user_ids),
                    Notification.push_status == "pending",
                ).all()
            ]
            if push_ids:
                enqueue_push(push_ids)
        flash(f"Moved {changed} of {len(app_ids)} applicant(s) to {pipeline.status_label(new_stage)}.", "success")
        return redirect(url_for("admin.applicants", **redirect_args))

    if action == "reject":
        reason = request.form.get("reason", "").strip()
        changed = 0
        changed_user_ids = []
        for app_id in app_ids:
            try:
                app_record = Application.query.get(int(app_id))
            except (TypeError, ValueError):
                continue
            if app_record and _apply_stage_change(app_record, "rejected", rejection_reason=reason):
                changed += 1
                changed_user_ids.append(app_record.user_id)
        db.session.commit()
        if changed_user_ids:
            from app.utils.webpush import enqueue_push
            push_ids = [
                row.id
                for row in Notification.query.filter(
                    Notification.user_id.in_(changed_user_ids),
                    Notification.push_status == "pending",
                ).all()
            ]
            if push_ids:
                enqueue_push(push_ids)
        flash(f"Rejected {changed} of {len(app_ids)} applicant(s).", "success")
        return redirect(url_for("admin.applicants", **redirect_args))

    flash("Unknown action.", "error")
    return redirect(url_for("admin.applicants", **redirect_args))


@admin_bp.route("/applicants/export.xlsx")
@login_required
@admin_required
def export_applicants():
    q = request.args.get("q", "")
    group = request.args.get("group", "")
    stage = request.args.get("stage", "")
    program = request.args.get("program", "")
    query = _applicant_query(q=q, group=group, stage=stage, program=program)
    apps = query.order_by(Application.updated_at.desc()).all()

    data, ext, mimetype = build_export(apps)
    return Response(
        data,
        mimetype=mimetype,
        headers={
            "Content-Disposition": f"attachment; filename=applicants.{ext}",
        },
    )
