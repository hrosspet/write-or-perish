"""New accounts start with "External references" on while
EXTERNAL_REFERENCES_DEFAULT_ON is on (utils/new_accounts.person_account).

Peter, 2026-12-11: "I want everyone to be able to save references and make
them searchable". The setting is off by default and goes on with the
Beta's legal pages.

- Off: every way an account is made gives it the switch off, as before,
  and the helper adds nothing to the new row.
- On: every way an account is made for a person gives it the switch on:
  sign-up with X and by email link, an email sign-up through an
  invitation, the admin's whitelist, a pre-fill bundle's load and
  scripts/load_user.py. A system account keeps the column's default.
- Neither records a choice of the person's (``external_content_set_at``).
- Every place in the backend that calls ``User(...)`` is listed here,
  as a person's account made through the helper or as an account that is
  not a person's, so a new place has to choose.

The real app (create_app) of test_let_in_without_approval.py: sqlite in
memory, celery stubbed, no model, Stripe or X call.
"""
import ast
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from backend.tests.test_let_in_without_approval import (  # noqa: F401
    _admin, _resolved, real_app,
)
from backend.extensions import db as _db
from backend.models import Invite, Referral, User

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(params=[False, True], ids=["setting off", "setting on"])
def setting(request, real_app):  # noqa: F811
    real_app.config["EXTERNAL_REFERENCES_DEFAULT_ON"] = request.param
    return request.param


def _made(user, setting):
    _db.session.expire_all()
    user = _db.session.get(User, user.id)
    assert user.external_content_enabled is setting
    # Not the person's own choice: nothing is on record.
    assert user.external_content_set_at is None
    return user


# ── The setting ─────────────────────────────────────────────────────────

def test_the_setting_is_off_unless_the_environment_turns_it_on():
    if "EXTERNAL_REFERENCES_DEFAULT_ON" in os.environ:
        pytest.skip("the environment sets EXTERNAL_REFERENCES_DEFAULT_ON")
    from backend.config import Config
    assert Config.EXTERNAL_REFERENCES_DEFAULT_ON is False


def test_off_the_helper_adds_nothing_to_the_new_row(real_app):  # noqa: F811
    """Off: the row ``person_account`` makes holds exactly what
    ``User(...)`` would; on, External references besides."""
    from backend.utils.new_accounts import person_account
    columns = dict(username="same", email="same@example.com",
                   approved=False)

    def state(u):
        return {k: v for k, v in vars(u).items() if not k.startswith("_")}

    real_app.config["EXTERNAL_REFERENCES_DEFAULT_ON"] = False
    assert state(person_account(**columns)) == state(User(**columns))
    real_app.config["EXTERNAL_REFERENCES_DEFAULT_ON"] = True
    on = state(person_account(**columns))
    assert on == {**state(User(**columns)), "external_content_enabled": True}


# ── Every way an account is made ────────────────────────────────────────

def test_x_sign_up(real_app, setting):  # noqa: F811
    c = real_app.test_client()
    x = MagicMock()
    x.authorized = True
    x.get.return_value = MagicMock(
        ok=True, json=lambda: {"id": 9001, "screen_name": "newbird"})
    with patch("backend.routes.auth.twitter", x):
        assert c.get("/auth/login").status_code == 302
    _made(User.query.filter_by(twitter_id="9001").one(), setting)


def test_email_sign_up(real_app, setting):  # noqa: F811
    from backend.utils.sign_in_links import make_link_token
    c = real_app.test_client()
    token = make_link_token("fresh@example.com")
    assert c.get(f"/auth/magic-link/verify?token={token}").status_code == 302
    _made(User.query.filter_by(email="fresh@example.com").one(), setting)


def test_email_sign_up_through_an_invitation(real_app, setting):  # noqa: F811
    """An invitation signs up through the same sign-up: the switch as for
    any new account, and the invite is recorded as before."""
    from backend.utils.magic_link import generate_magic_link_token, hash_token
    from backend.utils.sign_in_links import record_link
    inviter = User(username="friendly", approved=True)
    _db.session.add(inviter)
    _db.session.commit()
    now = datetime.utcnow()
    invite = Invite(inviter_id=inviter.id, code="AbCdEfGh1234ijkl",
                    kind="email", target="invited@example.com",
                    month=now.strftime("%Y-%m"), created_at=now,
                    expires_at=now + timedelta(days=30), state="open")
    _db.session.add(invite)
    _db.session.commit()
    token = generate_magic_link_token("invited@example.com", None,
                                      invite=invite.code)
    record_link("invited@example.com", hash_token(token), 900, None)
    c = real_app.test_client()
    assert c.get(f"/auth/magic-link/verify?token={token}").status_code == 302
    friend = _made(User.query.filter_by(email="invited@example.com").one(),
                   setting)
    assert Referral.query.filter_by(friend_id=friend.id,
                                    inviter_id=inviter.id).count() == 1


def test_whitelist(real_app, setting, monkeypatch):  # noqa: F811
    """The admin's whitelist: the first letters and the cohort tools make
    their accounts through it too."""
    _resolved(monkeypatch)
    _admin_user, admin = _admin(real_app)
    r = admin.post("/api/admin/whitelist", json={"handle": "alice"})
    assert r.status_code == 201, r.get_json()
    _made(User.query.filter_by(username="alice").one(), setting)


def test_pre_fill_bundle_load(real_app, setting):  # noqa: F811
    from backend.utils.prefill_bundle_load import _new_account
    _made(_new_account("4242", "bundled"), setting)


def test_load_user_script(real_app, setting, tmp_path):  # noqa: F811
    sys.path.insert(0, str(BACKEND / "scripts"))
    try:
        import load_user
    finally:
        sys.path.remove(str(BACKEND / "scripts"))
    dump = tmp_path / "dump.jsonl"
    dump.write_text(json.dumps({
        "format": 2, "user": {"username": "dumped", "plan": "alpha"},
    }) + "\n", encoding="utf-8")
    load_user._run(str(dump), "loaded", merge=False, create_approved=False)
    _made(User.query.filter_by(username="loaded").one(), setting)


def test_a_system_account_keeps_the_columns_default(real_app):  # noqa: F811
    real_app.config["EXTERNAL_REFERENCES_DEFAULT_ON"] = True
    from backend.utils.system_accounts import get_poll_system_user
    assert get_poll_system_user().external_content_enabled is False


# ── The person's own choice is on record ────────────────────────────────

@pytest.mark.parametrize("value", [False, True])
def test_the_account_switch_records_the_persons_choice(
        real_app, value):  # noqa: F811
    """The Account switch (web and iPhone send the same request) records
    when the person set it; `flask external-references-on` leaves such
    an account as the person set it."""
    from backend.tests.test_let_in_without_approval import _client
    real_app.config["PAYMENTS_ENABLED"] = False
    real_app.config["EXTERNAL_REFERENCES_DEFAULT_ON"] = True
    u = User(username="chooser", approved=True,
             external_content_enabled=not value)
    _db.session.add(u)
    _db.session.commit()
    r = _client(real_app, u).put("/api/dashboard/user",
                                 json={"external_content_enabled": value})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    u = _db.session.get(User, u.id)
    assert u.external_content_enabled is value
    assert u.external_content_set_at is not None


def test_another_setting_records_nothing(real_app):  # noqa: F811
    from backend.tests.test_let_in_without_approval import _client
    real_app.config["PAYMENTS_ENABLED"] = False
    u = User(username="other_setting", approved=True)
    _db.session.add(u)
    _db.session.commit()
    r = _client(real_app, u).put("/api/dashboard/user",
                                 json={"craft_mode": True})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    assert _db.session.get(User, u.id).external_content_set_at is None


# ── Every place that calls User(...) ────────────────────────────────────

# Where an account is made for a person: through person_account.
PERSON_PATHS = {
    ("routes/auth.py", "_create_x_user"),
    ("routes/auth.py", "_finish_email_sign_in"),
    ("routes/admin.py", "whitelist_x_handle"),
    ("utils/prefill_bundle_load.py", "_new_account"),
    ("scripts/load_user.py", "_run"),
    # The review account (utils/review_account): External references are
    # turned on by the command whatever the switch says.
    ("review_account_cli.py", "create_command"),
}
# Where User(...) is called directly, and why it is not a person's account.
# (scripts/clone_node_to_staging.py also calls it, inside the import script
# it sends to the staging container as a string: it copies a production
# row as it is, with the row's own value of the switch.)
NOT_A_PERSON = {
    ("utils/new_accounts.py", "person_account"): "the helper itself",
    ("utils/first_reflection.py", "_model_account"):
        "the AI model's account a reply is written under",
    ("utils/llm_nodes.py", "create_llm_placeholder"):
        "the AI model's account a reply is written under",
    ("routes/import_data.py", "_conversation_author"):
        "the AI model's account an imported conversation names",
    ("utils/system_accounts.py", "_get_or_create_system_user"):
        "a system account (poll costs, erased users' costs)",
    ("utils/thread_of_two.py", "introductions_user"):
        "a system account (the openings of threads of two)",
    ("scripts/load_user.py", "_author_id"):
        "an author a dump names other than its owner (an AI model)",
    ("scripts/seed_staging_from_fixture.py", "_user_id"):
        "an author a staging fixture names (an AI model)",
}


def _calls(name):
    """{(path under backend/, enclosing function)} of every call to *name*
    outside the tests."""
    found = set()
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(BACKEND)
        if rel.parts[0] == "tests":
            continue
        stack = []

        class Visitor(ast.NodeVisitor):
            def visit_FunctionDef(self, node):
                stack.append(node.name)
                self.generic_visit(node)
                stack.pop()

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Call(self, node):
                func = node.func
                called = (func.id if isinstance(func, ast.Name) else
                          func.attr if isinstance(func, ast.Attribute)
                          else None)
                if called == name:
                    found.add((rel.as_posix(),
                               stack[-1] if stack else "<module>"))
                self.generic_visit(node)

        Visitor().visit(ast.parse(path.read_text(encoding="utf-8")))
    return found


def test_every_place_that_makes_an_account_is_listed():
    """A new place that calls User(...) fails here: make a person's
    account with utils/new_accounts.person_account (and add the place to
    PERSON_PATHS and a test above), or add it to NOT_A_PERSON with the
    reason it is not a person's."""
    assert _calls("User") == set(NOT_A_PERSON), (
        "User(...) is called in a place not listed in NOT_A_PERSON")
    assert _calls("person_account") == PERSON_PATHS
