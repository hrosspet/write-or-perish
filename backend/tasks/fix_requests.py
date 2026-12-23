"""The fixed sentence on GitHub after a person tried a version
(utils/fix_requests.PUBLIC_SENTENCES), written in the background so that
their answer never waits for GitHub. Carries the answer's id only and
never reads its text."""
from backend.celery_app import celery, flask_app


@celery.task
def post_public_sentence(answer_id):
    """A failure is kept on the answer; ``flask fix-requests answers``
    shows it and ``--retry`` tries again."""
    with flask_app.app_context():
        from backend.utils.fix_requests import post_sentence
        post_sentence(answer_id)
