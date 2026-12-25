"""Daily clean-up of recordings: those that never received audio
(utils/recording_limits.remove_empty_recordings), what is remembered of
the ones that ended long ago (utils/recording_pieces.forget_ended), and
half-finished uploads (utils/recording_files.remove_half_finished)."""
from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app
from backend.utils import (
    recording_files, recording_limits, recording_pieces,
)

logger = get_task_logger(__name__)


@celery.task
def remove_abandoned_empty_recordings():
    """Beat (daily): recordings without audio older than
    EMPTY_SESSION_REMOVED_AFTER, at most EMPTY_SESSIONS_REMOVED_PER_RUN;
    what is remembered of recordings that ended more than MEMORY_KEPT_FOR
    ago, at most FORGOTTEN_PER_RUN; and the files of uploads that were cut
    off more than a day ago. A stored piece is touched by none of them."""
    with flask_app.app_context():
        removed = recording_limits.remove_empty_recordings()
        if removed:
            logger.info("Removed %d recordings that never received audio",
                        removed)
        forgotten = recording_pieces.forget_ended()
        if forgotten:
            logger.info("Forgot %d recordings that ended long ago", forgotten)
        uploads = recording_files.remove_half_finished()
        if uploads.files or uploads.failed:
            logger.info("Cleared up %d half-finished uploads (%d failed)",
                        uploads.files, uploads.failed)
        return {"removed": removed, "forgotten": forgotten,
                "uploads": uploads.files}
