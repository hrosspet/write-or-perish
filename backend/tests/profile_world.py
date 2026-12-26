"""A small world for the profile jobs and the person's edits (#619).

What runs for real, on SQLite: the routes that save an edit or go back to
a version, the hand-off after an import, the hourly passes, the
synchronous task, the batch seeder and poller, the window build, and the
export they read. What stands in: the clock, the model and the provider's
batch queue. A web request and a running job have a session each.

The stand-in model keeps what it is given, so that a lost edit shows:
every sentence the person writes carries a mark ("{u7}"), and every one of
its own another ("{m7}"); an update keeps the sentences of the profile it
updates, and a merge those of all the versions it reads, one about each
subject. Which one, it knows from the labels alone (``Model._merged``): a
mark is for the test, not for the model. A section of a profile is one
paragraph, or has a line for each sentence.

The world keeps its own account of what the person said (``Said``), and
``check`` compares it with the database after every step, and whenever a
job waits for a model. What must hold: every version the person saved is
contained in the profile in use (it descends from it, or a merge read it
and recorded that) or still waits to be merged, unless they went back to a
version from before it; every sentence they wrote, and did not change again
themselves, is in the text of the one or the other; and none that they
removed comes back (``_may_be_there``: when it may). A sentence of
theirs is there whole, also with a point inside it ("Dr. Amber").
"""
import ast
import contextlib
import datetime as datetime_module
import itertools
import random
import re
import sys
from datetime import timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

REAL_DATETIME = datetime_module.datetime
START = REAL_DATETIME(2026, 3, 1, 12)
MARK = re.compile(r"\{u\d+\}")          # of the person's sentences
ANY_MARK = re.compile(r"\{[um]\d+\}")   # and of the model's
HEADING = re.compile(r"#+ ")
UNITS = re.compile(r"\((\d+) units\)")
# What the labels of a merge's inputs say (exports._integration_messages).
WRITTEN = re.compile(r"- Written by the user on (\S+)")
MERGES = re.compile(r"- Merges Profile No\. .* the user wrote on ([^\s;]+)")
UPDATES = re.compile(r"- (?:Updates|Merges) Profile No\. ")
ONLY_CHANGES = "- Not a whole profile: only what the user changed"
REMOVED = "Removed by the user:"

# How the builds run. The keys are the settings of the server
# (backend/config.py); what is not named is off.
WAYS = {
    # One chunk after the other, by the synchronous task.
    "chain": {},
    # The same on the Batch API.
    "chain, batch": {"PROFILE_USE_BATCH": True},
    # As on the server: every build from the start of the writing is a
    # set of windows and one final merge.
    "windows": {"PROFILE_USE_BATCH": True,
                "PROFILE_INDEPENDENT_VERSIONS": True,
                "PROFILE_ONE_CHUNK_WINDOW_OPENAI": True,
                "PROFILE_ONE_CHUNK_WINDOW_ANTHROPIC": True},
    # An account not on the Batch path: its task hands over to windows.
    "windows, task": {"PROFILE_INDEPENDENT_VERSIONS": True,
                      "PROFILE_ONE_CHUNK_WINDOW_OPENAI": True,
                      "PROFILE_ONE_CHUNK_WINDOW_ANTHROPIC": True},
    # Small builds one chunk after the other, large ones as windows.
    "both": {"PROFILE_USE_BATCH": True,
             "PROFILE_INDEPENDENT_VERSIONS": True},
}
WAY_SETTINGS = sorted({key for way in WAYS.values() for key in way})

# The subjects a profile has a sentence about: the word that names the
# subject, its section, and how the model may put it.
SUBJECTS = {
    "river": ("SURFACE MAP", (
        "Walks along the river before breakfast, whatever the weather.",
        "Most thinking happens at the river, alone and early.")),
    "cello": ("SURFACE MAP", (
        "Practises the cello on weekend afternoons, badly and gladly.",
        "Weekends belong to the cello and to nobody else.")),
    "clinic": ("SHADOW MAP", (
        "Long shifts as a nurse at the clinic leave little patience.",
        "Is hard on colleagues at the clinic, and harder on themselves.")),
    "sister": ("SHADOW MAP", (
        "Puts off calling their sister and then feels guilty for days.",
        "An old quarrel with a sister is never named.")),
    "novel": ("LIGHT MAP", (
        "Has the patience to finish the novel begun four years ago.",
        "The unfinished novel is nearer its end than they admit.")),
    "garden": ("LIGHT MAP", (
        "Could teach others how to keep a garden through a dry year.",
        "Reads the garden better than most people read a book.")),
}
SECTIONS = ("SURFACE MAP", "SHADOW MAP", "LIGHT MAP")
WORDS = (
    "amber anchor basket beacon bishop blanket bracket bridge candle canyon "
    "carpet cavern chapel cherry cinder circus clover cobalt copper cotton "
    "cradle custard dagger dancer desert dollar donkey dragon ember engine "
    "falcon feather fiddle forest fossil fountain galley ginger glacier "
    "granite hammer harbor hazel helmet hollow hunter indigo island ivory "
    "jacket jungle kettle ladder lantern lemon lizard magnet marble meadow "
    "mirror monkey mustard needle nickel oyster paddle parrot pebble pepper "
    "pigeon pillow pirate pocket prairie pumpkin puzzle quartz rabbit raisin "
    "ribbon rocket saddle salmon shadow shovel silver spider sponge summit "
    "tailor temple thistle thunder timber turnip valley velvet violin walnut "
    "willow window winter zipper").split()
# A point that does not end the sentence, and what comes after it.
_NAMES = "|".join(["lately", *(word.title() for word in WORDS)])
_INSIDE = (rf"\b(?:(?:Dr|Mjr)\.(?= (?:{_NAMES})\b)|(?:hod|e\.g)\. |15\. )")
INSIDE = ("Dr. ", "Mjr. ", "4 hod. ", "e.g. ", "15. March ",
          "15. b\u0159ezna ")
SENTENCE = re.compile(rf"(?=\s*[^.\s])(?:{_INSIDE}|[^.])+\.")


class Failure(AssertionError):
    """The person's words are not where they must be."""


class Killed(BaseException):
    """The process running a job is gone: nothing after this is saved."""


class Clock:
    """The time every part of the backend reads. It moves a little at each
    reading, so no two rows have the same date."""

    def __init__(self):
        self.now = START

    def read(self):
        self.now += timedelta(milliseconds=1)
        return self.now


def set_clock(monkeypatch, clock):
    """``datetime.utcnow()`` reads ``clock``, everywhere in the backend."""
    class Meta(type):
        def __instancecheck__(cls, value):
            return isinstance(value, REAL_DATETIME)

    class Clocked(REAL_DATETIME, metaclass=Meta):
        @classmethod
        def utcnow(cls):
            return clock.read()

        @classmethod
        def now(cls, tz=None):
            now = clock.read()
            return now if tz is None else now.replace(
                tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(datetime_module, "datetime", Clocked)
    for name, module in list(sys.modules.items()):
        if (name.startswith("backend.")
                and not name.startswith("backend.tests")
                and vars(module).get("datetime") is REAL_DATETIME):
            monkeypatch.setattr(module, "datetime", Clocked)


def task_body(module, name):
    """The function under a Celery task's decorator (Celery is a stand-in
    in the tests, so the decorated name is a mock). It runs with the
    module's own names, as patched."""
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    found = {}
    exec(compile(ast.Module([node], []), module.__file__, "exec"),
         vars(module), found)
    return found[name]


# ── profile texts ─────────────────────────────────────────────────────────

def marks(text):
    return frozenset(MARK.findall(text or ""))


def all_marks(text):
    return frozenset(ANY_MARK.findall(text or ""))


def _parts(text):
    """The lines of a profile text, each as (its section, its sentences).
    What stands under no heading of the three (the dates above them, a
    window's events), and a heading itself, has the section None."""
    out, section = [], None
    for line in (text or "").splitlines():
        if HEADING.match(line):
            section = next((s for s in SECTIONS if s in line.upper()), None)
            out.append((None, [line]))
        elif section and line.strip():
            out.append((section, [s.strip() for s in SENTENCE.findall(line)]))
        else:
            out.append((None, [line]))
    return out


def read_lines(text):
    """[(section, sentence)] of a profile text. A heading in which the
    person wrote something is a sentence of its section."""
    out = []
    for section, found in _parts(text):
        if section is None and HEADING.match(found[0]) and marks(found[0]):
            section = next(s for s in SECTIONS if s in found[0])
        out += [(section, sentence) for sentence in found if section]
    return out


def write_text(lines, events=False, paragraphs=False):
    """A profile text of the sentences ``lines``."""
    parts = []
    for section in SECTIONS:
        there = [line for s, line in lines if s == section]
        heading = [line for line in there if HEADING.match(line)]
        parts.append("\n".join(heading or [f"### {section}"]) + "\n" + (
            " " if paragraphs else "\n").join(
                line for line in there if line not in heading))
    if events:
        parts.append("### EVENTS IN THIS WINDOW\n- 2025-01: a synthetic day")
    return "\n\n".join(parts) + "\n"


def subject_of(line):
    low = line.lower()
    return next((s for s in SUBJECTS if s in low), None)


def _place(line):
    """What makes two sentences the same one for a reader: their subject,
    else the mark, else the words."""
    found = MARK.findall(line)
    return subject_of(line) or (found[0] if found else line)


def _words(sentence):
    """A sentence without its marks and the full stop."""
    return re.sub(r"[\s.]+$", "", ANY_MARK.sub("", sentence)).strip()


def _marked(words, own):
    """A sentence with the marks ``own``."""
    return " ".join([re.sub(r"[\s.]+$", "", words).strip(), *own]) + "."


class Model:
    """The stand-in for every model. ``answer`` returns the text it writes
    for a prompt; the wording changes from call to call, the marks stay."""

    def __init__(self, seed, paragraphs):
        self.seed, self.paragraphs = seed, paragraphs
        self.calls = []      # (kind, marks in the prompt)
        self.sentences = 0
        self.own_words = False   # a merge rewrites the person's sentences

    def answer(self, messages):
        texts = [m["content"][0]["text"] for m in messages]
        rng = random.Random(f"{self.seed}/{len(self.calls)}")
        if len(texts) == 1 and "<existing_profile>" in texts[0]:
            kind, events = "update", False
            old = texts[0].rsplit("<existing_profile>", 1)[1].split(
                "</existing_profile>", 1)[0]
            lines = self._reworded(read_lines(old), rng)
        elif len(texts) == 1:
            kind, events = "chunk", "EVENTS IN THIS WINDOW" in texts[0]
            lines = self._fresh(rng)
        else:
            kind, events = "merge", False
            lines = self._merged(texts[:-1])
            if self.own_words:
                lines = self._in_its_own_words(lines, rng)
        self.calls.append((kind, frozenset().union(*map(marks, texts))))
        units = sum(int(n) for t in texts for n in UNITS.findall(t))
        tokens = int(units * 1.2) + 2000
        return {"content": write_text(lines, events, self.paragraphs),
                "input_tokens": tokens,
                "output_tokens": 900, "total_tokens": tokens + 900}

    def _sentence(self, words):
        self.sentences += 1
        return _marked(words, ["{m%d}" % self.sentences])

    def _fresh(self, rng):
        return [(section, self._sentence(rng.choice(wordings)))
                for section, wordings in SUBJECTS.values()]

    def _reworded(self, lines, rng):
        """An update keeps every sentence, some of them in other words, new
        ones each time; one of the person's keeps its mark, and is put in
        other words once at most (after more of that nobody could tell it
        is theirs)."""
        out, so_far = [], "In their own words, "
        new = WORDS[len(self.calls) % len(WORDS)]
        for section, line in lines:
            subject, own = subject_of(line), MARK.findall(line)
            if subject and not own and rng.random() < 0.3:
                line = self._sentence(rng.choice(SUBJECTS[subject][1]))
            elif own and so_far not in line and rng.random() < 0.2:
                line = _marked(f"{so_far}{new}, on {subject or 'this'}: "
                               f"{MARK.sub('', line)}", own)
            out.append((section, line))
        return out

    @staticmethod
    def _in_its_own_words(lines, rng):
        """Nothing of the person's wording is left, only the mark."""
        return [(section, _marked(" ".join([
            "Of the", subject_of(line) or "rest", "one could say:",
            *rng.sample(WORDS, 9)]), MARK.findall(line))
            if MARK.search(line) else line) for section, line in lines]

    @staticmethod
    def _merged(texts):
        """One sentence per subject, and every one about none. Of two the
        later version's stands, the user's over any other's, of two of the
        user's that of the later day; over all of them what the user
        changed, where the label says that an input is only that. A label
        "written by the user" goes for every sentence below it: the model
        cannot see which of them the user has touched. In a chain a
        sentence dates from the version that brought it in. (Only among
        versions that are nobody's words does one with a mark count more:
        what a merge took over from the user, the next is trusted to
        keep.)"""
        best, before = {}, {}   # place -> (rank, (section, line))
        for i, text in enumerate(texts):
            label = text.split("\n\n", 1)[0]
            wrote, merges = WRITTEN.search(label), MERGES.search(label)
            text, _, removed = text.partition(REMOVED)
            for line in filter(all_marks, removed.splitlines()):
                for place, (_rank, (_section, there)) in list(best.items()):
                    if all_marks(there) == all_marks(line):
                        del best[place]
            now = {}
            for section, line in read_lines(text):
                place = _place(line)
                old = before.get(place)
                rank = ((2, "", i) if ONLY_CHANGES in label
                        else (1, wrote[1], i) if wrote
                        else (1, merges[1], i) if merges
                        else (0, "own" if marks(line) else "", i))
                now[place] = (
                    old[0] if old and UPDATES.search(label)
                    and marks(old[1][1]) == marks(line) else rank,
                    (section, line))
                if place not in best or best[place][0] <= now[place][0]:
                    best[place] = now[place]
            before = now
        return [line for _rank, line in best.values()]


# ── what the person said ──────────────────────────────────────────────────

class Said:
    """The person's own account: ``kept``, the marks of the sentences that
    must stay; ``gone``, those they replaced, deleted or went back past,
    the model's too; ``versions``, their saved versions that must be
    contained or wait. A mark in neither set may stay or go: the person
    changed the same sentence again on a text that did not show it."""

    def __init__(self):
        self.kept = frozenset()
        self.gone = frozenset()
        self.versions = frozenset()
        self.written = frozenset()   # every mark of theirs so far
        self.aside = frozenset()     # the versions they went back past
        self.ever_aside = set()      # also those that count again since
        self.at = {}         # version id -> now(), when it was saved
        self.changes = {}    # version id -> the marks and subjects it removed
        self.deleted = {}    # mark -> the version that left it out, the words
        self.wrote = {}      # mark -> the words, each time they wrote it
        self.past = {}       # mark -> the return past it, the words
        self.unread = set()  # marks written under AI usage None
        self.replaced = {}   # mark -> the save that changed it unseen
        self.last = {}       # mark -> the save that wrote it last
        self.without = {}    # version id -> the subjects it deleted

    def now(self):
        return (self.kept, self.gone, self.versions, self.written,
                self.aside, dict(self.deleted), dict(self.wrote))

    def edited(self, before, after, version_id, subjects, held):
        """The person turned the text ``before`` into ``after``.
        ``subjects``: {mark: the subject of its sentence}; ``held``: what
        the version they had before them contains."""
        had, has = all_marks(before), all_marks(after)
        added, removed = has - had, had - has
        changed = {subject_of(line) for _s, line in
                   set(read_lines(before)) ^ set(read_lines(after))} - {None}
        self.changes[version_id] = removed, changed
        # An edit they went back past counts again once they save a text
        # that was made on it.
        again = [self.changes[i] for i in self.aside & held]
        # The same sentence changed again, on a text that did not show the
        # earlier change.
        replaced = {m for m in self.kept - had if any(
            m in left_out or subjects.get(m) in about
            for left_out, about in [(removed, changed), *again])}
        self.replaced.update(dict.fromkeys(replaced, version_id))
        self.last.update(dict.fromkeys(added, version_id))
        self.without[version_id] = {
            subject_of(line) for _s, line in read_lines(before)} - {
            subject_of(line) for _s, line in read_lines(after)} - {None}
        # Sentences of an old text saved again unchanged, which the person
        # had replaced or deleted since.
        old = (has - added) & self.gone
        self.kept = (self.kept - removed - replaced) | added
        self.gone = (self.gone - old - added) | removed
        self.deleted.update({mark: (version_id, sentence)
                             for _s, sentence in read_lines(before)
                             for mark in all_marks(sentence) & removed})
        self.wrote.update({mark: (*self.wrote.get(mark, ()), sentence)
                           for _s, sentence in read_lines(after)
                           for mark in marks(sentence) & added})
        self.versions |= {version_id}
        self.written |= added
        self.aside -= held

    def may_not_be_undone(self, held, there):
        """This change arrives while a build is under way whose base
        contains the versions ``held`` and has the marks ``there``. Of the
        edits they went back past before, those in it may count again: a
        copy made by an import looked the same as a return then."""
        self.gone -= there & set(self.past)
        self.kept = self.kept.difference(*(
            self.changes[i][0] for i in self.aside & held))

    def went_back_to(self, version_id, new_id, text, known=None):
        """The profile, now ``new_id``, is as it was at ``version_id``:
        what was saved after it is put aside. ``known``, for a version from
        before the repair, which has no list of what waited then: what it
        holds or is known now (``World._known``). Whether an edit from
        before it waited then or was put aside, nobody can tell: what they
        wrote there may be there, and what they removed there may not."""
        kept, gone, versions, written, aside, deleted, wrote = self.at.get(
            version_id, self.now())
        # Of two removals of a sentence, the one from before that counts,
        # and of its wordings those.
        self.deleted.update(deleted)
        self.wrote.update(wrote)
        self.kept, self.versions, there = kept, versions, all_marks(text)
        if known is not None:
            in_texts, ids, in_edits = known
            self.kept = kept & in_texts - {
                mark for i in ids - versions if i in self.changes
                for mark in self.changes[i][0]}
            self.versions = versions & ids
            # What an edit removed that counted there and is not known now
            # may be there, unless one that is known removed it too.
            unknown = {i for i in self.changes
                       if i <= version_id and i not in aside | ids}
            by_known, by_unknown = (
                {mark for i in which & set(self.changes)
                 for mark in self.changes[i][0]} for which in (ids, unknown))
            gone = gone - in_texts - (by_unknown - by_known)
            there = there | in_edits
        self.past.update({mark: (new_id, self.wrote[mark][-1])
                          for mark in self.written - written})
        self.aside = aside | {i for i in self.changes if i > version_id}
        self.ever_aside |= self.aside
        self.gone = (gone | (self.written - written) | (kept - self.kept)
                     ) - there


class World:
    """One account and what happens to it. Every step is a method;
    ``trace`` lists them as they ran."""

    def __init__(self, app, monkeypatch, clock):
        self.app, self.clock, self.monkeypatch = app, clock, monkeypatch
        self.reset(0, "chain")
        self._patch()

    # ── set up ────────────────────────────────────────────────────────

    def reset(self, seed, way):
        """A new account; nothing of the last one is left."""
        from backend.extensions import db
        from backend.models import (
            APICostLog, Node, ProfileBatchJob, User, UserProfile)
        self.seed, self.trace, self.n_marks = seed, [], 0
        self.queue, self.batches, self.states = [], {}, {}
        # A story with an odd number has paragraphs.
        self.paragraphs = bool(seed % 2)
        self.said, self.model = Said(), Model(seed, self.paragraphs)
        self.before_repair = frozenset()
        self.subjects = {}   # mark -> the subject of its sentence
        self.n_batches = self.n_tasks = 0
        self.points = self.commits = self.fault = None
        self.asides, self.dead, self.depth = {}, False, 0
        self.broke_off, self.known = False, set()
        self.switched = False
        self.clock.now = START
        self.set_way(way)
        with self.process():
            for model in (ProfileBatchJob, APICostLog, UserProfile, Node):
                db.session.query(model).delete()
            db.session.query(User).delete()
            user = User(username=f"w{seed}", plan="alpha", twitter_id=None,
                        approved=True, default_ai_usage="chat")
            db.session.add(user)
            db.session.commit()
            self.user_id = user.id

    def set_way(self, way):
        self.way = way
        for key in WAY_SETTINGS:
            self.app.config[key] = WAYS[way].get(key, False)

    def _patch(self):
        import backend.celery_app as celery_app
        import backend.llm_providers as providers
        import backend.utils.notifications as notifications
        from backend.extensions import db
        from backend.tasks import exports, profile_batch, profile_windows
        from backend.tests.fake_redis import install
        from backend.utils import conversation_stash
        put = self.monkeypatch.setattr
        self.redis = install(self.monkeypatch)
        put(exports, "flask_app", self.app)
        put(profile_batch, "flask_app", self.app)
        put(profile_windows, "flask_app", self.app)
        self.bodies = {"update": task_body(exports, "update_user_profile")}
        put(exports, "update_user_profile", self._queued("update"))
        put(profile_windows, "advance_profile_windows",
            self._queued("advance"))
        put(profile_batch, "seed_profile_batch_for_user",
            self._queued("seed"))
        put(celery_app.celery, "AsyncResult", lambda task_id: SimpleNamespace(
            state=self.states.get(task_id, "PENDING")), raising=False)
        import backend.utils.task_owner as task_owner
        put(task_owner, "record_task_owner", lambda *a, **k: None)
        put(notifications, "notify_profile_ready", lambda *a, **k: None)
        put(conversation_stash, "running_job", lambda *a, **k: None)
        put(profile_batch, "batch_pipeline_lock",
            lambda: contextlib.nullcontext(True))
        put(profile_batch, "batch_submit", self._submit)
        put(profile_batch, "batch_check_and_collect", self._collect)
        put(profile_batch, "list_batches", lambda *a, **k: {})
        put(profile_batch.anthropic_batch_deletion, "register",
            lambda *a, **k: None)
        put(providers.LLMProvider, "count_tokens",
            staticmethod(lambda *a, **k: self._point()))
        put(providers.LLMProvider, "get_completion",
            staticmethod(self._complete))
        self._commit = db.session.commit
        put(db.session, "commit", self._watched_commit)

    def _queued(self, name):
        def apply_async(args=(), kwargs=None, task_id=None, countdown=0,
                        **_kw):
            self.n_tasks += 1
            task_id = task_id or f"task-{self.n_tasks}"
            self.queue.append(SimpleNamespace(
                name=name, id=task_id, args=args, kwargs=kwargs or {},
                due=self.clock.now + timedelta(seconds=countdown)))
            return SimpleNamespace(id=task_id)
        return SimpleNamespace(
            apply_async=apply_async,
            delay=lambda *args, **kwargs: apply_async(args, kwargs))

    @contextlib.contextmanager
    def process(self):
        """A process of its own: a new session, closed at the end."""
        with self.app.app_context():
            yield

    # ── the stand-ins ─────────────────────────────────────────────────

    def _watched_commit(self):
        """A commit; the run is killed right after the one ``kill``
        names, and a dead process commits nothing more."""
        if self.dead and not self.depth:
            raise Killed()
        self._commit()
        if self.commits is not None and not self.depth:
            self.commits -= 1
            if self.commits <= 0:
                self.dead = True
                raise Killed()

    def _point(self):
        """A moment in a run at which it waits for a provider: something
        else may happen meanwhile (``during``)."""
        if self.points is None or self.depth:
            return None
        self.points += 1
        try:
            self.check()    # what the page shows now
        except Failure as failure:
            self.fault = failure    # the job may catch it
            raise
        step = self.asides.pop(self.points, None)
        if step is not None:
            self.depth += 1
            try:
                self.do(*step)
            finally:
                self.depth -= 1
        return None

    def _answer(self, messages):
        out = self.model.answer(messages)
        read = self.model.calls[-1][1] & self.said.unread
        if read:
            self.fault = Failure(f"a model was sent words written under AI "
                                 f"usage None: {sorted(read)}")
            raise self.fault    # the job may catch it; ``check`` does not
        return out

    def _complete(self, model_id, messages, api_keys, **_kw):
        out = self._answer(messages)
        self._point()
        if self.failing:
            raise RuntimeError("the provider failed")
        return out

    def _submit(self, requests_by_provider, keys, phase=None):
        from backend.utils.llm_batch import SubmittedBatches, openai_batch_key
        out = SubmittedBatches()
        for provider, requests in requests_by_provider.items():
            for request in requests:
                key = provider if provider == "anthropic" else \
                    openai_batch_key(request["api_model"],
                                     request.get("endpoint"))
                if key not in out:
                    self.n_batches += 1
                    out[key] = f"batch-{self.n_batches}"
                    self.batches[out[key]] = {}
                self.batches[out[key]][request["custom_id"]] = dict(
                    self._answer(request["messages"]), batch=True)
        return out

    def _collect(self, batch_ids, keys, **_kw):
        (key, batch_id), = batch_ids.items()
        if batch_id not in self.ended:
            return {}, dict(batch_ids), {}
        return ({} if self.failing else self.batches.get(batch_id, {})), {}, {}

    # ── what the test reads ───────────────────────────────────────────

    def user(self):
        from backend.extensions import db
        from backend.models import User
        return db.session.get(User, self.user_id)

    def shown(self):
        """The versions the page has shown, newest first: the first is on
        it now."""
        from backend.utils.profile_versions import current_profile_query
        return current_profile_query(self.user_id).all()

    def profile(self):
        """The profile in use: the newest version a model may read."""
        from backend.utils.privacy import AI_ALLOWED
        return next((p for p in self.shown() if p.ai_usage in AI_ALLOWED),
                    None)

    def text(self):
        with self.process():
            profile = self.profile()
            return profile.get_content() if profile is not None else ""

    def pending(self):
        from backend.models import ProfileBatchJob
        with self.process():
            return [j.batch_id for j in ProfileBatchJob.query.filter_by(
                status="pending").order_by(ProfileBatchJob.id)]

    # ── the steps ─────────────────────────────────────────────────────

    def do(self, name, kwargs=None):
        """One step, and the check after it."""
        kwargs = kwargs or {}
        note = getattr(self, name)(**kwargs)
        shown = ", ".join(f"{k}={v!r}" for k, v in kwargs.items())
        self.trace.append("    " * self.depth + f"{name}({shown})"
                          + (f"   # {note}" if note else ""))
        self.check()
        return note

    def later(self, hours=1):
        self.clock.now += timedelta(hours=hours)
        self.redis.advance(hours * 3600)

    def _nodes(self, units, first, last):
        """``units`` of writing, in entries of 15,000 at most, dated from
        ``first`` to ``last``."""
        from backend.extensions import db
        from backend.models import Node
        count = max(1, -(-units // 15_000))
        step = (last - first) / count
        for i in range(count):
            at = first + step * i + timedelta(milliseconds=self.n_marks)
            each = units // count
            node = Node(user_id=self.user_id, node_type="user",
                        ai_usage="chat", token_count=each, created_at=at,
                        updated_at=self.clock.read())
            node.set_content(f"({each} units) a synthetic day")
            node.token_count = each
            db.session.add(node)
        db.session.commit()
        return first

    def write(self, units=90_000):
        """New writing in Loore, today."""
        with self.process():
            now = self.clock.read()
            self._nodes(units, now, now + timedelta(minutes=5))
        self.later(1)

    def import_writing(self, months_ago=24, units=60_000, months=2):
        """An import of ``months`` months of writing."""
        from backend.routes.import_data import (
            _hand_off_profile_update_after_import)
        with self.process():
            first = START - timedelta(days=30 * months_ago)
            last = min(first + timedelta(days=30 * months), self.clock.now)
            earliest = self._nodes(units, min(first, last), last)
            _hand_off_profile_update_after_import(
                self.user(), earliest, units)

    def rebuild(self):
        """Build profile: from the start of the writing."""
        from backend.extensions import db
        from backend.tasks import exports, profile_batch
        with self.process():
            user = self.user()
            user.profile_needs_full_regen = True
            db.session.commit()
            if profile_batch.use_batch_for_user(user, self.app.config):
                profile_batch._seed_profile_batches(
                    users=[user], ignore_backoff=True)
            else:
                exports.maybe_trigger_profile_update(
                    user.id, force_full_regen=True)

    def hour(self):
        """An hour later: the hourly passes."""
        from backend.models import User
        from backend.tasks import exports, profile_batch
        self.later(1.1)
        with self.process():
            for user in User.profile_eligible_query().all():
                exports.maybe_trigger_incremental_profile_update(user)
        with self.process():
            profile_batch._seed_profile_batches()

    @contextlib.contextmanager
    def _run(self, during, kill, fails):
        """A run of a job: ``during`` = (n, step, kwargs), a step at the
        n-th moment it waits for a provider; ``kill``: the process is gone
        after that many commits; ``fails``: the provider fails."""
        self.points, self.commits, self.dead = 0, kill, False
        self.failing = bool(fails)
        self.asides = {during[0]: tuple(during[1:])} if during else {}
        from backend.extensions import db
        try:
            with self.process():
                try:
                    yield
                except Killed:
                    db.session.rollback()
        finally:
            self.points = self.commits = None
            self.broke_off = self.dead or self.failing
            self.dead = self.failing = False
            self.asides = {}

    failing = False
    ended = frozenset()

    def run(self, during=None, kill=None, fails=False):
        """The oldest queued task runs."""
        from backend.tasks import profile_batch, profile_windows
        if not self.queue:
            return "nothing queued"
        task = self.queue.pop(0)
        self.clock.now = max(self.clock.now, task.due)
        self.states[task.id] = "STARTED"
        done = False
        with self._run(during, kill, fails):
            try:
                if task.name == "update":
                    self.bodies["update"](SimpleNamespace(
                        request=SimpleNamespace(id=task.id),
                        update_state=lambda *a, **k: None),
                        *task.args, **task.kwargs)
                elif task.name == "advance":
                    profile_windows.advance(task.args[0], task.id,
                                            *task.args[1:])
                else:
                    profile_batch._seed_profile_batch_for_user_impl(
                        *task.args, **task.kwargs)
                done = True
            except Failure:
                raise
            except Exception as e:  # as a worker: logged, the task failed
                self.states[task.id] = "FAILURE"
                return f"{task.name} failed: {type(e).__name__}"
        if done:
            self.states[task.id] = "SUCCESS"
        return task.name if done else f"{task.name}, killed"

    def collect(self, during=None, kill=None, fails=False, only=None):
        """The poller: the finished batches are collected (``only``: just
        that one of those in the queue)."""
        from backend.tasks import profile_batch
        pending = self.pending()
        if not pending:
            return "nothing in the queue"
        self.ended = frozenset(pending if only is None
                               else [pending[only % len(pending)]])
        with self._run(during, kill, fails):
            profile_batch._poll_profile_batches()
        self.ended = frozenset()

    def ai(self, on):
        """The account's AI usage: Chat, or None."""
        from backend.extensions import db
        with self.process():
            self.user().default_ai_usage = "chat" if on else "none"
            db.session.commit()

    def own_words(self):
        """From now on a merge puts the person's sentences in words of its
        own."""
        self.model.own_words = True

    def switch(self, way):
        """The server's settings change, once in a story. Changed twice
        while one window set is built, they can leave an account that gets
        the same update every hour; that has nothing to do with #619."""
        if self.switched:
            return "changed already"
        self.switched = True
        self.set_way(way)

    def repair(self):
        """The repair of #619 reaches the server: every version and every
        request in the queue is as the code before it left them, without
        the lists. Nothing happens where that code could not have left them
        so: it knew one waiting version, with the rounds before it."""
        from sqlalchemy import null
        from sqlalchemy.orm.attributes import flag_modified
        from backend.extensions import db
        from backend.models import ProfileBatchJob, UserProfile
        if not hasattr(UserProfile, "waiting_profile_ids"):
            return "this is the code before it"
        from backend.utils.profile_edits import Versions, _in_use

        def state():
            user, row = self.user(), _in_use(self.user_id)
            versions = Versions(self.user_id)
            return (versions.saves([row.id]), versions.rounds(row.id),
                    versions.waiting(user, row)) if row else None
        with self.process():
            before, versions = state(), Versions(self.user_id)
            if before and before[1] and not before[2]:
                # Planned for a rebuild that has not saved a version yet.
                self.user().profile_pending_merge_id = before[1][-1]
            rows = UserProfile.query.filter_by(user_id=self.user_id).all()
            for row in rows:
                row.merged_profile_ids = null()
                row.waiting_profile_ids = null()
            could, bases = True, set()
            for job in ProfileBatchJob.query.filter_by(status="pending"):
                for item in job.items:
                    bases.add(item.get("base_id"))
                    ids = item.pop("user_version_ids", None)
                    newest = item.get("user_version_id")
                    if ids is not None:
                        base = item.get("base_id")
                        could &= set(ids) == {
                            *versions.rounds(base), *versions.rounds(newest),
                            newest} - {None}
                flag_modified(job, "items")
            db.session.flush()
            if not could or state() != before:
                db.session.rollback()
                return "the code before could not have left this"
            db.session.commit()
            self.before_repair = frozenset(row.id for row in rows)
            for row in rows:
                if row.id in bases:
                    self.said.may_not_be_undone(
                        self._held(self._rows(), row.id),
                        all_marks(row.get_content()))

    # ── the person's own steps ────────────────────────────────────────

    def _request(self, method, path, body=None):
        with self.process():
            client = self.app.test_client()
            with client.session_transaction() as session:
                session["_user_id"] = str(self.user_id)
                session["_fresh"] = True
            response = client.open(path, method=method, json=body)
            if response.status_code >= 300:
                return None
            return response.get_json()["profile"]["id"]

    def _mark(self, subject):
        self.n_marks += 1
        mark = "{u%d}" % self.n_marks
        self.subjects[mark] = subject
        return mark

    def _own_words(self, count=6):
        rng = random.Random(f"{self.seed}/words/{self.n_marks}")
        words = rng.sample(WORDS, count)
        if rng.random() < 0.4:
            inside = rng.choice(INSIDE)
            if inside in INSIDE[:2]:
                words[3] = words[3].title()
            words[3] = inside + words[3]
        return " ".join(words)

    def _removed_from(self, text):
        """The sentences of the person's own that they have removed and
        that ``text`` does not have, as they were, oldest first."""
        return [sentence for mark, (_version, sentence)
                in self.said.deleted.items()
                if MARK.match(mark) and mark in self.said.gone
                and not HEADING.match(sentence)
                and not marks(sentence) & marks(text)]

    def _inserted(self, parts, section, words):
        """``words`` as a new sentence of ``section``, if there is one."""
        there = [found for s, found in parts if s == section]
        heading = next((i for i, (_s, found) in enumerate(parts)
                        if found and found[0].startswith("#")
                        and section in found[0].upper()), None)
        if self.paragraphs and there:
            there[0].insert(0, words)
        elif heading is not None:
            parts.insert(heading + 1, (section, [words]))
        else:
            return False
        return True

    def _changed(self, text, change, subject):
        """``text`` as the person leaves it, or None when there is nothing
        of that kind to change."""
        parts = _parts(text)
        places = [(found, i) for section, found in parts if section
                  for i in range(len(found))]
        at = next(((found, i) for found, i in places
                   if subject_of(found[i]) == subject), None)
        own = [(found, i) for found, i in places if MARK.search(found[i])]
        if change == "reword" and at is not None:
            found, i = at
            words = _words(found[i]).split()[:-1]
            found[i] = _marked(" ".join([*words, "lately"]),
                               [self._mark(subject)])
        elif change == "rewrite" and at is not None:
            found, i = at
            found[i] = _marked(f"On the {subject}: {self._own_words()}",
                               [self._mark(subject)])
        elif change == "add":
            words = _marked(self._own_words(), [self._mark(None)])
            if self.n_marks % 5 == 0:
                words = f"#1 {words}"
            if not self._inserted(parts, SUBJECTS[subject][0], words):
                return None
        elif change == "heading":
            found = next((found for _section, found in parts
                          if HEADING.match(found[0])
                          and SUBJECTS[subject][0] in found[0]), None)
            if found is None:
                return None
            found[0] = f"### {SUBJECTS[subject][0]}" + (
                "" if marks(found[0]) else ": " + _marked(
                    self._own_words(), [self._mark(None)]))
        elif change == "again" and self._removed_from(text):
            words = self._removed_from(text)[-1]
            about = subject_of(words)
            there = [(found, i) for found, i in places
                     if about and subject_of(found[i]) == about]
            if there:
                found, i = there[0]
                found[i] = words
            elif not self._inserted(
                    parts, SUBJECTS[about or subject][0], words):
                return None
        elif change == "drop" and own:
            found, i = own[len(own) // 2]
            del found[i]
        elif change == "trim" and at is not None:
            found, i = at
            del found[i]
        else:
            return None
        return "\n".join(" ".join(found) for section, found in parts
                         if found or not section) + "\n"

    def edit(self, change="rewrite", subject="river", of=0, also=None):
        """The person changes a sentence and saves. ``of`` 0: of the
        version on the page; 1, 2, ...: in a form left open since the page
        showed that older one. ``also``: a subject whose sentence they
        rewrite in the same save."""
        from backend.extensions import db
        from backend.models import UserProfile
        from backend.utils.privacy import AI_ALLOWED
        with self.process():
            shown = self.shown()
            before = version_id = None
            held = frozenset()
            if shown:
                version = shown[min(of, len(shown) - 1)]
                version_id, before = version.id, version.get_content()
                held = self._held(self._rows(), version_id)
        if version_id is None:
            after = write_text([(SUBJECTS[subject][0], _marked(
                f"On the {subject}: {self._own_words()}",
                [self._mark(subject)]))])
            new_id = self._request("POST", "/profile/", {"content": after})
        else:
            after = self._changed(before, change, subject)
            if also:
                after = self._changed(after or before, "rewrite",
                                      also) or after
            if after is None:
                return "nothing to change"
            new_id = self._request("PUT", f"/profile/{version_id}",
                                   {"content": after})
        if new_id is None or new_id == version_id:
            raise Failure("the edit was not saved as a version")
        with self.process():
            readable = db.session.get(
                UserProfile, new_id).ai_usage in AI_ALLOWED
        if readable:
            self.said.edited(before or "", after, new_id, self.subjects,
                             held)
            self.saved(new_id)
        else:
            self.said.unread |= (marks(after) - marks(before)
                                 - self.said.written)
        added = " ".join(sorted(marks(after) - marks(before)))
        return f"{version_id} -> {new_id} {added}{'' if readable else ' None'}"

    def go_back(self, to=1):
        """The person goes back to an older version in the list."""
        from backend.utils.privacy import AI_ALLOWED
        from backend.utils.profile_versions import visible_profiles_query
        with self.process():
            versions = visible_profiles_query(self.user_id).all()
            if len(versions) < 2:
                return "no older version"
            old = versions[min(to, len(versions) - 1)]
            old_id, text = old.id, old.get_content()
            readable = old.ai_usage in AI_ALLOWED
            known = (self._known(old) if old_id in self.before_repair
                     else None)
        new_id = self._request("POST", f"/profile/revert/{old_id}")
        if new_id is None:
            return "already the current version"
        if readable:
            self.said.went_back_to(old_id, new_id, text, known)
            self.saved(new_id)
        return f"{old_id} -> {new_id}"

    # ── the check ─────────────────────────────────────────────────────

    def saved(self, row_id):
        """A version was just written: what the person had said then."""
        self.said.at[row_id] = self.said.now()

    def _known(self, version):
        """What ``version`` holds, or the profile in use and the versions
        waiting there: the marks in their texts, the ids, and the marks in
        the texts of the person's versions among these."""
        from backend.tasks import exports
        rows = self._rows()
        known = [version, *exports.waiting_user_versions(self.user())]
        if self.profile() is not None:
            known.append(self.profile())
        ids = frozenset().union(*(self._held(rows, v.id) for v in known))
        return (frozenset().union(*(marks(v.get_content()) for v in known)),
                ids, frozenset().union(*(
                    marks(rows[i].get_content()) for i in ids
                    if rows[i].generated_by == "user")))

    def _rows(self):
        from backend.models import UserProfile
        return {r.id: r for r in UserProfile.query.filter_by(
            user_id=self.user_id)}

    def _held(self, rows, row_id):
        """The ids version ``row_id`` contains: its predecessors, the
        versions a merge among them recorded, and what those contain."""
        seen, stack = set(), [row_id]
        while stack:
            row = rows.get(stack.pop())
            if row is None or row.id in seen:
                continue
            seen.add(row.id)
            stack += [row.parent_profile_id, *_recorded(row)]
        return seen

    def _read_whole(self, rows, row_id, so_far=None):
        """What version ``row_id`` contains, without what a merge among its
        predecessors read in part only: it left lines to a later edit, made
        on that, which waited then, and the person went back past that one.
        This, and nothing else, is merged a second time."""
        so_far = {} if so_far is None else so_far
        row = rows.get(row_id)
        if row is None:
            return set()
        if row_id not in so_far:
            found = set().union(*(
                self._read_whole(rows, i, so_far)
                for i in (row.parent_profile_id, *_recorded(row))))
            for later in self.said.ever_aside.intersection(
                    _recorded(row) and row.waiting_profile_ids or ()):
                saves = self._saves(rows, later)
                found = {i for i in found
                         if saves.isdisjoint(self._saves(rows, i))}
            so_far[row_id] = found | {row_id}
        return so_far[row_id]

    def _may_be_there(self, rows, profile, waiting, mark):
        """Whether a sentence the person took out, by an edit or by going
        back, may be there for now, or for good: two of these three are so.

        - The edit that took it out still waits, and the page says so.
        - It is there in other words than those they took out: nothing in
          the texts tells then that it is the same.
        - The profile goes on from a text from before that, which had it (an
          import went back to that text, or a build began with it). Or a
          merge of edits made one on the other brought it in again: it
          compares lines (#421), and takes one that a model has put in other
          words and moved for another line."""
        there = [s for _section, s in read_lines(profile.get_content())]
        lineage, row = [], profile
        while row is not None and row not in lineage:
            lineage.append(row)
            row = rows.get(row.parent_profile_id)
        for taken in (self.said.deleted.get(mark), self.said.past.get(mark)):
            if taken is None:
                continue
            by, words = taken
            since = itertools.takewhile(lambda row: row.id != by, lineage)
            oldest = [row for row in since
                      if mark in all_marks(row.get_content())][-1]
            if (any(by in self._held(rows, v.id) for v in waiting)
                    + (words not in there)
                    + (oldest.id < by or self._one_on_the_other(
                        rows, oldest))) > 1:
                return True
        return (self._between_two_merges(rows, waiting, mark)
                or self._known_limit(rows, mark))

    def _between_two_merges(self, rows, waiting, mark):
        """An edit they went back past counts again, because they saved a
        page that a rebuild had made on it. On that page another edit of
        the same sentence had taken its place already, one made on a text
        that did not show it. A run merges the one, then the page they
        saved: until then the sentence is there. So is one whose place a
        later wording had taken that the waiting edit changed. Not once the
        run is over, unless it broke off: then until the next one."""
        if not (self.points is not None or self.pending() or self.broke_off):
            return False
        for version in waiting:
            saves = self._saves(rows, version.id)
            if (mark not in all_marks(version.get_content())
                    and any(mark in all_marks(rows[i].get_content())
                            or self.subjects.get(mark) in self._subjects_of(i)
                            for i in saves)
                    and not any(mark in self.said.changes[i][0]
                                for i in saves if i in self.said.changes)):
                return True
        return False

    def _subjects_of(self, save):
        """The subjects of the sentences they changed in ``save``."""
        return self.said.changes.get(save, ((), ()))[1]

    def _known_limit(self, rows, mark):
        """Two cases in which a sentence may be back for good. No merge
        records that it left one out because a later edit had another in
        its place, so once that one no longer stands, nobody can tell."""
        counts = [i for i in self.said.changes if i not in self.said.aside]
        # Not one that they deleted or changed themselves on its page.
        return not any(mark in self.said.changes[i][0] for i in counts) and (
            self._chosen_between(rows, mark, counts)
            or self._left_out_there(rows, mark, counts))

    def _chosen_between(self, rows, mark, counts):
        """They changed one sentence in two forms, a merge chose the later
        wording, and they deleted that one."""
        both = {self.said.replaced.get(mark), self.said.last.get(mark)}
        return None not in both and any(
            self.subjects.get(mark) in self.said.without[i]
            and both <= self._held(rows, i) for i in counts)

    def _left_out_there(self, rows, mark, counts):
        """A rebuild merged an edit without this sentence, which a later
        one had changed. They went back past both, then saved a page made
        on that merge: the first edit counts again."""
        wrote = self.said.last.get(mark)
        back = self.said.past.get(mark, (None,))[0]
        return None not in (wrote, back) and any(
            mark not in all_marks(rows[v].get_content())
            and any(wrote in self._saves(rows, merged)
                    for merged in _recorded(rows[v]))
            for i in counts if i > back for v in self._held(rows, i))

    def _one_on_the_other(self, rows, version):
        """Whether one of the person's edits that ``version`` contains was
        made on a text with all the others."""
        saves = self._saves(rows, version.id)
        return any(saves <= self._held(rows, i) for i in saves)

    def _saves(self, rows, row_id):
        """The person's edits that version ``row_id`` contains."""
        return {i for i in self._held(rows, row_id)
                if rows[i].generated_by == "user"
                and rows[i].generation_type != "revert"}

    def check(self, at_rest=False):
        """The sentence at the top of this file, read from the database."""
        from backend.tasks import exports
        if self.fault is not None:
            raise self.fault
        with self.process():
            profile = self.profile()
            if profile is None:
                if self.said.kept:
                    raise Failure("there is no profile left")
                return
            waiting = exports.waiting_user_versions(self.user())
            text = profile.get_content()
            there = all_marks(text)
            then = frozenset().union(*(marks(v.get_content())
                                       for v in waiting))
            lost = self.said.kept - there - (frozenset() if at_rest else then)
            if lost:
                self._fail(f"lost: {sorted(lost)}", profile, waiting)
            for _section, sentence in read_lines(text):
                for mark in marks(sentence) & set(self.said.wrote):
                    # An earlier wording, while the save with the last waits
                    # (or of a sentence that may stay or go).
                    wrote = self.said.wrote[mark][
                        -1 if mark in self.said.kept and not waiting else 0:]
                    if ("one could say:" not in sentence and not any(
                            _words(words) in sentence for words in wrote)):
                        self._fail(f"cut: {mark}, they wrote: {wrote[-1]}",
                                   profile, waiting)
            rows = self._rows()
            back = {m for m in self.said.gone & there
                    if not self._may_be_there(rows, profile, waiting, m)}
            if back:
                self._fail(f"came back: {sorted(back)}", profile, waiting)
            held = self._held(rows, profile.id)
            nowhere = self.said.versions - held.union(
                *(self._held(rows, v.id) for v in waiting))
            if nowhere:
                self._fail(f"neither contained nor waiting: "
                           f"{sorted(nowhere)}", profile, waiting)
            for row in rows.values():
                if getattr(row, "window_set", None):
                    continue    # a final names those of its base too
                twice = set(_recorded(row)) & self._held(
                    rows, row.parent_profile_id)
                if twice and hasattr(row, "waiting_profile_ids"):
                    twice &= self._read_whole(rows, row.parent_profile_id)
                if twice:
                    self._fail(f"version {row.id} merged {sorted(twice)} "
                               f"again", profile, waiting)
            if at_rest:
                self.known |= {m for m in there - self.said.kept
                               if self._known_limit(rows, m)}
            if at_rest and waiting:
                self._fail("still waiting with nothing left to do",
                           profile, waiting)

    def _fail(self, what, profile, waiting):
        raise Failure(
            f"{what}\nway: {self.way}, seed: {self.seed}\n"
            f"profile in use: {profile.id} ({profile.generation_type}, by "
            f"{profile.generated_by})\n{profile.get_content()}\n"
            f"waiting: {[v.id for v in waiting]}\nsteps:\n  "
            + "\n  ".join(self.trace))

    def rest(self, rounds=60):
        """Time passes and every job runs, until nothing more happens;
        then the profile holds everything the person said."""
        def after(job):
            job()
            self.check()
            for _ in range(200):
                if not self.queue:
                    return
                self.run()
                self.check()
            raise Failure("a job asks for the next one without end\n  "
                          + "\n  ".join(self.trace))
        self.ai(True)
        quiet = 0
        for _ in range(rounds):
            before = self._state()
            after(self.hour)
            after(self.collect)
            quiet = quiet + 1 if self._state() == before else 0
            if quiet >= 3 and not self.queue and not self.pending():
                self.trace.append("rest()")
                self.check(at_rest=True)
                return
        raise Failure("the jobs never come to rest\n  "
                      + "\n  ".join(self.trace))

    def _state(self):
        from backend.models import UserProfile
        with self.process():
            return (UserProfile.query.filter_by(user_id=self.user_id).count(),
                    len(self.model.calls))


def _recorded(row):
    """The versions of the person's a merge recorded, read from its row."""
    ids = getattr(row, "merged_profile_ids", None)
    if ids is not None:
        return list(ids)
    return [row.merged_profile_id] if row.merged_profile_id else []


MODEL_IDS = ("claude-opus-5.5", "claude-haiku-5.5", "gpt-6.2-astra",
             "gpt-6-luna", "gpt-6.1-sol")


@contextlib.contextmanager
def open_world(monkeypatch, path):
    """The world, with its database at ``path`` (a file: a request and a
    job then have a connection each)."""
    # celery_app first: it resolves the exports <-> profile_batch import
    # cycle in the safe order.
    import backend.celery_app  # noqa: F401
    import backend.routes.export_data  # noqa: F401
    import backend.routes.import_data  # noqa: F401
    import backend.tasks.profile_windows  # noqa: F401
    from flask import Flask
    from flask_login import LoginManager
    from sqlalchemy import event
    from backend.config import Config
    from backend.extensions import db
    from backend.models import APICostLog, Node, User, UserProfile
    from backend.routes.profile import profile_bp
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{path}",
        SECRET_KEY="test-secret", TESTING=True,
        DEFAULT_LLM_MODEL="claude-opus-5.5",
        SUPPORTED_MODELS={k: Config.SUPPORTED_MODELS[k] for k in MODEL_IDS},
        PROFILE_VERSION_MODEL_ANTHROPIC="claude-haiku-5.5",
        PROFILE_VERSION_MODEL_OPENAI="gpt-6-luna",
        PROFILE_MERGE_MODEL_ANTHROPIC="claude-opus-5.5",
        PROFILE_MERGE_MODEL_OPENAI="gpt-6.1-sol",
        PROFILE_VERSION_MODEL_CROSS_PROVIDER="gpt-6-luna",
        PROFILE_MERGE_MODEL_CROSS_PROVIDER="claude-opus-5.5",
        # Small groups, so that a build of three windows has one.
        PROFILE_MERGE_STRUCTURE="grouped", PROFILE_MERGE_GROUP_SIZE=2)
    db.init_app(app)
    login = LoginManager(app)
    login.user_loader(lambda user_id: db.session.get(User, int(user_id)))
    app.register_blueprint(profile_bp, url_prefix="/profile")
    clock = Clock()

    def dated(_mapper, _connection, row):
        if row.created_at is None:
            row.created_at = clock.read()

    with app.app_context():
        engine = db.engine

        @event.listens_for(engine, "connect")
        def fast(connection, _record):
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=OFF")
        db.create_all()
        set_clock(monkeypatch, clock)
        world = World(app, monkeypatch, clock)

        def saved(_mapper, _connection, row):
            world.saved(row.id)
        dated_rows = (UserProfile, APICostLog, Node)
        for model in dated_rows:
            event.listen(model, "before_insert", dated)
        event.listen(UserProfile, "after_insert", saved)
        try:
            yield world
        finally:
            for model in dated_rows:
                event.remove(model, "before_insert", dated)
            event.remove(UserProfile, "after_insert", saved)
            db.session.remove()
            db.drop_all()
            engine.dispose()


# ── stories ───────────────────────────────────────────────────────────────

# "again": the person writes a sentence of theirs again, word for word, that
# they had removed.
CHANGES = ("rewrite", "rewrite", "reword", "add", "add", "drop", "trim",
           "again", "heading")


def _a_person_step(rng):
    roll = rng.random()
    if roll < 0.76:
        step = {"change": rng.choice(CHANGES),
                "subject": rng.choice(list(SUBJECTS)),
                "of": 0 if roll < 0.62 else rng.randint(1, 4)}
        if rng.random() < 0.25:
            step["also"] = rng.choice(list(SUBJECTS))
        return "edit", step
    if roll < 0.86:
        return "go_back", {"to": rng.randint(1, 4)}
    if roll < 0.95:
        return _an_import(rng)
    return "ai", {"on": rng.random() < 0.6}


def _an_import(rng):
    return "import_writing", {
        "months_ago": rng.choice((1, 3, 6, 10, 14, 18, 24, 40, 60)),
        "units": rng.choice((3_000, 20_000, 60_000, 120_000, 260_000)),
        "months": rng.choice((1, 2, 6))}


def next_step(world, rng, person=_a_person_step):
    """A step at random, among those that can do something now."""
    options = [(6, "person"), (2, "import"), (1.2, "write"), (0.8, "rebuild"),
               (3, "hour"), (0.3, "ai"), (0.25, "switch"), (0.25, "repair")]
    if world.queue:
        options.append((9, "run"))
    if world.pending():
        options.append((8, "collect"))
    kind = rng.choices([o[1] for o in options],
                       [o[0] for o in options])[0]
    if kind == "person":
        return person(rng)
    if kind == "import":
        return _an_import(rng)
    if kind == "write":
        return "write", {"units": rng.choice((4_000, 30_000, 90_000,
                                              200_000))}
    if kind == "ai":
        return "ai", {"on": rng.random() < 0.7}
    if kind == "switch":
        return "switch", {"way": rng.choice(list(WAYS))}
    if kind in ("run", "collect"):
        kwargs = {}
        roll = rng.random()
        if roll < 0.35:
            kwargs["during"] = (rng.randint(1, 5),) + person(rng)
        elif roll < 0.47:
            kwargs["kill"] = rng.randint(1, 8)
        elif roll < 0.55:
            kwargs["fails"] = True
        if kind == "collect" and rng.random() < 0.2:
            kwargs["only"] = rng.randint(0, 3)
        return kind, kwargs
    return kind, {}


# Few subjects, many corrections and deletions: edits meet in one sentence.
MEETING = ("river", "river", "clinic", "cello")
MEETING_CHANGES = ("rewrite", "rewrite", "rewrite", "trim", "trim", "drop",
                   "add", "reword", "again")


def _a_meeting_step(rng):
    roll = rng.random()
    if roll < 0.72:
        step = {"change": rng.choice(MEETING_CHANGES),
                "subject": rng.choice(MEETING),
                "of": 0 if rng.random() < 0.55 else rng.randint(1, 8)}
        if rng.random() < 0.15:
            step["also"] = rng.choice(MEETING)
        return "edit", step
    if roll < 0.97:
        return "go_back", {"to": rng.randint(1, 8)}
    return _an_import(rng)


def steered_step(world, rng):
    """As ``next_step``, but steered to where edits meet: old forms, going
    back, rebuilds. Two losses that were in none of 6,160 stories of
    ``next_step`` are in two of 750 of these, 30 steps long (#619)."""
    options = [(7, "person"), (1.2, "import"), (1.2, "write"),
               (1.6, "rebuild"), (3, "rest"), (1, "hour"), (0.6, "any")]
    if world.queue:
        options.append((5, "run"))
    if world.pending():
        options.append((4, "collect"))
    kind = rng.choices([o[1] for o in options],
                       [o[0] for o in options])[0]
    if kind == "any":
        return next_step(world, rng, _a_meeting_step)
    if kind == "person":
        return _a_meeting_step(rng)
    if kind == "import":
        return _an_import(rng)
    if kind == "write":
        return "write", {"units": rng.choice((30_000, 90_000, 90_000))}
    if kind in ("run", "collect") and rng.random() < 0.4:
        return kind, {
            "during": (rng.randint(1, 5),) + _a_meeting_step(rng)}
    return kind, {}


def a_story(world, seed, way, length, choose=next_step):
    """A random story: an account with some writing, then ``length``
    steps, then rest. Returns the steps, so that it can be told again."""
    rng = random.Random(seed)
    world.reset(seed, way)
    story = [("import_writing", {
        "months_ago": 26, "months": 24,
        "units": rng.choice((6_000, 40_000, 100_000, 200_000, 400_000))})]
    if rng.random() < 0.8:
        story.append(("rest", {}))
    if rng.random() < 0.2:
        story.append(("own_words", {}))
    try:
        for step in list(story):
            world.do(*step)
        for _ in range(length):
            story.append(choose(world, rng))
            world.do(*story[-1])
        story.append(("rest", {}))
        world.do("rest")
    except Failure as failure:
        failure.story = story
        raise
    return story


def tell(world, seed, way, story):
    """The same steps again, or those of them that are left."""
    world.reset(seed, way)
    for name, kwargs in story:
        world.do(name, kwargs)


def shorten(world, seed, way, story, same=lambda failure: True):
    """The fewest steps that still fail: steps are left out as long as
    ``same`` still holds for what the rest of them raises."""
    def fails(steps):
        try:
            tell(world, seed, way, steps)
        except Failure as failure:
            return same(failure)
        except Exception:
            return False
        return False

    size = max(1, len(story) // 2)
    while size:
        at = 0
        while at < len(story):
            less = story[:at] + story[at + size:]
            if fails(less):
                story = less
            else:
                at += size
        size //= 2
    return story
