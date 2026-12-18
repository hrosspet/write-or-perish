"""Every account Loore makes for a person is made here (``person_account``).

Peter, 2026-12-11: "I want everyone to be able to save references and make
them searchable". While EXTERNAL_REFERENCES_DEFAULT_ON (config) is on, a
new account starts with "External references" on
(``User.external_content_enabled``); off, it starts as it always did, with
the column's default (off). The column's default itself does not change:
the value is set here, where the account is made, so nothing in the
schema moves.

The places that make an account for a person, each through
``person_account``:

* sign-up with X (routes/auth._create_x_user) and by email link
  (routes/auth._finish_email_sign_in); an invitation signs up through
  these two as well, and so does the invite question's "go on without it";
* accounts prepared ahead of their owner: the admin's whitelist, which the
  first letters and the cohort tools use too (routes/admin.
  whitelist_x_handle), a pre-fill bundle's load (utils/prefill_bundle_load.
  _new_account) and scripts/load_user.py.

Accounts that are not a person's are made with ``User(...)`` directly and
keep the column's default: the AI model accounts replies are written under,
the system accounts (utils/system_accounts), the authors a dump names
(scripts/load_user.py, scripts/seed_staging_from_fixture.py) and the rows
scripts/clone_node_to_staging.py copies as they are.
backend/tests/test_external_references_default_on.py lists every place
that calls ``User(...)``, so a new one has to choose.

Nothing else is set here: nothing is sent anywhere when an account is
made. With the switch on, the existing sweeps decide what is read, as for
an account whose owner turned it on (AI usage None sends nothing; an
account kept to one provider other than the embedding model's gets no
search index).
"""
from backend.models import User


def references_on_for_new_accounts(config=None):
    """Whether a new account starts with External references on."""
    if config is None:
        from flask import current_app
        config = current_app.config
    return bool(config.get("EXTERNAL_REFERENCES_DEFAULT_ON"))


def person_account(**columns):
    """A new ``User`` for a person, with *columns* as given, not yet added
    to the session. With EXTERNAL_REFERENCES_DEFAULT_ON on, External
    references start on; off, nothing is added to *columns*. Needs an app
    context (every caller has one)."""
    user = User(**columns)
    if references_on_for_new_accounts():
        user.external_content_enabled = True
    return user
