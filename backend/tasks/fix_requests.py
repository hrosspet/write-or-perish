"""After a person tried a version (docs/FIX-COPIES.md), in the background:
the fixed sentence on GitHub (utils/fix_requests.PUBLIC_SENTENCES), so that
their answer never waits for GitHub, and a copy that has to go, until the
service says that nothing of it is left. Both carry an id only and read
nothing a person wrote."""
from backend.celery_app import celery, flask_app


@celery.task
def post_public_sentence(answer_id):
    """A failure is kept on the answer; ``flask fix-requests answers``
    shows it and ``--retry`` tries again."""
    with flask_app.app_context():
        from backend.utils.fix_requests import post_sentence
        post_sentence(answer_id)


ERASE_AGAIN_SECONDS = 20


@celery.task(bind=True, max_retries=None)
def erase_copy(self, copy_id):
    """Erase the copy, and look again until it is gone."""
    with flask_app.app_context():
        from backend.utils.fix_requests import erased_by_now
        done = erased_by_now(copy_id)
    if not done:
        raise self.retry(countdown=ERASE_AGAIN_SECONDS)
