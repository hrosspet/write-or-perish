"""The public pricing page's numbers (/pricing on the web; Peter,
2026-12-11: "only the public pricing page is needed and the link on the
dialog"; "set the pricing with your best guess for now so that I can
change it later").

One read-only route, GET /api/pricing, for everyone: signed out, signed
in with or without access, waiting for approval. It answers the same to
all of them (utils/subscriptions.public_prices): the levels' monthly
amounts from the server's settings, their currency, the free days and the
address to ask for a lower price; nothing about any account.

Beta-facing: while the Beta's rules are off (FREE_PERIODS_ENABLED and
PAYMENTS_ENABLED both off) the route answers exactly as an address the app
does not have (404), and the web page then goes where an unknown address
goes. With the rules on it answers whether a payment can be taken or not:
the prices are the server's settings, and nothing here reaches the payment
provider (``payments_open`` says whether one can be taken now).
"""
from flask import Blueprint, abort, jsonify

from backend.utils.subscriptions import beta_rules_apply, public_prices

pricing_bp = Blueprint("pricing_bp", __name__)


@pricing_bp.route("", methods=["GET"])
def get_pricing():
    if not beta_rules_apply():
        abort(404)
    return jsonify(public_prices())
