"""The public pricing page's numbers (/pricing on the web; Peter,
2026-12-11: "only the public pricing page is needed and the link on the
dialog"; "set the pricing with your best guess for now so that I can
change it later").

One read-only route, GET /api/pricing, for everyone: signed out, signed
in with or without access, waiting for approval. It answers the same to
all of them (utils/subscriptions.public_prices): the levels' monthly
amounts from the server's settings, their currency, the free days and the
address to ask for a lower price; nothing about any account.

Beta-facing: while PAYMENTS_ENABLED is off the route answers exactly as
an address the app does not have (404), and the web page then goes where
an unknown address goes.
"""
from flask import Blueprint, abort, jsonify

from backend.utils.subscriptions import payments_enabled, public_prices

pricing_bp = Blueprint("pricing_bp", __name__)


@pricing_bp.route("", methods=["GET"])
def get_pricing():
    if not payments_enabled():
        abort(404)
    return jsonify(public_prices())
