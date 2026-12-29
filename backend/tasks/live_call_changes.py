"""What an answer of a live conversation changes, carried out beside the
conversation (docs/LIVE-CALL.md, "Changes during the conversation";
utils/live_call_changes has the rules).

First what needs no model (``settle``): the proposal on the person's screen,
a yes to one. Then the texts Loore changes without asking: a second request
of the person's own model writes them, from the same prompt, so that it is
read from the provider's cache. A write that is refused (the text changed
meanwhile, an edit that doesn't fit) goes back to the model with the current
text, twice; after that it has failed, and the next answer says so.
"""
import time

from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.llm_providers import LLMProvider
from backend.models import APICostLog, Node
from backend.utils import live_call_changes as changes
from backend.utils.api_keys import PayloadLicence, get_api_keys_for_usage
from backend.utils.artifact_copies import ArtifactCopies
from backend.utils.cost import llm_cost_log_fields
from backend.utils.live_call_reply import between_requests
from backend.utils.tool_approvals import ApprovalHold

logger = get_task_logger(__name__)

# A text is written once and, when that is refused, twice again (Peter,
# 2026-12-29: "a couple times").
TRIES = 3
# The rounds in which the model only reads, before it writes.
MAX_READS = 2
# Before a request that failed at the provider is made again.
PAUSES = (2, 6)

WRITE_LINE = (
    "[They hear your answer now. This request is not part of the "
    "conversation: nobody hears or sees what you write here. Make the "
    "changes you announced, and no others: {kinds}. Call update_artifact for "
    "each, with the text this time (`base_version`, and `edits` or "
    "`updated_content`). Where you can't see the current text above, read it "
    "first. If a text needs no change after all, don't call the tool for it "
    "and write [nothing to change].]")
AGAIN_LINE = "[Not saved yet: {kinds}. Try again with the text above.]"
NOTHING = "[nothing to change]"

NO_ANSWER_TEXT = "The change could not be written."
WITHDRAWN_TEXT = (
    "Something this conversation rests on may not reach AI any more, so "
    "nothing was written.")
CAPPED_TEXT = "The account reached its limit, so nothing was written."


@celery.task()
def carry_out(reply_id, user_id):
    """Carry out what the answer *reply_id* of *user_id* asks for."""
    with flask_app.app_context():
        work = changes.take(reply_id)
        if work is None or work["user"] != user_id:
            return
        if changes.settle(work) and changes.kinds_of(work["calls"]):
            _Writer(work).run()


class _Writer:
    """The second request of one answer: the texts it changes."""

    def __init__(self, work):
        self.work = work
        self.user_id = work["user"]
        self.open = {kind: 0 for kind in changes.kinds_of(work["calls"])}
        self.messages = work["messages"]
        self.copies = ArtifactCopies(
            {int(i): stamp for i, stamp in work["stamps"].items()})
        self.hold = ApprovalHold(work["hold"], turn_node_id=work["reply"])
        self.licence = PayloadLicence(work["key"], logger=logger,
                                      label=f"Changes of {work['reply']}")
        self.licence.mark(*work["inputs"])
        self.reads = 0

    def run(self):
        try:
            self._write()
        except Exception:
            db.session.rollback()
            logger.exception("Live call: the changes of reply %s failed",
                             self.work["reply"])
            self._give_up(NO_ANSWER_TEXT)

    def _write(self):
        said = [c for c in self.work["calls"]
                if changes.kind_of(c) in self.open and _has_text(c)]
        if said:
            # The answer brought the text along: that is the first try.
            self._take(said)
        if not self.open:
            return
        self.messages = self.messages + between_requests(
            self.work["answer"], WRITE_LINE.format(kinds=self._kinds()))
        failures = 0
        while self.open:
            refused = self._refusal()
            if refused is not None:
                return self._give_up(refused)
            try:
                response = self._ask()
            except Exception as e:  # noqa: BLE001 - asked again
                db.session.rollback()
                if failures >= len(PAUSES) or _lasts(e):
                    raise
                logger.warning("Live call: the changes of reply %s are "
                               "asked for again (%s)", self.work["reply"],
                               type(e).__name__)
                time.sleep(PAUSES[failures])
                failures += 1
                continue
            self._answered(response)

    def _refusal(self):
        """Why the prompt may not be sent (again), or None."""
        from backend.utils.spend import user_is_capped
        if not changes.may_go_out(self.work):
            return WITHDRAWN_TEXT
        return CAPPED_TEXT if user_is_capped(self.user_id) else None

    def _ask(self):
        from backend.tasks.llm_completion import gated_voice_tools
        from backend.utils.thread_size import prompt_chars
        work, config = self.work, flask_app.config
        tools = gated_voice_tools(config)
        # The prompt, the tools and the effort of the conversation, so that
        # the provider's cache still matches; for the writing itself, the
        # effort of an answer they asked to think about.
        effort = ({"effort": work["effort"],
                   "turn_effort": config["LIVE_CALL_HARDER_EFFORT"]}
                  if work["effort"] else {})
        response = LLMProvider.get_completion(
            work["model"], self.messages,
            get_api_keys_for_usage(config, self.licence.key_type),
            tools=tools, prompt_cache_key=work["cache_key"],
            user_id=self.user_id, **effort)
        db.session.add(APICostLog(
            user_id=self.user_id, model_id=work["model"],
            request_type="conversation",
            prompt_chars=prompt_chars(self.messages, tools),
            **llm_cost_log_fields(work["model"], response)))
        db.session.commit()
        return response

    def _answered(self, response):
        from backend.tasks.llm_completion import RETRIEVAL_TOOLS
        calls = response.get("tool_calls") or []
        text = (response.get("content") or "").strip()
        writes = [c for c in calls if c.get("name") == "update_artifact"
                  and changes.kind_of(c) in self.open]
        reads = [c for c in calls if c.get("name") in RETRIEVAL_TOOLS]
        lines = self._take(writes)
        if reads and self.reads < MAX_READS:
            self.reads += 1
            lines += self._read(reads)
        elif not writes and NOTHING in text.lower():
            # Its answer promised more than there was to change.
            for kind in list(self.open):
                self._end(kind, None)
        elif not writes:
            for kind in list(self.open):
                self._failed(kind, {"error": NO_ANSWER_TEXT})
        if self.open:
            self.messages = self.messages + between_requests(
                text or "[update_artifact]", "\n\n".join(
                    lines + [AGAIN_LINE.format(kinds=self._kinds())]))

    # ── the tools ────────────────────────────────────────────────────────
    def _execute(self, calls):
        from backend.tasks.llm_completion import _execute_tool_calls
        return _execute_tool_calls(
            calls, db.session.get(Node, self.work["node"]),
            changes.load_chain(self.work["chain"]), self.user_id,
            client=self.work["client"], hold=self.hold,
            licence=self.licence, copies=self.copies)

    def _take(self, calls):
        """Make the writes *calls*, one after the other, each saved with
        its entry in the answer's record. Returns what the model is told of
        the ones that were refused."""
        from backend.tasks.llm_completion import (
            _artifact_current_text, _artifact_write_report)
        lines = []
        for call in calls:
            kind = changes.kind_of(call)
            if kind not in self.open:
                continue
            result = self._execute([call])[0]
            if result.get("status") in ("success", "pending_approval"):
                self._end(kind, result)
                continue
            self._failed(kind, result)
            if kind in self.open:
                lines.append(f"[{_artifact_write_report(result, self.user_id)}]")
                current, row = _artifact_current_text(
                    result, self.user_id, licence=self.licence)
                if current is not None:
                    lines.append(current)
                    self._shown("user_artifact", row.id)
                    self.copies.given(row)
        return lines

    def _read(self, calls):
        from backend.tasks.llm_completion import (
            MAX_RETRIEVAL_INJECTION_CHARS, _retrieval_injection_text,
            _retrieval_pin)
        from backend.utils.artifact_versions import stored_version
        lines = []
        for result in self._execute(calls):
            text = (_retrieval_injection_text(result, self.user_id,
                                              licence=self.licence)
                    if result.get("status") == "success" else None)
            if text is None:
                lines.append(f"[{result.get('name')}: "
                             f"{result.get('error') or 'not available'}]")
                continue
            lines.append(text)
            for table, ids in changes.rows_read(result).items():
                for row_id in ids:
                    self._shown(table, row_id)
            pinned, artifact_id = _retrieval_pin(result)
            if pinned == "user_artifact" and artifact_id:
                self.copies.given(stored_version(artifact_id, self.user_id))
        db.session.commit()
        return ["\n\n".join(lines)[:MAX_RETRIEVAL_INJECTION_CHARS]]

    def _shown(self, table, row_id):
        """The next request holds this row's text too."""
        rows = self.work["rows"]
        rows[table] = sorted({*rows.get(table, ()), row_id})

    # ── how it ends ──────────────────────────────────────────────────────
    def _failed(self, kind, result):
        self.open[kind] += 1
        if self.open[kind] >= TRIES:
            self._end(kind, {
                "name": "update_artifact", "input": {"kind": kind},
                **result, "status": "error"})

    def _end(self, kind, result):
        """*result*: the change's entry in the answer's record; None: there
        was nothing to change."""
        self.open.pop(kind, None)
        if changes.record(self.work["node"], kind, result):
            db.session.commit()
        else:
            # The answer was deleted: its change is not made.
            db.session.rollback()
            self.open.clear()

    def _give_up(self, text):
        for kind in list(self.open):
            self.open[kind] = TRIES
            self._failed(kind, {"error": text})

    def _kinds(self):
        return ", ".join(f"'{kind}'" for kind in self.open)


def _has_text(call):
    given = call.get("input") or {}
    return bool(given.get("edits") or given.get("updated_content"))


def _lasts(error):
    """Whether asking again can't help."""
    from backend.tasks.llm_completion import _account_failure, _policy_block
    return bool(_account_failure(error) or _policy_block(error))
