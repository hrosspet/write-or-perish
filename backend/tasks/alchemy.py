"""Alchemical Mode (A.230): preparing a person's own material, a few
passages a job (utils/alchemy_own, whose docstring says how the jobs
follow one another)."""
import logging

from backend.celery_app import celery, flask_app
from backend.utils import alchemy_own

logger = logging.getLogger(__name__)


def send_job(source_id, mark, attempt=0, missed=(), seconds=0):
    prepare_own_material.apply_async(
        args=[source_id, mark, attempt, list(missed)], countdown=seconds)


@celery.task(name="backend.tasks.alchemy.prepare_own_material")
def prepare_own_material(source_id, mark, attempt=0, missed=()):
    with flask_app.app_context():
        outcome = alchemy_own.run(
            source_id, mark, attempt, list(missed),
            lambda *next_job: send_job(source_id, *next_job))
        logger.info("Own material %s: %s", source_id, outcome)
        return outcome


@celery.task(name="backend.tasks.alchemy.resume_own_material")
def resume_own_material():
    """Beat: preparations whose job was lost (a killed worker) go on."""
    with flask_app.app_context():
        chains = alchemy_own.silent_chains()
        for source_id, mark in chains:
            logger.warning("Own material %s gave no sign; sent again",
                           source_id)
            send_job(source_id, mark)
        return {"resumed": len(chains)}
