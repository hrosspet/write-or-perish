"""The Loore logo stands at the top of every email Loore sends (Peter,
2026-12-22). SENDERS holds one call per send_* function of
backend/utils/email.py; a new sender without an entry here, or one whose
HTML does not come from the shared card, fails. Nothing is sent:
_deliver, the only way out of the module, is replaced."""
import inspect
import re
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from backend.utils import email as mail

TO = "someone@example.org"
LINK = "https://loore.org/x?token=t-1234"
WHEN = datetime(2026, 12, 22, 9, 30)

SENDERS = {
    # To users
    "send_magic_link_email": lambda f: f(TO, LINK, 7),
    "send_welcome_email": lambda f: f(TO, LINK, 7),
    "send_email_change_email": lambda f: f(TO, LINK, 86400),
    "send_email_in_use_notice": lambda f: f(TO),
    "send_email_changed_notice": lambda f: f(TO, "new@example.org"),
    "send_x_connected_notice": lambda f: f(TO, "ana_example"),
    "send_account_deletion_link_email":
        lambda f: f(TO, "ana", LINK, 3600, 30),
    "send_account_deletion_scheduled_email":
        lambda f: f(TO, "ana", "21 January 2027"),
    "send_account_deleted_email": lambda f: f(TO),
    # To the admin
    "send_admin_signup_notification": lambda f: f("ana", TO),
    "send_admin_signup_info": lambda f: f(SimpleNamespace(
        id=7, username="ana", twitter_id=None, prefilled_handle="ana_example",
        prefilled_at=None, accepted_terms_at=WHEN)),
    "send_admin_came_through_notice":
        lambda f: f("ana_example", "ana", "First letters", "ben_example",
                    True, False),
    "send_admin_prefill_complete_notification":
        lambda f: f("ana", "ana_example", 3, 81234, False),
    "send_admin_feedback_notice": lambda f: f(WHEN, "praise", 2),
    "send_trials_started_email":
        lambda f: f(TO, 12, 10, trial_limit_usd=5, places=14, hold_from=30),
    "send_new_accounts_email":
        lambda f: f(TO, 12, 10, hold_from=30, limit_usd=5, trials=2),
    "send_trials_hold_email": lambda f: f(TO, 31, 30, 9, 4),
    "send_spend_alert_email": lambda f: f(TO, "anthropic", 412.5, 500, 0.8),
    "send_user_spend_block_email":
        lambda f: f(TO, "ana", 48.2, 50, carried_usd=2.1),
    "send_provider_account_alert_email": lambda f: f(
        TO, "anthropic", "spend_limit", "claude-opus-5.6",
        {"status": 429, "type": "rate_limit_error", "message": "limit"},
        3600, key_role="chat", environment="staging"),
    "send_disk_alert_email": lambda f: f(TO, 91, 45.5, 50, 4.5),
    "send_dependency_advisory_email": lambda f: f(
        TO, "2 packages have advisories", "Locked packages with advisories",
        ["example-lib 1.2.3\nEX-2026-0001", "Update them in the lock file."],
        environment="prod"),
}


@pytest.fixture
def app():
    app = Flask(__name__)
    # Addresses of a server that is not the public site.
    app.config.update(SECRET_KEY="test-secret",
                      PUBLIC_BASE_URL="http://staging.invalid",
                      FRONTEND_URL="http://staging.invalid")
    with app.app_context():
        yield app


def _sent_by(monkeypatch, name):
    sent = []
    monkeypatch.setattr(mail, "_deliver",
                        lambda to, subject, text, html:
                        sent.append((text, html)))
    SENDERS[name](getattr(mail, name))
    assert len(sent) == 1
    return sent[0]


def test_every_sender_is_in_the_table():
    in_module = {name for name, f in inspect.getmembers(mail, inspect.isfunction)
                 if name.startswith("send_") and f.__module__ == mail.__name__}
    assert in_module == set(SENDERS)


@pytest.mark.parametrize("name", sorted(SENDERS))
def test_the_html_holds_the_logo_once_beside_the_word(app, monkeypatch, name):
    _text, html = _sent_by(monkeypatch, name)
    images = re.findall(r"<img\b[^>]*>", html)
    assert len(images) == 1
    assert html.count(mail.logo_url()) == 1
    # Beside the word, the space between them a cell's padding: a mail
    # program may drop a margin.
    assert re.search(r'padding: 0 13px 0 0;[^>]*>' + re.escape(images[0])
                     + r'</td><td [^>]*>Loore</td>', html)
    assert "margin: -" not in html
    for attribute in ('src="https://loore.org/loore-logo-transparent.png"',
                      'width="26"', 'height="26"', 'alt=""'):
        assert attribute in images[0]


@pytest.mark.parametrize("name", sorted(SENDERS))
def test_the_text_part_has_no_trace_of_the_logo(app, monkeypatch, name):
    text, _html = _sent_by(monkeypatch, name)
    assert text.strip()
    assert "<img" not in text and "loore-logo" not in text


def test_the_image_is_one_the_public_site_serves():
    public = Path(__file__).resolve().parents[2] / "frontend" / "public"
    if not public.is_dir():
        pytest.skip("no frontend beside the backend here")
    image = public / mail.LOGO_PATH.lstrip("/")
    assert image.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_no_other_module_makes_emails():
    """An email built elsewhere would come without the card and its logo."""
    backend = Path(mail.__file__).resolve().parents[1]
    makes_mail = re.compile(
        r"\bMIMEText\b|\bMIMEMultipart\b|\bEmailMessage\b|\bsmtplib\.SMTP")
    found = {str(p.relative_to(backend)) for p in backend.rglob("*.py")
             if "tests" not in p.relative_to(backend).parts
             and makes_mail.search(p.read_text(encoding="utf-8"))}
    assert found == {"utils/email.py"}


@pytest.mark.parametrize("site, shown", [
    ("https://staging.example.org/", "https://staging.example.org"),
    ("https://loore.org", "https://loore.org"),
    ("http://localhost:3000", "https://loore.org"),
    (None, "https://loore.org")])
def test_the_image_is_the_servers_own_when_a_mail_program_can_reach_it(
        site, shown):
    app = Flask(__name__)
    app.config["FRONTEND_URL"] = site
    with app.app_context():
        assert f'src="{shown}/loore-logo-transparent.png"' in mail._card(
            "Heading", ["Text"])
