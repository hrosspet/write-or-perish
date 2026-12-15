"""`flask external-references-on`: External references on for the accounts
that exist, once (backend/utils/external_references_on.py).

Peter, 2026-12-11: "I want to turn it on for existing accounts as well".

- The dry run prints counts by group and changes nothing.
- --apply switches the accounts on; a second run switches on nothing more.
- Left off: an account whose person turned the switch off (a choice on
  record, a clipper token or Connect code), and AI and system accounts.
- AI usage None and an account kept to one provider other than the
  embedding model's are switched on, and still nothing of theirs goes
  where it did not go before: the search sweep's candidates and the
  nightly digest are the gates that decide, as for an account whose
  owner turned the switch on.
- Prepared accounts nobody used are switched on with the others (Peter,
  2026-12-11), counted apart.
- Nothing is decrypted and no text is printed.

Reuses the digest tests' app (test_external_digest_nightly.py) and the
search sweep's candidate query as test_semantic_search.py imports it.
No model, embedding or batch call is made.
"""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_external_digest_nightly import (  # noqa: F401
    _app, _digest, _mk_digest, _mk_item, _tz_at_hour, app,
)
from backend.tests.test_semantic_search import _candidate_external_items
from backend.extensions import db as _db
from backend.models import (
    ApiToken, ClipperConnectCode, ExternalItemEmbedding, User,
)
from backend.references_cli import external_references_on_command
from backend.utils import external_references_on as refs_on

NOW = datetime.utcnow()


def _user(name, **kw):
    kw.setdefault("last_seen_at", NOW)      # used: not paused, not unused
    kw.setdefault("timezone", _tz_at_hour(_digest.NIGHTLY_DIGEST_LOCAL_HOUR))
    u = User(username=name, **kw)
    _db.session.add(u)
    _db.session.commit()
    return u


def _invoke(*args):
    result = _app.test_cli_runner().invoke(external_references_on_command,
                                           list(args))
    assert result.exit_code == 0, result.output
    return result.output


def _on(uid):
    _db.session.expire_all()
    return _db.session.get(User, uid).external_content_enabled


def _world():
    """Accounts with the switch off, one of each kind, most with a saved
    reference; the fixture's "tester" has it on already. Their ids by
    kind (the command detaches the rows it read)."""
    w = {
        "other": _user("zq_reader"),
        "none": _user("zq_quiet", default_ai_usage="none"),
        "kept": _user("zq_kept", profile_both_providers=False,
                      profile_both_providers_answered_at=NOW),
        "unused": _user("zq_bird", last_seen_at=None, twitter_id="77",
                        prefilled_handle="zq_bird"),
        "chose_off": _user("zq_chose", external_content_set_at=NOW),
        "clipper": _user("zq_clipped"),
        "connect": _user("zq_connected"),
        "ai": _user("zq_claude", twitter_id="llm-claude-x"),
    }
    for i, key in enumerate(("other", "none", "kept", "chose_off",
                             "clipper", "connect")):
        _mk_item(w[key].id, f"ref-{i}")
    _db.session.add(ApiToken(user_id=w["clipper"].id, name="Chrome clipper",
                             token_hash="h1", prefix="p1",
                             revoked_at=NOW))
    _db.session.add(ClipperConnectCode(
        user_id=w["connect"].id, code_hash="c1", challenge="x" * 43,
        expires_at=NOW + timedelta(minutes=2)))
    _db.session.commit()
    return {key: u.id for key, u in w.items()}


def test_the_dry_run_counts_and_changes_nothing(app):  # noqa: F811
    w = _world()
    names = [u.username for u in User.query.filter(
        User.username.like("zq_%"))]
    before = {u.id: (u.external_content_enabled, u.external_content_set_at)
              for u in User.query.all()}
    out = _invoke()
    _db.session.expire_all()
    assert {u.id: (u.external_content_enabled, u.external_content_set_at)
            for u in User.query.all()} == before
    assert "Accounts with External references off: 8" in out
    assert "Would switch on: 4 (run with --apply" in out
    for group, line in (
            ("ai_none", "accounts 1, saved references 1, of them new to the "
                        "search index 0"),
            ("kept_from_index", "accounts 1, saved references 1, of them "
                                "new to the search index 0"),
            ("unused", "accounts 1, saved references 0, of them new to the "
                       "search index 0"),
            ("other", "accounts 1, saved references 1, of them new to the "
                      "search index 1")):
        assert f"{refs_on.GROUP_LABELS[group]}: {line}" in out, out
    assert "turned off by the person (a choice on record, or a clipper " \
           "token made while it was on): 3" in out
    assert "AI and system accounts: 1" in out
    assert "embedding model: 1\n" in out
    # The digest: "reader" and the account kept to Anthropic (its digest
    # runs on its own provider); not the account set to None.
    assert "4 o'clock): 2, holding 2 saved references" in out
    assert "EXTERNAL_REFERENCES_DEFAULT_ON is off" in out
    # Counts only: no username, no text.
    for name in names:
        assert name not in out
    assert "something worth returning to" not in out


def test_apply_switches_them_on_and_a_second_run_changes_nothing(
        app):  # noqa: F811
    w = _world()
    out = _invoke("--apply", "--batch-size", "2")
    assert "Switched on: 4" in out
    for key in ("other", "none", "kept", "unused"):
        assert _on(w[key]) is True, key
    for key in ("chose_off", "clipper", "connect", "ai"):
        assert _on(w[key]) is False, key
    # Nothing records a choice of the person's.
    assert _db.session.get(User, w["other"]).external_content_set_at \
        is None
    again = _invoke("--apply")
    assert "Switched on: 0" in again
    assert "Accounts with External references off: 4" in again


def test_a_choice_made_after_the_run_is_kept_by_a_second_run(
        app):  # noqa: F811
    """A person who turns the switch off after the run has it on record
    (the Account switch writes the time), so a later run leaves it."""
    w = _world()
    _invoke("--apply")
    user = _db.session.get(User, w["other"])
    user.external_content_enabled = False
    user.external_content_set_at = datetime.utcnow()
    _db.session.commit()
    assert "Switched on: 0" in _invoke("--apply")
    assert _on(w["other"]) is False


def test_the_update_checks_again_for_a_choice_made_during_the_run(
        app, monkeypatch):  # noqa: F811
    """A choice that lands between the read and the UPDATE wins."""
    w = _world()
    real = refs_on._switch_on

    def meanwhile(ids):
        u = _db.session.get(User, w["other"])
        u.external_content_set_at = datetime.utcnow()
        _db.session.flush()
        return real(ids)
    monkeypatch.setattr(refs_on, "_switch_on", meanwhile)
    out = _invoke("--apply")
    assert "Switched on: 3" in out
    assert "1 accounts changed while the command ran" in out
    assert _on(w["other"]) is False


def test_none_and_kept_accounts_are_on_and_still_send_nothing(
        app):  # noqa: F811
    """The sweep's own gates decide: AI usage None gets no search index
    and no digest; kept to one provider other than the embedding model's
    gets no search index, and its digest runs on its own provider."""
    w = _world()
    _invoke("--apply")
    assert _on(w["none"]) and _on(w["kept"]) and _on(w["other"])
    candidates = {item.user_id for item, _ in _candidate_external_items(50)}
    assert w["other"] in candidates
    assert w["none"] not in candidates
    assert w["kept"] not in candidates
    due = {u.id for u in _digest._due_accounts(datetime.utcnow())}
    assert w["none"] not in due
    assert w["kept"] in due and w["other"] in due
    kept = _db.session.get(User, w["kept"])
    assert _digest._digest_model_id(kept) == \
        _app.config["DIGEST_MODEL_ANTHROPIC"]


def test_a_prepared_account_nobody_used_has_nothing_to_send(
        app):  # noqa: F811
    """Switched on with the others (Peter, 2026-12-11). With no saved
    reference it has nothing for the sweep, and nobody signed in, so the
    digest is paused for it (#647) even once it has one."""
    w = _world()
    _invoke("--apply")
    assert _on(w["unused"]) is True
    assert w["unused"] not in {
        item.user_id for item, _ in _candidate_external_items(50)}
    _mk_item(w["unused"], "later")
    assert w["unused"] not in {
        u.id for u in _digest._due_accounts(datetime.utcnow())}


def test_references_with_a_vector_and_a_current_digest_add_no_work(
        app):  # noqa: F811
    """Indexed before (production indexed and digested every account's
    references until A.177): nothing new for the sweep or the digest."""
    w = _world()
    item = _db.session.get(User, w["other"]).external_items[0]
    _db.session.add(ExternalItemEmbedding(
        item_id=item.id, user_id=w["other"], model="m",
        content_hash="h", vector=b"\x00" * 4))
    _db.session.commit()
    _mk_digest(w["other"])
    _mk_digest(w["kept"])
    out = _invoke()
    assert "embedding model: 0\n" in out
    assert "4 o'clock): 0, holding 0" in out


@pytest.mark.parametrize("on", [False, True])
def test_the_note_on_the_setting(app, on):  # noqa: F811
    _app.config["EXTERNAL_REFERENCES_DEFAULT_ON"] = on
    try:
        out = _invoke()
    finally:
        _app.config.pop("EXTERNAL_REFERENCES_DEFAULT_ON", None)
    assert ("EXTERNAL_REFERENCES_DEFAULT_ON is off" in out) is (not on)
