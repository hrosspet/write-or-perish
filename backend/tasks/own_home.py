"""Celery task that writes a person's own Home page (OWN_HOME_V1,
utils/own_home.py): one request to the person's own model, one more when
the answer's form can't be used. It never touches the page they have: the
result is a proposal they look at and keep or not."""
from datetime import datetime

from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.llm_providers import LLMProvider, is_refused
from backend.models import APICostLog, OwnHomeProposal, User
from backend.utils import own_home
from backend.utils.api_keys import get_api_keys_for_usage
from backend.utils.cost import llm_cost_log_fields
from backend.utils.error_privacy import describe_exception
from backend.utils.privacy import account_allows_ai

logger = get_task_logger(__name__)

# The answer's upper bound: the largest page tried took 6,000 tokens; a
# model that thinks first counts its thinking here too.
MAX_ANSWER_TOKENS = 24_000


def _finish(proposal_id, **values):
    """Write the result, unless the person dropped the proposal (or asked
    for another page) while it was written."""
    row = db.session.get(OwnHomeProposal, proposal_id, populate_existing=True)
    if row is None or row.status != "writing":
        db.session.commit()
        return
    texts = {k: values.pop(k) for k in list(values)
             if k in OwnHomeProposal.TEXTS}
    # A repair of a page they have not seen keeps what Loore said of it.
    if row.says is not None:
        texts.pop("says", None)
    row.put(**texts)
    for name, value in values.items():
        setattr(row, name, value)
    row.finished_at = datetime.utcnow()
    db.session.commit()


def _ask(user_id, model_id, request):
    """One request. Its cost is logged whatever comes of the answer."""
    response = LLMProvider.get_completion(
        model_id, request, get_api_keys_for_usage(flask_app.config, "chat"),
        max_tokens=MAX_ANSWER_TOKENS, user_id=user_id, one_shot=True)
    db.session.add(APICostLog(
        user_id=user_id, model_id=model_id, request_type="own_home",
        **llm_cost_log_fields(model_id, response)))
    db.session.commit()
    if is_refused(response):
        return ""
    return response.get("content") or ""


def _write(user_id, model_id, wish, base, repair_of):
    """(says, code) of a page that can be offered, or PageRefused."""
    request = own_home.messages(wish, base, repair_of)
    answer = _ask(user_id, model_id, request)
    try:
        says, code = own_home.read_answer(answer, base)
    except own_home.PageRefused as refused:
        logger.info("Own home: first answer not usable (user %s, %s)",
                    user_id, refused.code)
        answer = _ask(user_id, model_id,
                      own_home.second_try(request, answer, refused))
        says, code = own_home.read_answer(answer, base)
    if code is not None:
        found = own_home.own_words_in(user_id, code, base)
        if found is not None:
            where, date = found
            # Told to the person only. The model is not asked again: that
            # a sentence stands in an entry would itself say something
            # about the entry, also one marked None.
            raise own_home.PageRefused(
                "own_words",
                detail=date.date().isoformat() if date else where)
    return says, code


@celery.task(bind=True)
def write_own_home(self, proposal_id):
    with flask_app.app_context():
        row = db.session.get(OwnHomeProposal, proposal_id)
        if row is None or row.status != "writing":
            return
        user = db.session.get(User, row.user_id)
        # Asked again here: a setting can change between the press and now.
        from backend.utils.spend import user_is_capped
        if (not own_home.on(flask_app.config) or not account_allows_ai(user)
                or user_is_capped(user)):
            _finish(proposal_id, status="failed", failure="usage")
            return
        user_id, model_id = user.id, row.model_id
        wish, base = row.text("wish"), row.text("base_code")
        repair_of = row.repair_of
        db.session.commit()  # no transaction stays open during the call
        try:
            says, code = _write(user_id, model_id, wish, base, repair_of)
        except own_home.PageRefused as refused:
            _finish(proposal_id, status="failed", failure=refused.code,
                    failure_detail=refused.detail)
            logger.info("Own home: no page (user %s, %s)", user_id,
                        refused.code)
            return
        except Exception as e:  # noqa: BLE001
            db.session.rollback()
            logger.error("Own home: the request failed (user %s): %s",
                         user_id, describe_exception(e))
            _finish(proposal_id, status="failed", failure="provider")
            return
        _finish(proposal_id, status="ready", says=says, code=code)
