"""Retryable background delivery of applicant rows to Google Sheets."""
import logging

from app import db
from app.celery_app import celery
from app.models.application import Application
from app.utils.sheets import sync_application_to_sheet

log = logging.getLogger("cellusys.sheets")


@celery.task(
    bind=True,
    name="app.tasks.sheets.sync_application",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    retry_kwargs={"max_retries": 5},
)
def sync_application_task(self, application_id):
    """Sync the latest committed state; repeated deliveries are idempotent."""
    application = db.session.get(Application, int(application_id))
    if application is None or not application.is_submitted:
        return False
    return sync_application_to_sheet(application)

