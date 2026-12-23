"""How a Community Archive pre-fill through API v1 goes on in a follow-up
run: shared by the admin's pre-fill (tasks/imports) and the pre-fill a
person said yes to (tasks/prefill_offer). Here, not in tasks/imports: a
task module that takes a name from another one while it loads makes that
one fail when it is the first a process loads (#964)."""

# Follow-up runs one pre-fill may take; past them it fails with a message
# saying that running it again continues where it stopped. Heuristic: 8
# runs of 30 min (tasks/imports.PREFILL_V1_RUN_SECONDS) hold any account
# read at one request every 2 s.
PREFILL_V1_MAX_CONTINUATIONS = 8
PREFILL_V1_CONTINUE_COUNTDOWN = 5  # seconds, as the chat import's resume


class PrefillContinues(Exception):
    """The pre-fill's API v1 read used its run's time; the stash holds what
    it read and the next run continues from the cursor."""

    def __init__(self, fetched, requests=None):
        super().__init__(f"{fetched} tweets read so far; continuing")
        self.fetched = fetched
        self.requests = requests
