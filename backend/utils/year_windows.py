"""A long year (YEAR_V1, A.232; docs/YOUR-YEAR.md, "A long year"): one of
more than year_making.DIRECT_TOKENS is read whole by the person's own chat
model, in windows of about WINDOW_TOKENS.

1. The windows of the first quarter of the year are read, at the same time.
   Each answers with notes by topic (prompts/year_window.txt): what
   happened, what changed, who and what things are, wishes and what came of
   them, small facts that touch another topic. Every note names its
   entries, some have the person's own sentence.
2. The other windows, at the same time too, each with the topics and wishes
   found so far.
3. One short request over the notes, without the entries, brings together
   what stands in different windows (prompts/year_join.txt).
4. Code takes the entries that were named, then those in which it finds a
   word of a wish, up to DIRECT_TOKENS. The writer reads these and the
   notes of the main topics, the second reader these
   (year_making.write_year), as they read a short year.

Made in advance, 1 and 2 are a provider batch each (half the price; nobody
waits). Between sending one and its answer no worker holds the row: it is in
state "batched", and ``collect`` (every minute) books the cost, puts the
answers into the row and sends the run on. Made on the button, they are
ordinary requests, AT_ONCE at a time.

What was read is in ``YearReview.work`` (encrypted) from answer to answer.
A run that failed leaves it there for KEEP_WORK, and the next one goes on
with it: nothing is read, or paid, twice.

A window's request is put together right before it is sent, from the entries
as they are then. Hours can lie between that and the answer, so an answer is
kept as it came, and every use of it looks at the entries as they are at
that moment (``found``): a note goes when one of its entries was deleted,
set to None or edited since it was read, and a quote when it does not stand
in its entry word for word.
"""
import json
import logging
import re
from concurrent.futures import (
    CancelledError, ThreadPoolExecutor, as_completed)
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import zip_longest

from flask import current_app

from backend.extensions import db
from backend.models import APICostLog, User, YearBatchJob, YearReview
from backend.utils import year_entries as ye
from backend.utils import year_making as ym
from backend.utils import year_text as yt
from backend.utils.llm_batch import (
    BATCH_JOB_MAX_AGE, batch_check_and_collect, batch_submit)

logger = logging.getLogger(__name__)

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# One window, in tokens as the chat model counts them.
WINDOW_TOKENS = 100_000
# The first of this many shares of the windows is read before the others,
# which get its topics and wishes: resolutions stand at the start of a year.
SHARES = 4
# Ordinary requests at the same time.
AT_ONCE = 3
# What one window may write down.
MAX_TOPICS, MAX_NOTES = 10, 60
# The wishes the later windows are told; of more, the first quarter of
# these and a choice spread over the rest.
MAX_TOLD = 40
# What the joining request may name.
JOIN_TOPICS, JOIN_ENTRIES, JOIN_WISHES, JOIN_PAIRS = 8, 25, 12, 8
# The notes on who people and what things are that the writer gets beside
# those of the main topics.
MAX_WHO = 40
# Of those of the first quarter the later windows get this many.
TOLD_WHO = 20
# People with more than one name in the notes, whom the joining request lists.
JOIN_PEOPLE = 30
# Of a named entry with more tokens than this the writer gets the sentences
# around those that were named.
LONG_ENTRY = 1_500
# When more than one in this many windows of a batch brought no answer, the
# run stops, and so it does when the model declined that many. Fewer are
# asked for again with ordinary requests.
MISSING = 4
# What a failed run read stays for the next one this long.
KEEP_WORK = timedelta(days=3)

KINDS = {"who": "who or what it is",
         "before": "how it stood before", "wish": "a wish",
         "came_of": "what came of a wish", "changed": "something changed",
         "aside": "said in passing", "happened": "happened"}


# ── The stored work ─────────────────────────────────────────────────────

def _sealed(work):
    from backend.utils.encryption import encrypt_content
    return encrypt_content(json.dumps(work, ensure_ascii=False))


def _opened(row):
    from backend.utils.encryption import decrypt_content
    return json.loads(decrypt_content(row.work))


def _planned(making, entries, left_out):
    """The windows of a year nobody has read yet: runs of whole entries,
    about the same size."""
    total = sum(map(making.size, entries))
    count = max(1, -(-total // WINDOW_TOKENS))
    begins, before = [], 0
    for i, e in enumerate(entries):
        if len(begins) < count and before * count >= total * len(begins):
            begins.append(i)
        before += making.size(e)
    return {"provider": making.provider, "left_out": left_out,
            "order": [e.node_id for e in entries], "begins": begins,
            # {entry's number: its text as it was read}
            "read": {},
            # {window: the model's answer; None when it declined}
            "answers": {}, "sent": []}


def _left_by_a_failed_run(row, provider):
    """The newest failed making of this year that has something read, not
    too old, by a model of the same provider."""
    last = YearReview.query.filter(
        YearReview.user_id == row.user_id, YearReview.year == row.year,
        YearReview.state == "failed", YearReview.work.isnot(None),
        YearReview.started_at > datetime.utcnow() - KEEP_WORK
    ).order_by(YearReview.id.desc()).first()
    if last is None or _opened(last)["provider"] != provider:
        return None
    return last


def work_for(row, making, entries, left_out):
    """The work of *row*, or None when its year is read in one request."""
    if row.work:
        work = _opened(row)
        if work["provider"] != making.provider:
            # The person chose another provider's model since: the next
            # making reads the year with that one.
            raise ym.YearFailed("stopped")
        return work
    if sum(map(making.size, entries)) <= ym.DIRECT_TOKENS:
        return None
    last = _left_by_a_failed_run(row, making.provider)
    if last is None:
        work = _planned(making, entries, left_out)
    else:
        # What the model declined is asked once more.
        work = _opened(last)
        work.update(sent=[], answers={
            i: a for i, a in work["answers"].items() if a is not None})
        row.read_nodes, last.work = last.read_nodes, None
    row.work = _sealed(work)
    db.session.commit()
    return work


def anything_read(row):
    """Whether *row* holds something a next making can go on with."""
    return bool(row.work) and any(_opened(row)["answers"].values())


def drop_old_work():
    """What failed runs read, once nobody goes on with it (daily)."""
    n = YearReview.query.filter(
        YearReview.state == "failed", YearReview.work.isnot(None),
        YearReview.started_at <= datetime.utcnow() - KEEP_WORK
    ).update({"work": None}, synchronize_session=False)
    db.session.commit()
    return n


# ── Reading ─────────────────────────────────────────────────────────────

class LongYear:
    """The windows of one year, and what is done with their answers."""

    def __init__(self, making, row, entries, work):
        self.making, self.row_id, self.work = making, row.id, work
        self.by_itself = row.by_itself
        # The numbers stay those of the first go.
        number = {n: i + 1 for i, n in enumerate(work["order"])}
        self.entries = [replace(e, number=number[e.node_id])
                        for e in entries if e.node_id in number]
        self.by_number = {e.number: e for e in self.entries}
        self.parts = len(work["begins"])
        self.first = max(1, self.parts // SHARES)

    def _window(self, i):
        begins = self.work["begins"] + [len(self.work["order"])]
        return [e for e in self.entries
                if begins[i] < e.number <= begins[i + 1]]

    def _answered(self, i):
        return str(i) in self.work["answers"]

    def _next(self):
        """The windows to read now: those of the first quarter, then the
        others; [] when all are read."""
        todo = [i for i in range(self.parts) if not self._answered(i)]
        return [i for i in todo if i < self.first] or todo

    def _save(self):
        YearReview.query.filter_by(id=self.row_id, state="running").update(
            {"work": _sealed(self.work)}, synchronize_session=False)
        db.session.commit()

    def _build(self, i):
        """(what reads window *i*, {number: the text it carries}), put
        together at this moment; (None, {}) when nothing of it may be read
        any more."""
        part = self.making.now(self._window(i))
        if not part:
            return None, {}
        return one_block(
            "<entries>\n" + ye.render_entries(part) + "\n</entries>\n\n"
            + ym.prompt_text(
                "year_window", part=i + 1, parts=self.parts,
                earlier=_told(self.found()) if i >= self.first else "",
                max_topics=MAX_TOPICS, max_notes=MAX_NOTES),
            self.making.reader()), {str(e.number): _mark(e) for e in part}

    def read(self):
        """Read what is not read yet. False when a batch is out: the run
        ends here and goes on when its answers are there."""
        sent, self.work["sent"] = self.work["sent"], []
        missing = [i for i in sent if not self._answered(i)]
        if len(missing) > max(1, len(sent) // MISSING):
            raise ym.YearFailed("model")
        if missing:
            self._read_now(missing)
        while todo := self._next():
            if not self.by_itself:
                self._read_now(todo)
            elif self._send(todo):
                return False
        if self.unread() * MISSING > self.parts:
            raise ym.YearFailed("declined")
        return True

    def unread(self):
        """How many windows the model said nothing about."""
        return sum(a is None for a in self.work["answers"].values())

    def _ask(self, i):
        """(the answer about window *i*, None when there is none to be had;
        {number: the text it was given}), in a thread of its own."""
        carried = {}

        def build():
            messages, read = self._build(i)
            carried.update(read)
            return messages
        with self.making.app.app_context():
            try:
                return self.making.ask(build, notes_in, once=True) or {}, \
                    carried
            except ym.YearFailed as e:
                if e.code not in ("declined", "no_answer"):
                    raise
                return None, carried
            finally:
                db.session.remove()

    def _read_now(self, windows):
        """Ordinary requests, saved one by one as they are answered."""
        pool = ThreadPoolExecutor(AT_ONCE, thread_name_prefix="year")
        stopped = None
        try:
            asked = {pool.submit(self._ask, i): i for i in windows}
            for done in as_completed(asked):
                try:
                    answer, carried = done.result()
                except CancelledError:
                    continue
                except ym.YearFailed as e:
                    # The others that are out are paid for: kept too.
                    stopped = stopped or e
                    for other in asked:
                        other.cancel()
                    continue
                self.work["read"].update(carried)
                self.work["answers"][str(asked[done])] = answer
                self._save()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if stopped is not None:
            raise stopped

    def _send(self, windows):
        """Give *windows* to the provider as one batch; the row and the
        batch's job are written together. False when nothing was left to
        send."""
        from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS
        from backend.utils import anthropic_batch_deletion, year_ahead
        making, read_at = self.making, datetime.utcnow()
        model = making.app.config["SUPPORTED_MODELS"][making.chat]
        requests = {}
        for i in windows:
            messages, carried = self._build(i)
            if messages is None:
                self.work["answers"][str(i)] = {}
                continue
            self.work["read"].update(carried)
            requests[i] = {
                # Anthropic: ^[a-zA-Z0-9_-]{1,64}$
                "custom_id": f"year-{self.row_id}-{i}",
                "user_id": making.user_id, "model_id": making.chat,
                "api_model": model["api_model"], "messages": messages,
                "max_tokens": min(model.get(
                    "max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
                    DEFAULT_MAX_OUTPUT_TOKENS),
                "one_shot": True}
        if not requests:
            self._save()
            return False
        making.may_go_on()
        if year_ahead.switched_off():
            raise ym.YearFailed("stopped", account=True)
        db.session.commit()
        out = batch_submit({making.provider: list(requests.values())},
                           _batch_keys(), "year")
        if not out:
            raise ym.YearFailed("model", account=bool(
                out.account_refused or out.queue_full))
        self.work["sent"] = list(requests)
        work = _sealed(self.work)
        for key, batch_id in out.items():
            db.session.add(YearBatchJob(
                provider_key=key, batch_id=batch_id, review_id=self.row_id,
                items=[{"custom_id": r["custom_id"],
                        "user_id": making.user_id, "window": i,
                        "model_id": making.chat,
                        "cost_ref": making.cost_ref,
                        "read_at": read_at.isoformat()}
                       for i, r in requests.items()]))
            anthropic_batch_deletion.register(
                key, batch_id, YearBatchJob.__tablename__)
        YearReview.query.filter_by(id=self.row_id, state="running").update(
            {"state": "batched", "work": work}, synchronize_session=False)
        db.session.commit()
        return True

    # ── What the windows wrote down ─────────────────────────────────────

    def found(self):
        """The notes as far as they hold at this moment: {"topics":
        [{"part", "name", "about", "notes"}], "wishes": {number of an
        entry: {"entry", "words", "about"}}, "entries": {number: entry}}.
        A note is {"numbers", "kind", "text", "quotes", "of", "when"}.
        An entry whose window found words in it that are not the person's
        is there with ``own`` False: no quote of it counts. A topic of
        which one of the entries is not there as it was read has no name:
        that can say what the entry said."""
        answers = sorted((int(i), a) for i, a in list(
            self.work["answers"].items()) if a)
        now = {e.number: e for e in self.making.now(
            [self.by_number[n] for n in sorted(_named(answers))
             if n in self.by_number])
            if self.work["read"].get(str(e.number)) == _mark(e)}
        for n in self.not_own():
            if n in now:
                now[n] = replace(now[n], own=False)
        out = {"topics": [], "wishes": {}, "entries": now}
        for i, answer in answers:
            room = MAX_NOTES
            for raw in _dicts(answer.get("topics"))[:MAX_TOPICS]:
                raws = _dicts(raw.get("notes"))[:room]
                notes = [n for r in raws if (n := _note(r, now))]
                gone = [n for r in raws for n in yt.known_numbers(
                    r.get("entries"), range(1, len(self.work["order"]) + 1))
                    if n not in now]
                room -= len(notes)
                if notes:
                    out["topics"].append({
                        "part": i + 1, "name": "" if gone else _line(
                            raw.get("topic"), 80),
                        "about": ym.about_words(raw.get("about")),
                        "notes": notes})
        for topic in out["topics"]:
            for note in topic["notes"]:
                for q in note["quotes"] if note["kind"] == "wish" else ():
                    wish = out["wishes"].setdefault(q["number"], {
                        "entry": now[q["number"]], "words": [], "about": []})
                    wish["words"].append(q["words"])
                    wish["about"] += topic["about"]
        for topic in out["topics"]:
            for note in topic["notes"]:
                if note["of"] not in out["wishes"]:
                    note["of"] = None
        return out

    def not_own(self):
        """The numbers of the entries in which a window found words that
        are not the person's."""
        return {n for a in list(self.work["answers"].values()) if a
                for n in _numbers_in(a.get("not_own")) if n in self.by_number}

    def _joined(self):
        """(found, the joining request's answer about it)."""
        found = {}

        def messages():
            found.clear()
            found.update(self.found())
            if not found["topics"]:
                return None
            return one_block(ym.prompt_text(
                "year_join", parts=self.parts, noted=_noted(found["topics"]),
                max_topics=JOIN_TOPICS, max_entries=JOIN_ENTRIES,
                max_wishes=JOIN_WISHES, max_together=JOIN_PAIRS,
                max_people=JOIN_PEOPLE), self.making.reader())
        answer = self.making.ask(messages, notes_in, once=True)
        return found, answer or {}

    def choose(self):
        """(the entries the writer reads, notes), where notes(sent) gives
        what it is told beside the entries *sent* of a request, and
        {number: entry} of those the notes were made from."""
        found, joined = self._joined()
        known = {n for t in found["topics"] for note in t["notes"]
                 for n in note["numbers"]}

        def numbers(value, limit):
            return list(dict.fromkeys(
                yt.known_numbers(value, known)))[:limit]
        topics = [(_line(raw.get("name"), 80),
                   numbers(raw.get("entries"), JOIN_ENTRIES))
                  for raw in _dicts(joined.get("topics"))[:JOIN_TOPICS]]
        wishes = [list(dict.fromkeys(
            numbers([raw.get("wish")], 1)
            + numbers(raw.get("with"), JOIN_ENTRIES)))
            for raw in _dicts(joined.get("wishes"))[:JOIN_WISHES]]
        pairs = [numbers(pair, 2) for pair in yt.as_list(
            joined.get("together"))[:JOIN_PAIRS]]
        people = [p for raw in _dicts(joined.get("people"))[:JOIN_PEOPLE]
                  if (p := _person(raw, known))]
        words, not_own = _words(found), self.not_own()
        chosen, room = {}, ym.DIRECT_TOKENS

        def take(entries, limit):
            nonlocal room
            for e in entries:
                size = self.making.size(e)
                if e.number not in chosen and size <= min(room, limit):
                    chosen[e.number] = replace(
                        e, own=e.number not in not_own)
                    room -= size
                    limit -= size

        def named(some):
            """The entries of the lists of numbers *some*, by turns."""
            return [self._cut(found["entries"][n], words.get(n))
                    for turn in zip_longest(*some)
                    for n in turn if n is not None]
        take(named(wishes), room)
        take(named(pairs), room)
        take(named([n for _name, n in topics]), room)
        # Then what a search finds: the model passes over a sentence in the
        # middle of an entry about something else, a search does not. And
        # what was noted and not named here, spread over the year.
        about = {w[0]: found["wishes"][w[0]]["about"] for w in wishes
                 if w and w[0] in found["wishes"]} or {
            n: w["about"] for n, w in found["wishes"].items()}
        if any(about.values()):
            take(ym.touching(self.entries, about), room * 2 // 3)
        take(named([ym.evenly(sorted(known))]), room)

        def notes(sent):
            return _for_the_writer(self.found(), topics, wishes + pairs,
                                   {e.number for e in sent}, people)
        return [chosen[n] for n in sorted(chosen)], notes

    def _cut(self, entry, words):
        """*entry*, or when it is long what stands around *words*."""
        if self.making.size(entry) <= LONG_ENTRY or not words:
            return entry
        return ye.cut_around(entry, re.compile("|".join(
            r"\s+".join(map(re.escape, _first_sentence(w).split()))
            for w in words)))


def one_block(text, reader):
    """A request no other one begins with: the *reader*'s prompt and one
    text. One block, because a batch request at Anthropic carries only the
    first (llm_batch._convert_messages_for_anthropic)."""
    return [
        {"role": "system", "content": [{"type": "text", "text": reader}]},
        {"role": "user", "content": [
            {"type": "text", "text": text.strip()}]}]


def notes_in(content):
    """The answer to prompts/year_window.txt, or year_join.txt, in a
    reply, or None."""
    answer = ym.json_in(content)
    return answer if answer and isinstance(answer.get("topics"), list) \
        else None


def _mark(entry):
    """Tells whether an entry is still as it was read."""
    return entry.whole[:16]


def _dicts(value):
    return [v for v in yt.as_list(value) if isinstance(v, dict)]


def _line(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _named(value):
    """Every number in a model's answer that can be an entry's."""
    out, stack = set(), [value]
    while stack:
        v = stack.pop()
        if isinstance(v, (list, tuple)):
            stack += v
        elif isinstance(v, dict):
            stack += v.values()
        elif isinstance(v, int):
            out.add(v)
        elif isinstance(v, str) and v.isdecimal() and len(v) < 9:
            out.add(int(v))
    return out


def _numbers_in(value):
    """Every number in *value*, in whatever shape a model wrote the list:
    "12 (pasted)" counts too. Of an entry too many only the quotes are
    lost; one too few would let somebody else's words be quoted."""
    return {int(n) for n in re.findall(r"\d{1,8}", json.dumps(value))}


def _note(raw, now):
    """A model's note as ``found`` gives it, or None when it is empty, or
    names no entry or one that is not there as it was read."""
    numbers = yt.known_numbers(raw.get("entries"), now)
    text = _line(raw.get("note"), 600)
    if not text or not numbers or len(numbers) != len(
            yt.as_list(raw.get("entries"))):
        return None
    quotes = [q for r in _dicts(raw.get("quotes"))
              if (q := yt.quote_of(r, now))]
    kind = raw.get("kind") if raw.get("kind") in KINDS else "happened"
    of = yt.known_numbers([raw.get("of")], now)
    return {"numbers": sorted(set(numbers)), "text": text, "quotes": quotes,
            "kind": "happened" if kind == "wish" and not quotes else kind,
            "of": of[0] if of and kind == "came_of" else None,
            "when": now[min(numbers)].when}


def _person(raw, known):
    """Somebody with more than one name, or whom one can take for somebody
    else, as the joining request wrote them down: {"text", "numbers"}, or
    None when it does not say from which notes."""
    numbers = yt.known_numbers(raw.get("entries"), known)
    name = _line(raw.get("name"), 60)
    also = [a for v in yt.as_list(raw.get("also")) if (a := _line(v, 60))]
    who = _line(raw.get("who"), 200)
    if not name or not (also or who) or not numbers or len(numbers) != len(
            yt.as_list(raw.get("entries"))):
        return None
    return {"numbers": set(numbers), "text": name + (
        f" (also {', '.join(also[:10])})" if also else "")
        + (f": {who}" if who else "")}


def _first_sentence(words):
    return next((m.group() for m in ye.SENTENCE.finditer(words)
                 if len(m.group().strip()) > 3), words)


def _words(found):
    """{number: what was quoted of this entry}."""
    out = {}
    for topic in found["topics"]:
        for note in topic["notes"]:
            for q in note["quotes"]:
                out.setdefault(q["number"], []).append(q["words"])
    return out


def _told(found):
    """What a later window is told of the ones before it."""
    if not found["topics"]:
        return ""
    topics = {t["name"]: ", ".join(dict.fromkeys(t["about"]))
              for t in found["topics"] if t["name"]}
    out = ["\nThe topics of the first part of the year so far:\n"
           + "\n".join(f"- {name}" + (f" ({about})" if about else "")
                       for name, about in topics.items())] if topics else []
    who = [n["text"] for t in found["topics"] for n in t["notes"]
           if n["kind"] == "who"][:TOLD_WHO]
    if who:
        out.append("Who and what stands in it. Use the same names:\n"
                   + "\n".join(f"- {text}" for text in who))
    wishes = sorted(found["wishes"].items())
    if len(wishes) > MAX_TOLD:
        first = MAX_TOLD // SHARES
        wishes = wishes[:first] + sorted(
            ym.evenly(wishes[first:])[:MAX_TOLD - first])
    if wishes:
        out.append(
            "What they wished for in it. The number is that of the entry the "
            "wish stands in, which is not in this part. Look for what came "
            "of every one of them:\n" + "\n".join(
                f"[{n}] {w['entry'].when:%B}: \""
                + " ".join(dict.fromkeys(w["words"])) + "\""
                for n, w in wishes))
    return "\n\n".join(out) + "\n"


def _as_line(note, quotes=()):
    """One note as a later request reads it."""
    numbers = ", ".join(map(str, note["numbers"]))
    about = KINDS[note["kind"]] + (
        f" [{note['of']}]" if note["of"] else "")
    return (f"[{numbers}] {note['when'].day} {note['when']:%B} ({about}): "
            f"{note['text']}" + "".join(f" \"{q}\"" for q in quotes))


def _noted(topics):
    """All notes, for the joining request. A wish has its sentence."""
    def noted(t):
        return "\n".join([f"Part {t['part']}: {t['name'] or NO_NAME}"] + [
            _as_line(n, [q["words"] for q in n["quotes"]]
                     if n["kind"] == "wish" else ()) for n in t["notes"]])
    return "\n\n".join(map(noted, topics))


NO_NAME = "A topic"
WRITER_NOTES = (
    "You see a choice of the entries, not all of them: the numbers have "
    "gaps. Never write that something was not mentioned again or never "
    "happened; write what the last entry you see says. \"[...]\" stands "
    "where a part of an entry was left out; it is never part of a quote."
    "\n\n"
    "All entries of the year were read before, and notes were taken. These "
    "are the notes on its main topics, with the numbers of their entries. A "
    "sentence may be written from a note, and then names the entries of the "
    "note. Quote only from entries you see.\n\n")


def _for_the_writer(found, topics, together, there, people=()):
    """(what the writer is told, {number: entry} of the notes in it): the
    notes of the main *topics*, those of a topic in the order of time; who
    people are; *people* with more than one name; and the entries that were
    found to belong *together*. A sentence of the person's only from an
    entry the request carries (*there*)."""
    notes = sorted((n for t in found["topics"] for n in t["notes"]),
                   key=lambda n: n["when"])
    out, told = [], []

    def block(title, some):
        if some:
            told.extend(some)
            out.append(title + "\n" + "\n".join(_as_line(
                n, [q["words"] for q in n["quotes"] if q["number"] in there])
                for n in some))
    for name, numbers in topics:
        # Of a topic with an entry that is gone: its name can say what the
        # entry said.
        there_still = set(numbers) <= set(found["entries"])
        block(name if name and there_still else NO_NAME,
              [n for n in notes if set(n["numbers"]) & set(numbers)])
    block("Who else and what else is in the entries:",
          [n for n in notes if n["kind"] == "who"
           and not any(n is t for t in told)][:MAX_WHO])
    names = [p["text"] for p in people
             if p["numbers"] <= set(found["entries"])]
    if names:
        out.append("The names in the notes:\n"
                   + "\n".join(f"- {name}" for name in names))
    lines = [", ".join(f"[{n}]" for n in some if n in there)
             for some in together if len(there & set(some)) > 1]
    if lines:
        out.append("Entries that belong together, each line a wish and what "
                   "bears on it, or two that say something side by side. "
                   "See for yourself whether it is so:\n" + "\n".join(lines))
    return WRITER_NOTES + "".join(part + "\n\n" for part in out), {
        number: found["entries"][number]
        for n in told for number in n["numbers"]}


# ── The batches (made in advance) ───────────────────────────────────────

def _batch_keys():
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.llm_batch import apply_batch_key_override
    config = current_app.config
    return apply_batch_key_override(
        get_api_keys_for_usage(config, "chat"), config)


def _still_wanted(job):
    """Whether the year *job* reads for is still being made, for an account
    that may still be read, with the same provider."""
    from backend.utils import year_page as yp
    row = db.session.get(YearReview, job.review_id)
    if row is None or row.state != "batched":
        return False
    user = db.session.get(User, row.user_id)
    if user is None or yp.refusal(user) not in (None, "capped"):
        return False
    try:
        return ym.provider_of(ym.model_for(user)) == (
            job.provider_key.partition(":")[0])
    except ym.YearFailed:
        return False


def collect():
    """Every minute: the batches that ended go into their years, and each
    of those goes on. Then the runs of Loore's own whose worker or message
    was lost (year_page.settle). Returns how many batches ended."""
    from backend.utils import anthropic_batch_deletion, soft_limit
    from backend.utils import year_page as yp
    from backend.utils.error_privacy import describe_exception
    from backend.utils.llm_batch import drop_openai_batch
    from backend.utils.user_purge import cancel_job_once, cancel_requested
    ended, keys = 0, _batch_keys()
    for job in YearBatchJob.query.filter_by(status="pending").all():
        if not _still_wanted(job):
            cancel_job_once(YearBatchJob, job, where="year")
        try:
            results, pending, _ = batch_check_and_collect(
                {job.provider_key: job.batch_id}, keys,
                cancelled={job.batch_id} if cancel_requested(job) else ())
        except Exception as e:  # noqa: BLE001 - the next minute asks again
            soft_limit.reraise(e)
            logger.warning("Year batch %s not read: %s", job.batch_id,
                           describe_exception(e))
            results, pending = {}, True
        if not pending:
            if _take(job, results, "collected"):
                ended += 1
                anthropic_batch_deletion.delete_collected_batches(
                    results, keys, YearBatchJob.__tablename__)
        elif datetime.utcnow() - job.submitted_at > BATCH_JOB_MAX_AGE \
                and _take(job, results, "abandoned"):
            logger.error("Year batch %s never ended; given up", job.batch_id)
            if job.provider_key.startswith("openai:"):
                drop_openai_batch(keys.get("openai"), job.batch_id)
    for row in YearReview.query.filter(
            YearReview.by_itself.is_(True),
            YearReview.state.in_(yp.UNDER_WAY)).all():
        yp.settle(row)
    return ended


def _read_items(job, results, answers):
    """(the job's items with their outcome, the cost rows); the answers go
    into *answers*."""
    from backend.llm_providers import is_refused
    from backend.utils.cost import llm_cost_log_fields
    from backend.utils.llm_batch import blocked_items
    items, costs, blocked = [], [], blocked_items(results)
    for item in map(dict, job.items):
        window, result = str(item["window"]), results.get(item["custom_id"])
        if result is not None:
            costs.append(APICostLog(
                user_id=item["user_id"], model_id=item["model_id"],
                request_type=ym.REQUEST_TYPE, request_ref=item["cost_ref"],
                **llm_cost_log_fields(item["model_id"], result,
                                      batch=True)))
        answer = notes_in(result.get("content")) if result else None
        if item["custom_id"] in blocked or (result and is_refused(result)):
            item["outcome"], answers[window] = "declined", None
        elif answer is not None:
            item["outcome"], answers[window] = "read", answer
        else:
            item["outcome"] = "failed"
        items.append(item)
    return items, costs


def _take(job, results, status):
    """Close *job* and put its answers into the year: the claim, the cost
    rows and the answers in one commit, so that a worker that dies leaves
    all of it or nothing. False when another run was first."""
    from backend.utils import year_page as yp
    from backend.utils.error_privacy import describe_exception
    from backend.utils.spend import unblock_after_making
    job_id, row_id, now = job.id, job.review_id, datetime.utcnow()
    row = db.session.get(YearReview, row_id, populate_existing=True)
    going = row is not None and row.state == "batched"
    work = _opened(row) if going else {"answers": {}}
    items, costs = _read_items(job, results, work["answers"])
    # Nothing ran, and not because of the requests: no try of this year's.
    outside = not costs and bool(items) and (
        bool(getattr(results, "queue_full", None))
        or {i["custom_id"] for i in items}
        <= set(getattr(results, "transient_failures", ())))
    changes = {"state": "failed", "error": yp.ACCOUNT} if outside else {
        "state": "waiting", "work": _sealed(work) if going else None}
    db.session.commit()
    if not YearBatchJob.query.filter_by(id=job_id, status="pending").update(
            {"status": status, "collected_at": now, "items": items},
            synchronize_session=False):
        db.session.rollback()
        return False
    db.session.add_all(costs)
    if going:
        going = YearReview.query.filter_by(
            id=row_id, state="batched").update(
                {**changes, "started_at": now}, synchronize_session=False)
    db.session.commit()
    user = db.session.get(User, costs[0].user_id) if costs else None
    if user is not None:
        unblock_after_making(user, current_app.config)
    if going and not outside:
        try:
            yp.send(row_id)
        except Exception as e:  # noqa: BLE001 - settle sends it again
            logger.warning("Year %s not sent on: %s", row_id,
                           describe_exception(e))
    return True
