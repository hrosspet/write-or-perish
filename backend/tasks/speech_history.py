"""ElevenLabs' history of what Loore had read aloud (A.237): deleted when
the job is done, and what could not be deleted then, later.

A speech job deletes its own items (utils/elevenlabs_speech.delete_history,
called by tasks/tts.ElevenLabsSpeechEngine.close). When ElevenLabs is slow,
busy or broken at that moment, the ids that are left go to
delete_speech_history, which tries for a day. The task also gets each id as
soon as ElevenLabs names it (note_item), for the job that is stopped in the
middle and deletes nothing itself. Only ids travel: the messages, the logs
and Sentry never hold a text or a person.
"""
from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app

logger = get_task_logger(__name__)

# INTRODUCED HEURISTIC: seconds until each further try, the last one
# repeated; together about a day. Each stays under half an hour, far below
# the broker's visibility timeout (celery_app.BROKER_VISIBILITY_TIMEOUT).
RETRY_AFTER = (60, 300, 900, 1800)
MAX_RETRIES = 50
# INTRODUCED HEURISTIC: seconds until the task looks after an item its job
# should have deleted: longer than any request runs (tasks/tts.TTS_CUTOFF_SECS),
# so that the item is complete by then.
NOTED_AFTER = 900

_told = False


def _say_it_may_not(error):
    """The key lacks the permission: once per process as an error, which
    reaches Sentry; after that one line per job. The ids are named, so
    that what stays there can be found and deleted by hand."""
    global _told
    log = logger.warning if _told else logger.error
    _told = True
    log("ElevenLabs: the key may not delete from the history (HTTP %s). It "
        "needs the permission speech_history_write. Text and sound stay "
        "in the account's history, items: %s",
        error.status, ", ".join(error.left))


def note_item(item):
    """ElevenLabs keeps *item*: have it deleted in NOTED_AFTER seconds,
    whatever becomes of the job that made it. Usually the job has done it
    by then, and the item is not found, which is as good. Never raises."""
    try:
        delete_speech_history.apply_async(args=[[item]],
                                          countdown=NOTED_AFTER)
    except Exception as e:  # noqa: BLE001 - the job deletes it at its end
        logger.warning("ElevenLabs: an item could not be noted for deletion "
                       "(%s): %s", type(e).__name__, item)


def forget_now_or_later(forget):
    """A speech job's end: *forget*() deletes its items and returns the
    ids that are left; those are handed to the task. Never raises: the
    speech is made, and its job must not fail over this."""
    from backend.utils.elevenlabs_speech import MayNotDelete
    left = []
    try:
        left = forget()
        if left:
            delete_speech_history.apply_async(
                args=[left], countdown=RETRY_AFTER[0])
            logger.warning("ElevenLabs: %s item(s) could not be deleted from "
                           "the history now; trying again later", len(left))
    except MayNotDelete as e:
        _say_it_may_not(e)
    except Exception as e:  # noqa: BLE001 - see above
        logger.error("ElevenLabs: deleting from the history failed (%s); "
                     "items that may still be there: %s",
                     type(e).__name__, ", ".join(left) or "unknown")


@celery.task(name="backend.tasks.speech_history.delete_speech_history",
             bind=True, max_retries=MAX_RETRIES)
def delete_speech_history(self, items):
    """Delete *items* (ids) from ElevenLabs' history, again later while
    some are left."""
    from backend.utils.elevenlabs_speech import (
        MayNotDelete, delete_history, history_client)
    with flask_app.app_context():
        key = flask_app.config.get("ELEVENLABS_API_KEY")
        if not key:
            logger.error("ElevenLabs: no key any more; still in the "
                         "history, items: %s", ", ".join(items))
            return {"left": len(items)}
        http = history_client(key)
        try:
            left = delete_history(http, items, within=120.0)
        except MayNotDelete as e:
            _say_it_may_not(e)
            return {"left": len(e.left)}
        finally:
            http.close()
        if not left:
            return {"left": 0}
        if self.request.retries >= MAX_RETRIES:
            logger.error("ElevenLabs: given up deleting from the history "
                         "after %s tries; still there, items: %s",
                         self.request.retries + 1, ", ".join(left))
            return {"left": len(left)}
        raise self.retry(args=[left], countdown=RETRY_AFTER[
            min(self.request.retries + 1, len(RETRY_AFTER) - 1)])
