"""With "External references" off (Account page), a token saves nothing.

- The clipper's routes (/clip, /clip/status) answer a request made with a
  token 403, code ``external_references_off`` and the sentence the
  extension shows, and store nothing. Turned on, the same token works.
- The check sits in ``token_or_login_required``, so it covers every token
  scope: the iPhone share sheet's (``reference:save``, A.171) too.
- A request made with the session is not checked there: the session
  answers as before with the switch off.
- Default AI usage plays no part in it: an account set to None with
  External references on saves with its token as before, and its AI
  setting is not changed.
"""
from flask import g

from backend.tests.test_external_content import (  # noqa: F401
    app, client, _mint, _no_session,
)
from backend.extensions import db
from backend.models import ApiToken, ExternalItem, User
from backend.utils import api_tokens
from backend.utils.magic_link import hash_token

URL = "https://example.com/an-article"
SENTENCE = ("External references are switched off in your Loore account. "
            "Turn them on in Account to save pages.")


def _token(client):
    """A clipper token of the fixture account (approved: the token path
    refuses an account that is not)."""
    user = User.query.first()
    user.approved = True
    db.session.commit()
    return _mint(client)["token"]


def _set_references(on):
    User.query.first().external_content_enabled = on
    db.session.commit()


def _clip(app, token, url=URL):
    return _no_session(app, "post", "/api/external/clip",
                       headers={"Authorization": f"Bearer {token}"},
                       json={"url": url, "content": "the page's text"})


def _status(app, token):
    return _no_session(app, "get", "/api/external/clip/status",
                       headers={"Authorization": f"Bearer {token}"})


def test_the_sentence_is_the_one_the_extension_shows():
    assert api_tokens.REFERENCES_OFF_MESSAGE == SENTENCE
    assert api_tokens.REFERENCES_OFF_CODE == "external_references_off"


def test_a_clip_with_a_token_is_refused_and_nothing_is_stored(app, client):
    token = _token(client)
    _set_references(False)
    res = _clip(app, token)
    assert res.status_code == 403
    assert res.get_json() == {"code": "external_references_off",
                              "error": SENTENCE}
    assert ExternalItem.query.count() == 0


def test_a_page_saved_before_is_not_replaced_either(app, client):
    token = _token(client)
    assert _clip(app, token).status_code == 201
    _set_references(False)
    res = _no_session(app, "post", "/api/external/clip",
                      headers={"Authorization": f"Bearer {token}"},
                      json={"url": URL, "content": "the page's text, longer"})
    assert res.status_code == 403
    item = ExternalItem.query.one()
    assert item.get_content() == "the page's text"


def test_the_connection_check_says_the_same(app, client):
    token = _token(client)
    _set_references(False)
    res = _status(app, token)
    assert res.status_code == 403
    assert res.get_json()["code"] == "external_references_off"
    assert res.get_json()["error"] == SENTENCE
    assert "username" not in res.get_json()


def test_turned_on_again_the_same_token_works(app, client):
    token = _token(client)
    _set_references(False)
    assert _clip(app, token).status_code == 403
    _set_references(True)
    assert _clip(app, token).status_code == 201
    assert _status(app, token).get_json()["username"] == "tester"
    assert ExternalItem.query.count() == 1


def test_the_token_is_kept_while_the_switch_is_off(app, client):
    """Off refuses the requests; it does not revoke the token."""
    token = _token(client)
    _set_references(False)
    _clip(app, token)
    row = ApiToken.query.filter_by(token_hash=hash_token(token)).one()
    assert row.revoked_at is None


def test_a_request_with_the_session_is_not_checked(app, client):
    _set_references(False)
    res = client.post("/api/external/clip",
                      json={"url": URL, "content": "saved in Loore itself"})
    assert res.status_code == 201
    assert client.get("/api/external/clip/status").status_code == 200
    assert ExternalItem.query.count() == 1


def test_what_was_saved_stays_readable_on_the_references_page(app, client):
    token = _token(client)
    assert _clip(app, token).status_code == 201
    _set_references(False)
    listed = client.get("/api/external/items?sort=saved").get_json()
    assert [i["url"] for i in listed["items"]] == [URL]
    item_id = listed["items"][0]["id"]
    one = client.get(f"/api/external/items/{item_id}")
    assert one.status_code == 200
    assert one.get_json()["content"] == "the page's text"


def test_a_bad_token_is_still_401_with_the_switch_off(app, client):
    _set_references(False)
    res = _no_session(app, "post", "/api/external/clip",
                      headers={"Authorization": "Bearer loore_not-a-token"},
                      json={"url": URL, "content": "x"})
    assert res.status_code == 401


def test_every_scope_gets_the_check(app):
    """Every scope goes through the same decorator and gets the same
    answer: the iPhone share sheet's (reference:save, A.171) too. (The
    decorator takes only the scopes api_tokens.KNOWN_SCOPES names.)"""
    user = User.query.first()
    user.approved = True
    db.session.commit()
    plaintext, _row = api_tokens.issue_share_token(user)
    ran = []

    @api_tokens.token_or_login_required(api_tokens.SCOPE_SAVE_REFERENCE)
    def save():
        ran.append(g.api_user.id)
        return "saved", 201

    headers = {"Authorization": f"Bearer {plaintext}"}
    _set_references(False)
    with app.test_request_context(headers=headers):
        body, status = save()
    assert status == 403
    assert body.get_json()["code"] == "external_references_off"
    assert ran == []
    _set_references(True)
    with app.test_request_context(headers=headers):
        assert save() == ("saved", 201)
    assert ran == [user.id]


def test_the_share_sheet_token_saves_nothing_with_the_switch_off(app):
    """The iPhone share sheet's token (A.171) on both routes it may call:
    with External references off, 403 with the sentence, nothing stored
    and the token kept (the share sheet shows the sentence). A route that
    does not take the token still answers it as no sign-in. On again, the
    same token saves."""
    user = User.query.first()
    user.approved = True
    db.session.commit()
    plaintext, row = api_tokens.issue_share_token(user)
    headers = {"Authorization": f"Bearer {plaintext}"}
    _set_references(False)
    res = _no_session(app, "post", "/api/external/clip", headers=headers,
                      json={"url": URL, "content": "the page's text"})
    assert res.status_code == 403
    assert res.get_json() == {"code": "external_references_off",
                              "error": SENTENCE}
    res = _no_session(app, "post", "/api/external/save-link",
                      headers=headers, json={"url": URL})
    assert res.status_code == 403
    assert res.get_json()["code"] == "external_references_off"
    assert ExternalItem.query.count() == 0
    assert db.session.get(ApiToken, row.id).revoked_at is None
    res = _no_session(app, "get", "/api/external/clip/status",
                      headers=headers)
    assert res.status_code == 401
    _set_references(True)
    res = _no_session(app, "post", "/api/external/clip", headers=headers,
                      json={"url": URL, "content": "the page's text"})
    assert res.status_code == 201
    assert ExternalItem.query.count() == 1


def test_default_ai_usage_none_changes_nothing_here(app, client):
    """Saving is not a model call: an account set to None with External
    references on saves with its token as before; off, it is refused like
    any other. Its AI setting is never changed."""
    token = _token(client)
    user = User.query.first()
    user.default_ai_usage = "none"
    db.session.commit()
    assert _clip(app, token).status_code == 201
    _set_references(False)
    assert _clip(app, token, URL + "/2").status_code == 403
    assert User.query.first().default_ai_usage == "none"
