"""Connect the Chrome clipper with one press (A.175).

The signed-in person presses Connect on /clipper/connect: the page gets a
one-time code bound to the extension's challenge (POST
/api/external/clipper/connect), and the extension trades the code and
its verifier for an ordinary clipper token (POST
/api/external/clipper/exchange). Covered here:

- the whole way, and that the token is an ordinary one: scope
  external:write, listed and revocable on the Import page under the name
  "Chrome clipper, connected <date>", working on the clip routes;
- External references: refused while off unless the press says to turn
  them on; an account whose AI setting is None connects the same way and
  nothing else of it changes;
- every refusal of the exchange: a wrong verifier (and the code is spent
  by it), a code used twice, an expired code, an unknown or malformed
  code, a GET with the code in the address, an account that is not let
  in, deleted, or whose switch was turned off meanwhile, a session
  without a code, too many tokens;
- connecting again replaces the extension's earlier token only when
  Connect made it, never a token made on the Import page and pasted;
- the limits per account and per client (the exchange checks the
  request's format before counting a try);
- only the code's hash is stored, and answers holding a code or a token
  are not cached.
"""
import base64
import hashlib
import json
from datetime import datetime, timedelta

import pytest

from backend.tests.test_external_content import (  # noqa: F401
    app, client, _no_session,
)
from backend.extensions import db
from backend.models import ApiToken, ClipperConnectCode, User
from backend.routes import external
from backend.utils import clipper_connect as connect

# RFC 7636, appendix B.
RFC_VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
RFC_CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"

CONNECT = "/api/external/clipper/connect"
EXCHANGE = "/api/external/clipper/exchange"


def _verifier(n=0):
    return base64.urlsafe_b64encode(
        hashlib.sha256(f"verifier-{n}".encode()).digest()
    ).rstrip(b"=").decode()


def _approve(**more):
    user = User.query.first()
    user.approved = True
    for k, v in more.items():
        setattr(user, k, v)
    db.session.commit()
    return user


def _code(client, verifier=RFC_VERIFIER, **body):
    res = client.post(CONNECT, json={
        "challenge": connect.challenge_of(verifier), **body})
    assert res.status_code == 201, res.get_json()
    return res.get_json()["code"]


def _exchange(app, code, verifier=RFC_VERIFIER, **more):
    return _no_session(app, "post", EXCHANGE,
                       json={"code": code, "verifier": verifier, **more})


def _tokens():
    return ApiToken.query.filter_by(revoked_at=None).all()


# ── The whole way ────────────────────────────────────────────────────────

def test_the_challenge_is_rfc_7636_s256():
    assert connect.challenge_of(RFC_VERIFIER) == RFC_CHALLENGE
    assert connect.valid_challenge(RFC_CHALLENGE)


def test_connect_then_exchange_gives_an_ordinary_clipper_token(app, client):
    _approve()
    res = client.post(CONNECT, json={"challenge": RFC_CHALLENGE})
    assert res.status_code == 201
    assert res.headers["Cache-Control"] == "no-store"
    body = res.get_json()
    assert body["expires_in"] == connect.CODE_SECONDS == 120
    code = body["code"]

    got = _exchange(app, code)
    assert got.status_code == 201, got.get_json()
    assert got.headers["Cache-Control"] == "no-store"
    data = got.get_json()
    assert data["username"] == "tester"
    assert data["token"].startswith("loore_")
    today = datetime.utcnow()
    assert data["name"] == (f"Chrome clipper, connected {today:%b} {today.day}, "
                            f"{today.year}")

    row = ApiToken.query.one()
    assert row.scope == "external:write" and row.name == data["name"]
    assert data["token"] not in row.token_hash
    assert row.made_by_connect is True
    # Listed where tokens are listed today, and revocable there.
    listed = client.get("/api/external/tokens").get_json()["tokens"]
    assert [t["name"] for t in listed] == [data["name"]]
    # It works on the clip routes like a token made on the Import page.
    headers = {"Authorization": f"Bearer {data['token']}"}
    status = _no_session(app, "get", "/api/external/clip/status",
                         headers=headers)
    assert status.status_code == 200
    assert status.get_json()["token_name"] == data["name"]
    assert client.delete(f"/api/external/tokens/{row.id}").status_code == 200
    again = _no_session(app, "get", "/api/external/clip/status",
                        headers=headers)
    assert again.status_code == 401


def test_only_the_codes_hash_is_stored(app, client):
    _approve()
    code = _code(client)
    row = ClipperConnectCode.query.one()
    assert row.code_hash == hashlib.sha256(code.encode()).hexdigest()
    assert code not in (row.code_hash, row.challenge)
    assert row.challenge == RFC_CHALLENGE
    assert row.used_at is None
    assert row.expires_at - row.created_at == timedelta(seconds=120)


def test_expired_codes_are_deleted_when_a_new_one_is_made(app, client):
    _approve()
    _code(client)
    ClipperConnectCode.query.update(
        {ClipperConnectCode.expires_at: datetime.utcnow() - timedelta(1)})
    db.session.commit()
    _code(client, _verifier(1))
    assert ClipperConnectCode.query.count() == 1


# ── External references and the AI setting ───────────────────────────────

def test_switch_off_is_refused_unless_the_press_turns_it_on(app, client):
    user = _approve(external_content_enabled=False)
    for body in ({}, {"turn_on_external_references": False},
                 {"turn_on_external_references": "true"},
                 {"turn_on_external_references": 1}):
        res = client.post(CONNECT, json={"challenge": RFC_CHALLENGE, **body})
        assert res.status_code == 403, body
        assert res.get_json()["code"] == "external_references_off"
    db.session.refresh(user)
    assert user.external_content_enabled is False
    assert user.external_content_set_at is None
    assert ClipperConnectCode.query.count() == 0

    code = _code(client, turn_on_external_references=True)
    db.session.refresh(user)
    assert user.external_content_enabled is True
    # The person's own choice, on record (`flask external-references-on`
    # never overrides one).
    assert user.external_content_set_at is not None
    assert _exchange(app, code).status_code == 201


def test_ai_setting_none_connects_and_nothing_else_changes(app, client):
    user = _approve(external_content_enabled=False, default_ai_usage="none")
    before = {c.name: getattr(user, c.name) for c in User.__table__.columns}
    code = _code(client, turn_on_external_references=True)
    assert _exchange(app, code).status_code == 201
    db.session.refresh(user)
    after = {c.name: getattr(user, c.name) for c in User.__table__.columns}
    changed = {k for k in before if before[k] != after[k]}
    assert changed <= {"external_content_enabled", "external_content_set_at",
                       "last_seen_at"}
    assert user.external_content_enabled is True
    assert user.default_ai_usage == "none"


# ── The exchange's refusals ──────────────────────────────────────────────

def _refused(res, code="invalid_code", status=400):
    assert res.status_code == status, res.get_json()
    assert res.get_json()["code"] == code
    assert "token" not in res.get_json()
    assert res.headers.get("Cache-Control") == "no-store"


def test_a_wrong_verifier_is_refused_and_spends_the_code(app, client):
    _approve()
    code = _code(client)
    _refused(_exchange(app, code, verifier=_verifier(2)))
    # The right verifier is too late now: the first try spent the code.
    _refused(_exchange(app, code))
    assert _tokens() == []


def test_a_code_works_once(app, client):
    _approve()
    code = _code(client)
    assert _exchange(app, code).status_code == 201
    _refused(_exchange(app, code))
    assert len(_tokens()) == 1


def test_an_expired_code_is_refused(app, client):
    _approve()
    code = _code(client)
    ClipperConnectCode.query.update(
        {ClipperConnectCode.expires_at:
         datetime.utcnow() - timedelta(seconds=1)})
    db.session.commit()
    _refused(_exchange(app, code))
    assert _tokens() == []


@pytest.mark.parametrize("body", [
    {}, {"code": "x" * 43, "verifier": RFC_VERIFIER},
    {"code": None, "verifier": RFC_VERIFIER},
    {"code": "short", "verifier": RFC_VERIFIER},
    {"code": "a" * 42 + "!", "verifier": RFC_VERIFIER},
])
def test_unknown_or_malformed_codes_are_refused(app, client, body):
    _approve()
    _code(client)
    _refused(_no_session(app, "post", EXCHANGE, json=body))
    assert _tokens() == []


@pytest.mark.parametrize("verifier", [None, "", "short", "a" * 129,
                                      "a" * 42 + " ", RFC_CHALLENGE + "=="])
def test_malformed_verifiers_are_refused(app, client, verifier):
    _approve()
    code = _code(client)
    _refused(_exchange(app, code, verifier=verifier))
    assert _tokens() == []


def test_the_code_is_never_taken_from_an_address(app, client):
    _approve()
    code = _code(client)
    res = _no_session(app, "get",
                      f"{EXCHANGE}?code={code}&verifier={RFC_VERIFIER}")
    assert res.status_code == 405
    res = _no_session(app, "post",
                      f"{EXCHANGE}?code={code}&verifier={RFC_VERIFIER}")
    _refused(res)
    assert _tokens() == []


def test_a_session_alone_gets_no_token(app, client):
    _approve()
    _refused(client.post(EXCHANGE, json={}))
    assert _tokens() == []


def test_a_code_of_an_account_not_approved_is_refused(app, client):
    user = _approve()
    code = _code(client)
    user.approved = False
    db.session.commit()
    _refused(_exchange(app, code))
    assert _tokens() == []


def test_a_code_of_a_deleted_account_is_refused(app, client):
    user = _approve()
    code = _code(client)
    user.deleted_at = datetime.utcnow()
    db.session.commit()
    _refused(_exchange(app, code))
    assert _tokens() == []


def test_switch_turned_off_meanwhile_is_refused(app, client):
    user = _approve()
    code = _code(client)
    user.external_content_enabled = False
    db.session.commit()
    _refused(_exchange(app, code), "external_references_off", 403)
    assert _tokens() == []


def test_an_account_not_let_in_gets_the_gates_answer(app, client,
                                                     monkeypatch):
    from flask import jsonify
    from backend.utils import subscriptions
    _approve()
    code = _code(client)
    monkeypatch.setattr(
        subscriptions, "refuse_not_let_in",
        lambda user: (jsonify({"error": "no_subscription"}), 402))
    res = _exchange(app, code)
    assert res.status_code == 402
    assert _tokens() == []


def test_connect_needs_a_signed_in_person_and_a_challenge(app, client):
    _approve()
    res = _no_session(app, "post", CONNECT, json={"challenge": RFC_CHALLENGE})
    assert res.status_code == 401
    for bad in (None, "", "short", RFC_CHALLENGE + "x", "a" * 42 + "=",
                {"x": 1}):
        res = client.post(CONNECT, json={"challenge": bad})
        assert res.status_code == 400, bad
        assert res.get_json()["code"] == "bad_challenge"
    assert ClipperConnectCode.query.count() == 0


# ── Tokens: the cap, and connecting again ────────────────────────────────

def _fill_tokens(client, n):
    return [client.post("/api/external/tokens", json={}).get_json()["token"]
            for _ in range(n)]


def test_too_many_tokens_is_refused_before_a_code(app, client):
    _approve()
    _fill_tokens(client, external.MAX_TOKENS_PER_USER)
    res = client.post(CONNECT, json={"challenge": RFC_CHALLENGE})
    assert res.status_code == 400
    assert res.get_json()["code"] == "too_many_tokens"
    assert ClipperConnectCode.query.count() == 0


def test_the_share_sheets_tokens_do_not_count_towards_the_cap(app, client):
    """The cap counts clipper tokens only, as the token card's does: the
    iPhone share sheet's tokens (A.171) have their own."""
    from backend.utils.api_tokens import MAX_SHARE_TOKENS, issue_share_token
    _approve()
    for _ in range(MAX_SHARE_TOKENS):
        issue_share_token(User.query.first())
    _fill_tokens(client, external.MAX_TOKENS_PER_USER - 1)
    res = _exchange(app, _code(client))
    assert res.status_code == 201, res.get_json()
    # Now ten clipper tokens: the cap applies.
    res = client.post(CONNECT, json={"challenge": RFC_CHALLENGE})
    assert res.status_code == 400
    assert res.get_json()["code"] == "too_many_tokens"


def test_connecting_again_replaces_the_extensions_own_token(app, client):
    _approve()
    first = _exchange(app, _code(client)).get_json()["token"]
    second = _exchange(app, _code(client, _verifier(3)), _verifier(3),
                       replaces=first).get_json()["token"]
    active = _tokens()
    assert len(active) == 1
    headers = {"Authorization": f"Bearer {first}"}
    assert _no_session(app, "get", "/api/external/clip/status",
                       headers=headers).status_code == 401
    headers = {"Authorization": f"Bearer {second}"}
    assert _no_session(app, "get", "/api/external/clip/status",
                       headers=headers).status_code == 200


def test_a_token_made_on_the_import_page_is_never_replaced(app, client):
    _approve()
    pasted = client.post("/api/external/tokens", json={}).get_json()["token"]
    assert ApiToken.query.one().made_by_connect is False
    res = _exchange(app, _code(client), replaces=pasted)
    assert res.status_code == 201, res.get_json()
    assert len(_tokens()) == 2
    headers = {"Authorization": f"Bearer {pasted}"}
    assert _no_session(app, "get", "/api/external/clip/status",
                       headers=headers).status_code == 200


def test_replacing_works_at_the_cap(app, client):
    _approve()
    old = _fill_tokens(client, external.MAX_TOKENS_PER_USER - 1)
    first = _exchange(app, _code(client)).get_json()["token"]
    # At the cap: connect refuses a new code, so make one by hand.
    code = connect.issue_code(User.query.first(),
                              connect.challenge_of(_verifier(4)))
    db.session.commit()
    res = _exchange(app, code, _verifier(4), replaces=first)
    assert res.status_code == 201, res.get_json()
    assert len(_tokens()) == external.MAX_TOKENS_PER_USER
    assert len(old) == external.MAX_TOKENS_PER_USER - 1


def test_another_accounts_token_is_not_replaced(app, client):
    from backend.utils.api_tokens import generate_api_token
    from backend.utils.magic_link import hash_token
    _approve()
    other = User(username="other", approved=True,
                 external_content_enabled=True)
    db.session.add(other)
    db.session.commit()
    plain, prefix = generate_api_token()
    # Made by Connect too: only the account tells it apart.
    db.session.add(ApiToken(user_id=other.id, name="theirs", prefix=prefix,
                            token_hash=hash_token(plain),
                            scope="external:write", made_by_connect=True))
    db.session.commit()
    res = _exchange(app, _code(client), replaces=plain)
    assert res.status_code == 201
    theirs = ApiToken.query.filter_by(user_id=other.id).one()
    assert theirs.revoked_at is None


# ── Limits ───────────────────────────────────────────────────────────────

def test_codes_per_account_are_limited(app, client):
    _approve()
    most = connect.CONNECT_LIMITS[0][1]
    assert connect.CONNECT_LIMITS == ((3600, 10),)
    for n in range(most):
        _code(client, _verifier(n))
    res = client.post(CONNECT, json={"challenge": RFC_CHALLENGE})
    assert res.status_code == 429
    assert res.get_json()["code"] == "too_many_connects"


def test_exchanges_per_client_are_limited(app, client):
    _approve()
    assert connect.EXCHANGE_LIMITS == ((15 * 60, 60), (24 * 3600, 200))
    code = _code(client)
    # Well-formed tries with codes that do not exist.
    for n in range(connect.EXCHANGE_LIMITS[0][1]):
        _refused(_exchange(app, _verifier(100 + n)))
    res = _exchange(app, code)
    assert res.status_code == 429
    assert res.get_json()["code"] == "too_many_tries"
    assert _tokens() == []


def test_only_well_formed_tries_count_against_the_limit(app, client):
    """The exchange checks the request's format before counting a try."""
    _approve()
    most = connect.EXCHANGE_LIMITS[0][1]
    good = {"code": "c" * 43, "verifier": RFC_VERIFIER}
    for _ in range(most + 5):
        _refused(_no_session(app, "post", EXCHANGE, data=json.dumps(good),
                             content_type="text/plain"))
        _refused(_no_session(app, "post", EXCHANGE, data=good))
        _refused(_no_session(app, "post", EXCHANGE, json={}))
        _refused(_no_session(app, "post", EXCHANGE,
                             json={"code": "short", "verifier": RFC_VERIFIER}))
        _refused(_no_session(app, "post", EXCHANGE, json=["not", "an", "object"]))
    res = _exchange(app, _code(client))
    assert res.status_code == 201, res.get_json()
