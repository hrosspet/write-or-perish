"""The preview cards of one letter (first letters, dark behind COHORT_V1:
every route here answers 404 while it is off). Registered under
/api/invitation beside routes/cohort.invitation_bp.

The cards live on the server (utils/letter_assets) and cover every
letter, so a caller gets only the cards of the links and notes in the
parts of this letter they may read (utils/cohort.letter_texts_for): the
opening and the part for the person while the letter is served at its
link, and the private part too for the account that accepted it. A
picture is served only through its letter's URL, and only when one of
those cards names it. An unknown code answers 404 as everywhere else.
"""
from flask import Blueprint, current_app, jsonify, send_file
from flask_login import current_user

from backend.utils import cohort as ch
from backend.utils import letter_assets as la

letter_cards_bp = Blueprint("letter_cards_bp", __name__)

# How long a browser keeps a preview picture before it asks again
# (private: a picture of the private part needs the session).
PICTURE_MAX_AGE_SECONDS = 3600


def _not_found():
    return jsonify({"error": ch.NOT_FOUND}), 404


@letter_cards_bp.before_request
def _gate():
    if not ch.cohort_enabled():
        return _not_found()
    return None


def _cards(inv, picture_url=None):
    user = current_user if current_user.is_authenticated else None
    return la.cards_for(la.preview_table(current_app.config),
                        ch.letter_texts_for(inv, user), picture_url)


@letter_cards_bp.route("/<code>/previews", methods=["GET"])
def letter_previews(code):
    """The cards of this letter's links and notes that the caller may
    see: {"links", "notes"}, pictures as URLs under this letter."""
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _not_found()
    base = f"/api/invitation/{inv.code}/assets/"
    response = jsonify(_cards(inv, lambda name: base + name))
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "private, no-store"
    return response, 200


@letter_cards_bp.route("/<code>/assets/<name>", methods=["GET"])
def letter_picture(code, name):
    """A picture one of this letter's cards (that the caller may see)
    names, from LETTER_ASSETS_DIR; anything else is 404."""
    inv = ch.invitation_by_code(code)
    if inv is None or name not in la.picture_names(_cards(inv)):
        return _not_found()
    path = la.picture_path(current_app.config, name)
    if path is None:
        return _not_found()
    response = send_file(path, max_age=PICTURE_MAX_AGE_SECONDS,
                         conditional=True)
    response.cache_control.public = False
    response.cache_control.private = True
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response
