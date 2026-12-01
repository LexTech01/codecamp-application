"""Temporary, browser-based maintenance actions for administrators."""
import os

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.routes.admin import admin_bp
from app.utils.decorators import admin_required


def _reset_enabled():
    return os.environ.get("ENABLE_TEST_DATA_RESET", "").lower() in (
        "1", "true", "yes",
    )


@admin_bp.route("/maintenance/test-data-reset", methods=["GET", "POST"])
@login_required
@admin_required
def reset_test_data():
    if not _reset_enabled():
        abort(404)

    from scripts.reset_testing_data import (
        CONFIRMATION,
        apply_reset,
        reset_already_completed,
        reset_preview,
    )
    from app import db

    if db.engine.dialect.name != "postgresql":
        abort(404)

    completed = reset_already_completed()
    if request.method == "POST":
        if completed:
            flash("The one-time data reset has already been completed.", "info")
            return redirect(url_for("admin.reset_test_data"))
        if request.form.get("confirmation", "").strip() != CONFIRMATION:
            flash("Confirmation did not match. Nothing was changed.", "error")
        else:
            try:
                apply_reset(actor_user_id=current_user.id)
            except Exception:
                db.session.rollback()
                raise
            flash(
                "Test applicant data was cleared and the local assessment was installed.",
                "success",
            )
            return redirect(url_for("admin.reset_test_data"))

    return render_template(
        "admin/test_data_reset.html",
        completed=completed,
        counts={} if completed else reset_preview(),
        confirmation=CONFIRMATION,
    )
