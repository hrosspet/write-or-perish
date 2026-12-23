"""Staging can switch on payments, the free period's dialog and the
uninvited period (the Beta walk of 2026-12-12: docker-compose.staging.yml
and the files it layers on passed none of these settings into the
containers, so .env.staging could not reach the app).

Each setting is passed from .env.staging with a default that turns
nothing on: off, empty (the app's own default) or, for the dialog's
price, the app's own default. Keys are never written in the files.
"""
import re

from backend.tests.test_celery_queue_split import REPO, _service

# name → the default the staging file gives it.
BACKEND = {
    "PAYMENTS_ENABLED": "false",
    # The Beta's rules before the payment provider is live.
    "FREE_PERIODS_ENABLED": "false",
    "STRIPE_SECRET_KEY": "",
    "STRIPE_WEBHOOK_SECRET": "",
    "FREE_PERIOD_DIALOG_SHOWS_PRICE": "false",
    "FIRST_REFLECTION_TURNS": "",
    "FIRST_REFLECTION_AUDIO_MINUTES": "",
    "UNINVITED_FREE_PERIOD": "false",
    "SIGNUP_FREE_PERIOD_SPEND_LIMIT_USD": "",
}
# The workers decide whether a reply may run, write the first reflection's
# turn notes and call Stripe (period re-reads, a deleted account's renewal);
# the webhook's secret is the web app's alone.
WORKERS = {k: v for k, v in BACKEND.items() if k != "STRIPE_WEBHOOK_SECRET"}
# PR 883 removed UNINVITED_FREE_PERIOD_SINCE (Peter, 2026-12-14: an
# approved account without a letter is offered the free period whenever it
# arrived): no file passes it.
REMOVED = ("UNINVITED_FREE_PERIOD_SINCE",)


def _line(name, default):
    return f"- {name}=${{{name}:-{default}}}"


def test_staging_passes_the_payment_and_free_period_settings():
    backend = _service("docker-compose.staging.yml", "backend")
    for name, default in BACKEND.items():
        assert _line(name, default) in backend, name
    # The workers' environment (celery-background reuses it).
    workers = _service("docker-compose.staging.yml", "celery")
    assert "    environment: &staging-worker-environment\n" in workers
    for name, default in WORKERS.items():
        assert _line(name, default) in workers, name


def test_the_app_reads_them_and_the_files_hold_no_key():
    config = (REPO / "backend" / "config.py").read_text()
    for name in BACKEND:
        assert f'"{name}"' in config, name
    text = (REPO / "docker-compose.staging.yml").read_text()
    for name in REMOVED:
        assert name not in config and name not in text, name
    for name in ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET"):
        for value in re.findall(rf"{name}=(.*)$", text, re.M):
            assert value == f"${{{name}:-}}", name
    assert "sk_live_" not in text and "sk_test_" not in text
    assert "whsec_" not in text


def test_the_two_switches_the_base_file_passes_reach_staging_already():
    """EXTERNAL_REFERENCES_DEFAULT_ON and GLEAN_FOR_ALL are in the base
    file's web app and worker (whose environment the staging file merges
    with), off by default: nothing to add."""
    for service in ("backend", "celery"):
        block = _service("docker-compose.yml", service)
        for name in ("EXTERNAL_REFERENCES_DEFAULT_ON", "GLEAN_FOR_ALL"):
            assert _line(name, "false") in block, (service, name)
