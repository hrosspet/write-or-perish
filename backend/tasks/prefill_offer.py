"""Background work of filling a new account from the person's public
tweets (A.202, backend/utils/prefill_offer.py).

``check_prefill_material`` finds out, before the question is asked,
whether a bundle exists for the person's X id or the Community Archive
holds their tweets: a manifest read, an exclusion read, one row of the
cached export, or one API request for one tweet. No model call, no text
kept.

``fill_from_archive`` fetches the person's tweets after their Yes when
there is no bundle, through the existing Community Archive pre-fill
(tasks/imports._prefill_export_then_newer), which queues the Batch
profile seed. A read through API v1 that used its run's time continues in
a follow-up run, as the admin's pre-fill does.
"""
from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app
from backend.utils.heavy_slot import HeavyTask
from backend.utils.prefill_runs import (
    PREFILL_V1_CONTINUE_COUNTDOWN, PREFILL_V1_MAX_CONTINUATIONS,
    PrefillContinues)

logger = get_task_logger(__name__)


@celery.task(name="backend.tasks.prefill_offer.check_prefill_material")
def check_prefill_material(offer_id):
    with flask_app.app_context():
        from backend.utils.prefill_offer import run_check
        return run_check(offer_id)


@celery.task(bind=True, base=HeavyTask,
             name="backend.tasks.prefill_offer.fill_from_archive",
             max_retries=PREFILL_V1_MAX_CONTINUATIONS)
def fill_from_archive(self, offer_id):
    with flask_app.app_context():
        from backend.utils.prefill_offer import _end_fill, run_fill
        try:
            return run_fill(offer_id, update_state=self.update_state)
        except PrefillContinues as e:
            if self.request.retries >= PREFILL_V1_MAX_CONTINUATIONS:
                _end_fill(offer_id, "failed", "too_long")
                logger.error("Pre-fill from the Community Archive (offer %s) "
                             "did not finish in %d runs", offer_id,
                             PREFILL_V1_MAX_CONTINUATIONS + 1)
                return "failed"
            logger.info("Pre-fill from the Community Archive (offer %s): %d "
                        "tweets read; continuing in a new run", offer_id,
                        e.fetched)
            raise self.retry(countdown=PREFILL_V1_CONTINUE_COUNTDOWN)
