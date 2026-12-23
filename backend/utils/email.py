import re
import smtplib
import ssl
import logging
from datetime import datetime
from html import escape
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from flask import current_app, has_app_context

logger = logging.getLogger(__name__)

# The one definition of "an address we accept", for sign-in and for the
# email change alike. The length is the width of User.email: a longer
# address passes the pattern and then fails the insert.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EMAIL_MAX_LENGTH = 128


def is_valid_email(address):
    return bool(address) and len(address) <= EMAIL_MAX_LENGTH \
        and bool(EMAIL_RE.match(address))


def _tls_context(verify=True):
    """The TLS context for the relay. By default the system trust store
    and the host name (MAIL_SERVER) are checked; MAIL_TLS_VERIFY=false is
    only for a local relay with a self-signed certificate."""
    if verify:
        return ssl.create_default_context()
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _deliver(to_email, subject, text_body, html_body):
    """Send one multipart mail through the configured SMTP relay."""
    config = current_app.config
    sender = config.get("MAIL_DEFAULT_SENDER", "login@loore.org")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.attach(MIMEText(text_body, "plain"))
    msg.attach(MIMEText(html_body, "html"))
    server = config.get("MAIL_SERVER", "localhost")
    port = config.get("MAIL_PORT", 587)
    use_tls = config.get("MAIL_USE_TLS", True)
    username = config.get("MAIL_USERNAME")
    password = config.get("MAIL_PASSWORD")
    timeout = config.get("MAIL_TIMEOUT_SECONDS", 10)
    verify = config.get("MAIL_TLS_VERIFY", True)
    with smtplib.SMTP(server, port, timeout=timeout) as smtp:
        if use_tls:
            smtp.starttls(context=_tls_context(verify))
        if username and password:
            smtp.login(username, password)
        smtp.sendmail(sender, to_email, msg.as_string())


# INTRODUCED CONSTANT (#666): 8 hex characters (32 bits) tell one
# recipient's lines from another's in a day's logs; the key keeps the
# address from being confirmed by hashing a guess.
RECIPIENT_HASH_CHARS = 8


def recipient_ref(address, user_id=None):
    """How a log line names a mail's recipient, never by the address
    (#666): log lines become Sentry breadcrumbs and events. "user 42"
    when the account is known; otherwise "address <8 hex characters>", a
    hash of the lowercased address keyed with the app's SECRET_KEY, so a
    "the mail never came" report can be matched in the logs (by computing
    the same hash in a flask shell) without the address being written
    anywhere or guessed from the log."""
    if user_id is not None:
        return f"user {user_id}"
    import hashlib
    import hmac
    key = (current_app.config.get("SECRET_KEY") or "").encode()
    digest = hmac.new(key, (address or "").strip().lower().encode(),
                      hashlib.sha256).hexdigest()
    return f"address {digest[:RECIPIENT_HASH_CHARS]}"


def _send(to_email, subject, text_body, html_body, sent_log, failed_log,
          best_effort=False):
    """_deliver plus the sender's log lines. ``best_effort`` mails (admin
    heads-ups, notices about something that already happened) never raise.
    The log lines never hold an address (recipient_ref, #666)."""
    try:
        _deliver(to_email, subject, text_body, html_body)
        logger.info(sent_log)
    except Exception:
        logger.exception(failed_log)
        if not best_effort:
            raise


_P_STYLE = "font-size: 15px; font-weight: 300; color: #a89f91; margin: 0 0 {gap} 0; line-height: 1.6;"
_NOTE_STYLES = (
    "color: #736b5f; font-size: 13px; font-weight: 300; margin: 0 0 6px 0; line-height: 1.5;",
    "color: #736b5f; font-size: 12px; font-weight: 300; margin: 0; line-height: 1.5;",
)

# The logo beside the word "Loore" at the top of the card (Peter,
# 2026-12-22). The image is this server's own (FRONTEND_URL, as the sign-in
# links: staging shows its copy), or the public site's from a server a mail
# program cannot reach (no https, a local one); the same address for
# everybody, so it tells nothing about who opened the mail. Width and height
# are fixed so that the text does not move when the image loads. The alt
# text is empty because the word stands next to it. The image has no
# background and reads on a light card too, for a mail program that
# recolours the dark one.
PUBLIC_SITE = "https://loore.org"
LOGO_PATH = "/loore-logo-transparent.png"


def logo_url():
    site = ""
    if has_app_context():
        site = (current_app.config.get("FRONTEND_URL") or "").rstrip("/")
    return (site if site.startswith("https://") else PUBLIC_SITE) + LOGO_PATH


_BRAND_STYLE = (
    "font-family: 'Cormorant Garamond', Georgia, 'Times New Roman', serif; "
    "font-size: 14px; font-weight: 300; text-transform: uppercase; "
    "letter-spacing: 0.3em; color: #736b5f;")


def _brand():
    """The logo and the word, as two cells of a table: the space between
    them is the cell's padding, which every mail program keeps. A margin on
    the image was dropped by one (Peter, 2026-12-22: "there should be
    little bit more space between the logo and Loore")."""
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0">'
        '<tr><td style="padding: 0 13px 0 0; vertical-align: middle;">'
        f'<img src="{escape(logo_url())}" width="26" height="26" alt="" '
        'style="display: block; border: 0;"></td>'
        f'<td style="{_BRAND_STYLE} padding: 0; vertical-align: middle;">'
        'Loore</td></tr></table>')


def _card(heading, paragraphs, button_label=None, button_url=None, footnotes=()):
    """The dark Loore mail card every mail uses, with the logo at its top.
    ``heading``, ``paragraphs`` and ``footnotes`` are HTML: escape anything
    a user typed."""
    # The wider gap below the last paragraph is room for the button.
    body = "".join(
        f'\n    <p style="{_P_STYLE.format(gap="28px" if button_url and i == len(paragraphs) - 1 else "8px")}">'
        f"\n      {p}\n    </p>"
        for i, p in enumerate(paragraphs))
    button = ""
    if button_url:
        button = f"""
    <a href="{button_url}"
       style="display: inline-block; padding: 12px 32px; background: transparent; color: #c4956a;
              text-decoration: none; border-radius: 6px; border: 1px solid #c4956a;
              font-family: 'Outfit', -apple-system, sans-serif; font-size: 14px; font-weight: 400;
              letter-spacing: 0.04em;">
      {button_label}
    </a>"""
    footer = ""
    if footnotes:
        notes = "".join(
            f'\n      <p style="{_NOTE_STYLES[min(i, 1)]}">\n        {n}\n      </p>'
            for i, n in enumerate(footnotes))
        footer = f"""
    <div style="border-top: 1px solid #302c27; margin-top: 36px; padding-top: 20px;">{notes}
    </div>"""
    return f"""\
<html>
<body style="font-family: 'Outfit', -apple-system, sans-serif; background: #0e0d0b; color: #ede8dd; padding: 40px 20px; margin: 0;">
  <div style="max-width: 460px; margin: 0 auto; background: #181714; border-radius: 10px; border: 1px solid #302c27; padding: 48px 40px;">
    <div style="margin-bottom: 32px;">
      {_brand()}
    </div>
    <h2 style="font-family: 'Cormorant Garamond', Georgia, 'Times New Roman', serif; font-weight: 300; font-size: 28px; color: #ede8dd; margin: 0 0 12px 0;">
      {heading}
    </h2>{body}{button}{footer}
  </div>
</body>
</html>"""


def _duration_words(seconds):
    """900 -> "15 minutes", 86400 -> "24 hours": the mail states the
    configured lifetime instead of repeating a number that can drift."""
    seconds = int(seconds)
    for unit, size in (("hour", 3600), ("minute", 60)):
        if seconds >= size and seconds % size == 0:
            n = seconds // size
            return f"{n} {unit}{'' if n == 1 else 's'}"
    return f"{seconds} seconds"


def send_magic_link_email(to_email, magic_link_url, user_id=None):
    """*user_id*: the account the address belongs to, if there is one
    (a sign-up has none yet); only for the log line."""
    who = recipient_ref(to_email, user_id)
    lifetime = _duration_words(
        current_app.config.get("MAGIC_LINK_EXPIRY_SECONDS", 900))
    text_body = (
        "Sign in to Loore\n\n"
        f"Click the link below to sign in:\n{magic_link_url}\n\n"
        f"This link expires in {lifetime} and can only be used once.\n\n"
        "If you didn't request this, you can safely ignore this email."
    )
    html_body = _card(
        "Sign in",
        ["Click the button below to continue to your account."],
        "Sign in to Loore", magic_link_url,
        (f"This link expires in {lifetime} and can only be used once.",
         "If you didn't request this, you can safely ignore this email."))
    _send(to_email, "Your Loore sign-in link", text_body, html_body,
          f"Magic link email sent ({who})",
          f"Failed to send magic link email ({who})")


def send_email_change_email(to_email, confirm_url, expires_in_seconds):
    """Confirmation link for binding *to_email* to an account (#260). The
    address becomes the account's email only when the link is confirmed
    from inside that account (POST /api/dashboard/email/confirm)."""
    lifetime = _duration_words(expires_in_seconds)
    text_body = (
        "Confirm your email for Loore\n\n"
        "Someone asked to use this address for their Loore account. "
        f"Open the link below to confirm it:\n{confirm_url}\n\n"
        f"This link expires in {lifetime}.\n\n"
        "If this wasn't you, ignore this email and nothing changes."
    )
    html_body = _card(
        "Confirm your email",
        ["Someone asked to use this address for their Loore account. "
         "Confirm it to make it your sign-in email."],
        "Confirm this address", confirm_url,
        (f"This link expires in {lifetime}.",
         "If this wasn't you, ignore this email and nothing changes."))
    _send(to_email, "Confirm your email for Loore", text_body, html_body,
          "Email-change confirmation sent",
          "Failed to send email-change confirmation")


def send_email_in_use_notice(to_email):
    """Sent INSTEAD of the confirmation link when the requested address
    already signs in to another account (#260). The requester gets the same
    response either way, so the endpoint cannot be used to find out which
    addresses have accounts; only whoever reads this inbox learns why no
    link came."""
    text_body = (
        "This address already signs in to Loore\n\n"
        "Someone asked to use this address for a Loore account, but it "
        "already signs in to another one. Nothing has changed.\n\n"
        "If this was you: sign in with this address to reach the account it "
        "belongs to, or use a different address for the other account.\n\n"
        "If it wasn't you, you can ignore this email."
    )
    html_body = _card(
        "This address is already in use",
        ["Someone asked to use this address for a Loore account, but it "
         "already signs in to another one. Nothing has changed."],
        footnotes=(
            "If this was you: sign in with this address to reach the account "
            "it belongs to, or use a different address for the other account.",
            "If it wasn't you, you can ignore this email."))
    _send(to_email, "This address already signs in to Loore", text_body,
          html_body,
          "Email-in-use notice sent",
          "Failed to send email-in-use notice")


def send_email_changed_notice(old_email, new_email):
    """Tell the previous address that the account moved to a new one, so a
    hijacked session cannot silently re-home the account (#260). The change
    itself already happened; the notice is best-effort."""
    text_body = (
        "Your Loore sign-in email changed\n\n"
        f"The email for your Loore account is now {new_email}. "
        "This address no longer signs you in.\n\n"
        "If you did not do this, reply to this email right away."
    )
    html_body = _card(
        "Your sign-in email changed",
        [f"The email for your Loore account is now <strong style=\"color: #ede8dd;\">{escape(new_email)}</strong>. "
         "This address no longer signs you in."],
        footnotes=("If you did not do this, reply to this email right away.",))
    _send(old_email, "Your Loore sign-in email changed", text_body, html_body,
          "Email-changed notice sent to the previous address",
          "Failed to send email-changed notice",
          best_effort=True)


def send_x_connected_notice(to_email, handle):
    """Tell the account's address that an X account can now sign in to it
    (Connect X, #311). Best-effort, like the email-changed notice."""
    text_body = (
        "X is now connected to your Loore account\n\n"
        f"The X account @{handle} can now sign in to your Loore account.\n\n"
        "If you did not do this, reply to this email right away."
    )
    html_body = _card(
        "X is now connected to your account",
        [f"The X account <strong style=\"color: #ede8dd;\">@{escape(handle)}</strong> "
         "can now sign in to your Loore account."],
        footnotes=("If you did not do this, reply to this email right away.",))
    _send(to_email, "X is now connected to your Loore account", text_body,
          html_body, "X-connected notice sent", "Failed to send X-connected notice",
          best_effort=True)


def send_account_deletion_link_email(to_email, username, confirm_url,
                                     expires_in_seconds, grace_days):
    """The link that confirms an account deletion (#269). It works only
    inside a signed-in session of the account, from a page with both
    choices, so opening it deletes nothing."""
    lifetime = _duration_words(expires_in_seconds)
    text_body = (
        "Confirm the deletion of your Loore account\n\n"
        f"You asked to delete the Loore account @{username}. Open the link "
        f"below to confirm:\n{confirm_url}\n\n"
        "Once you confirm, the account is deleted and you are signed out. "
        "If you change your mind, you can still restore it by signing in "
        f"within {grace_days} days; after that it is deleted forever, "
        "with everything in it.\n\n"
        f"This link expires in {lifetime}. If you did not ask for this, "
        "ignore this email and nothing changes."
    )
    html_body = _card(
        "Confirm the deletion of your account",
        [f"You asked to delete the Loore account <strong style=\"color: #ede8dd;\">@{escape(username)}</strong>.",
         "Once you confirm, the account is deleted and you are signed out. "
         "If you change your mind, you can still restore it by signing in "
         f"within {grace_days} days; after that it is deleted forever, "
         "with everything in it."],
        "Review and confirm", confirm_url,
        (f"This link expires in {lifetime}.",
         "If you did not ask for this, ignore this email and nothing changes."))
    _send(to_email, "Confirm the deletion of your Loore account", text_body,
          html_body, "Account deletion link sent",
          "Failed to send the account deletion link")


def send_account_deletion_scheduled_email(to_email, username, delete_on,
                                          by_admin=False):
    """The deletion is scheduled (#269): when, and how to undo it.
    Best-effort: the deletion already happened from the user's side.
    *by_admin*: a Loore admin deleted the account; the user can restore
    it the same way (Peter, 2026-10-13), and the last line says who did
    it instead of "If you did not do this"."""
    footnote = (
        "A Loore admin deleted this account. If you did not ask for this, "
        "sign in and restore it." if by_admin else
        "If you did not do this, sign in and restore the account right away.")
    text_body = (
        "Your Loore account is deleted\n\n"
        f"The account @{username} is deleted. If you change your mind, "
        f"you can still restore it until {delete_on}: sign in to Loore and "
        "choose Restore. After that it is deleted forever, with everything in it.\n\n"
        f"{footnote}"
    )
    html_body = _card(
        "Your account is deleted",
        [f"The account <strong style=\"color: #ede8dd;\">@{escape(username)}</strong> "
         f"is deleted. If you change your mind, you can still restore it until "
         f"{escape(delete_on)}: sign in to Loore and choose Restore.",
         "After that it is deleted forever, with everything in it."],
        footnotes=(footnote,))
    _send(to_email, "Your Loore account is deleted", text_body,
          html_body, "Account deletion scheduled notice sent",
          "Failed to send the account deletion scheduled notice",
          best_effort=True)


def send_account_deleted_email(to_email):
    """The account and its data are gone (#269). The address is not kept
    after this mail. Best-effort."""
    text_body = (
        "Your Loore account is deleted forever\n\n"
        "Your account and everything in it are deleted forever. Loore "
        "keeps only a record of what your AI use cost, without your "
        "name.\n\n"
        "Copies in our backups are erased within 30 days."
    )
    html_body = _card(
        "Your account is deleted forever",
        ["Your account and everything in it are deleted forever. Loore "
         "keeps only a record of what your AI use cost, without your name."],
        footnotes=("Copies in our backups are erased within 30 days.",))
    _send(to_email, "Your Loore account is deleted forever", text_body,
          html_body, "Account deleted notice sent",
          "Failed to send the account deleted notice",
          best_effort=True)


def send_welcome_email(to_email, magic_link_url, user_id=None):
    who = recipient_ref(to_email, user_id)
    text_body = (
        "Welcome to Loore\n\n"
        "Your account has been approved! You're one of the first people here.\n\n"
        f"Click the link below to get started:\n{magic_link_url}\n\n"
        "This link can only be used once."
    )
    html_body = _card(
        'Welcome to <em style="color: #c4956a;">Loore</em>.',
        ["Your account has been approved. You're one of the first people here.",
         "Click below to begin."],
        "Enter Loore", magic_link_url,
        ("This link can only be used once.",))
    _send(to_email, "Welcome to Loore", text_body, html_body,
          f"Welcome email sent ({who})",
          f"Failed to send welcome email ({who})")


def send_spend_alert_email(to_email, provider, spend_usd, limit_usd, threshold):
    """Alert the admin that month-to-date API spend crossed a threshold
    of the configured limit (issue #85)."""
    percent = int(round(threshold * 100))
    text_body = (
        f"API spend alert\n\n"
        f"Provider: {provider}\n"
        f"Month-to-date spend: ${spend_usd:,.2f}\n"
        f"Monthly limit: ${limit_usd:,.2f}\n"
        f"Threshold crossed: {percent}%\n\n"
        f"Review usage in the admin dashboard: https://loore.org/admin\n"
    )
    html_body = _card(
        f"Spend alert: {percent}%",
        [f'<strong style="color: #ede8dd;">{escape(str(provider))}</strong> month-to-date spend is\n'
         f'      <strong style="color: #c4956a;">${spend_usd:,.2f}</strong>\n'
         f'      of the <strong style="color: #ede8dd;">${limit_usd:,.2f}</strong> monthly limit.'],
        "Open admin dashboard", "https://loore.org/admin")
    _send(to_email,
          f"Loore spend alert: {provider} at {percent}% of monthly limit",
          text_body, html_body,
          f"Spend alert email sent ({percent}%)",
          "Failed to send spend alert email")


def send_trials_started_email(to_email, trials, alert_above,
                              trial_limit_usd=0, places=None, hold_from=0):
    """Tell the admin that more accounts not prepared in advance started
    a trial in the last 24 hours than OUTSIDE_TRIALS_EMAIL_PER_DAY
    (utils/trial_alerts). *places*: those trials plus the new accounts let
    in that have not started one yet; from *hold_from* places a new
    account waits for approval. Counts only: no account is named."""
    ceiling_line = (
        f"Each trial can use up to ${trial_limit_usd:,.2f} of model cost "
        f"before its first payment." if trial_limit_usd else "")
    hold_line = (
        f"New accounts let in or on a trial in the last 24 hours: "
        f"{int(places)}. From {int(hold_from)}, a new account that was not "
        f"prepared in advance waits for your approval (Users tab, "
        f"Activate)." if hold_from and places is not None else "")
    closing = ("Nothing was stopped or cancelled by this email. It is sent "
               "at most once a day.")
    lines = [
        "Trials started",
        "",
        f"Trials started in the last 24 hours by accounts that were not "
        f"prepared in advance: {trials}",
        f"This email is sent above: {alert_above}",
    ]
    lines += [line for line in (ceiling_line, hold_line) if line]
    lines += ["", closing,
              "Review the new accounts in the admin dashboard: "
              "https://loore.org/admin", ""]
    text_body = "\n".join(lines)
    paragraphs = [
        f'<strong style="color: #c4956a;">{int(trials)}</strong> accounts '
        f'that were not prepared in advance started a trial in the last '
        f'24 hours\n'
        f'      (this email is sent above '
        f'<strong style="color: #ede8dd;">{int(alert_above)}</strong>).']
    paragraphs += [line for line in (ceiling_line, hold_line) if line]
    paragraphs.append(closing)
    html_body = _card("Trials started", paragraphs,
                      "Open admin dashboard", "https://loore.org/admin")
    _send(to_email,
          f"Loore: {int(trials)} trials started in the last 24 hours",
          text_body, html_body,
          f"Trials-started email sent ({int(trials)})",
          "Failed to send trials-started email")


def send_new_accounts_email(to_email, accounts, alert_above, hold_from=0,
                            free_days=14, limit_usd=0, trials=0):
    """While the uninvited sign-up's free period is on (utils/
    trial_alerts._check_new_accounts): more accounts not prepared in
    advance were let in (or started a trial) in the last 24 hours than
    OUTSIDE_TRIALS_EMAIL_PER_DAY. Counts only: no account is named."""
    lines_extra = [
        f"Each is offered {int(free_days)} free days without a card, "
        f"which start only when they press Start"
        + (f", with up to ${limit_usd:,.2f} of model cost from their start."
           if limit_usd else "."),
        "Nothing is paid by Loore before they start.",
    ]
    if hold_from:
        lines_extra.append(
            f"From {int(hold_from)}, a new account that was not prepared in "
            f"advance waits for your approval (Users tab, Activate).")
    if trials:
        lines_extra.append(f"Of them, trials started with a card: "
                           f"{int(trials)}.")
    closing = ("Nothing was stopped or cancelled by this email. It is sent "
               "at most once a day.")
    lines = [
        "New accounts",
        "",
        f"Accounts not prepared in advance let in during the last 24 "
        f"hours: {int(accounts)}",
        f"This email is sent above: {int(alert_above)}",
        *lines_extra,
        "", closing,
        "Review the new accounts in the admin dashboard: "
        "https://loore.org/admin", "",
    ]
    text_body = "\n".join(lines)
    paragraphs = [
        f'<strong style="color: #c4956a;">{int(accounts)}</strong> accounts '
        f'that were not prepared in advance were let in during the last 24 '
        f'hours\n'
        f'      (this email is sent above '
        f'<strong style="color: #ede8dd;">{int(alert_above)}</strong>).']
    paragraphs += lines_extra
    paragraphs.append(closing)
    html_body = _card("New accounts", paragraphs,
                      "Open admin dashboard", "https://loore.org/admin")
    _send(to_email,
          f"Loore: {int(accounts)} new accounts in the last 24 hours",
          text_body, html_body,
          f"New-accounts email sent ({int(accounts)})",
          "Failed to send new-accounts email")


def send_trials_hold_email(to_email, places, hold_from, trials, waiting):
    """Tell the admin that the waiting list is in effect: a new account
    that was not prepared in advance was held for approval, the first
    one of this UTC day (utils/trial_alerts). Counts only: no account is
    named."""
    count_lines = [
        f"New accounts let in or on a trial in the last 24 hours: "
        f"{int(places)} (new ones wait from {int(hold_from)})",
        f"Of them, trials started: {int(trials)}",
        f"Accounts waiting for your approval now: {int(waiting)}",
    ]
    intro = ("A new account that was not prepared in advance was put on "
             "the waiting list instead of going on to the trial. Until the "
             "number falls below the limit, every new such account waits. "
             "Accounts prepared in advance are let in as always.")
    action = ("To let a waiting account in: admin dashboard, Users tab, "
              "status \"Waiting\", Activate. It stays waiting until you do.")
    switch = ("To stop holding new accounts: set "
              "OUTSIDE_TRIALS_HOLD_PER_DAY=0 in the server's environment "
              "and restart (a higher number raises the limit).")
    closing = "This email is sent at most once a day."
    text_body = "\n".join([
        "The waiting list is in effect", "", intro, "", *count_lines, "",
        action, switch, "", closing,
        "Admin dashboard: https://loore.org/admin", ""])
    html_body = _card(
        "The waiting list is in effect",
        [intro, "<br>".join(count_lines), action, switch, closing],
        "Open admin dashboard", "https://loore.org/admin")
    _send(to_email,
          "Loore: new accounts are waiting for approval",
          text_body, html_body,
          f"Waiting-list email sent ({int(places)} places)",
          "Failed to send waiting-list email")


def send_disk_alert_email(to_email, percent, used_gb, total_gb, free_gb,
                          critical=False):
    """Alert the admin that the server disk is nearly full
    (backend/utils/disk_alert.py)."""
    text_body = (
        f"Server disk usage alert\n\n"
        f"Used: {percent:.0f}% ({used_gb:,.1f} GB of {total_gb:,.1f} GB)\n"
        f"Free: {free_gb:,.1f} GB\n\n"
        f"Free space or grow the disk before it fills; a full disk stops "
        f"the database and uploads.\n"
    )
    html_body = _card(
        f"Server disk at {percent:.0f}%",
        [f'<strong style="color: #c4956a;">{used_gb:,.1f} GB</strong> of '
         f'<strong style="color: #ede8dd;">{total_gb:,.1f} GB</strong> used; '
         f'{free_gb:,.1f} GB free.'])
    _send(to_email, f"Loore: server disk at {percent:.0f}%",
          text_body, html_body,
          f"Disk alert email sent ({percent:.0f}%)",
          "Failed to send disk alert email")


def send_dependency_advisory_email(to_email, subject, heading, paragraphs,
                                   environment=None):
    """Tell the admin which of the server's locked Python packages and of
    the web app's locked packages have published advisories, or that the
    earlier ones are gone
    (backend/utils/dependency_check.py, which writes the text: each
    paragraph is plain text with lines separated by newlines). Package
    names, versions and advisory ids only; no user's data."""
    text_body = heading + "\n\n" + "\n\n".join(paragraphs) + "\n"
    html_body = _card(
        escape(heading),
        [escape(p).replace("\n", "<br>") for p in paragraphs])
    prefix = f"[{environment}] " if environment else ""
    _send(to_email, f"{prefix}Loore: {subject}",
          text_body, html_body,
          "Dependency advisory email sent",
          "Failed to send dependency advisory email")


def send_provider_account_alert_email(to_email, provider, kind, model,
                                      detail, window_seconds,
                                      key_role="unknown", environment=None,
                                      user_message=None):
    """Alert the admin that calls to a model provider fail for an account
    reason — a spend limit, billing, the API key, a model id — which
    waiting won't fix (#369, #360). Sent once per cause per
    ``window_seconds`` (backend/utils/provider_alerts.py).

    *environment* ("prod", "staging", "local") goes in the subject, since
    staging sends to the same inbox. *key_role* says which configured key
    failed (chat, train, batch, legacy) by its role and setting names;
    no part of the key itself is in the email. *user_message* is what
    users read instead of the provider's error."""
    from backend.llm_providers import ACCOUNT_FAILURE_KINDS, account_error_class
    from backend.utils.api_keys import api_key_role_settings
    what = ACCOUNT_FAILURE_KINDS.get(kind, kind)
    window = _duration_words(window_seconds)
    user_message = user_message or account_error_class(kind).USER_MESSAGE
    settings = api_key_role_settings(provider, key_role)
    key_text = (f"{key_role} ({', '.join(settings)})" if settings
                else key_role)
    fields = [
        ("Deployment", environment),
        ("Provider", provider),
        ("Cause", f"{what} ({kind})"),
        ("API key", key_text),
        ("Model", model),
        ("HTTP status", detail.get("status")),
        ("Error type", detail.get("type")),
        ("Error code", detail.get("code")),
        ("Provider's message", detail.get("message")),
        ("Request id", detail.get("request_id")),
    ]
    fields = [(label, value) for label, value in fields if value]
    text_body = (
        f"Model provider account failure\n\n"
        f"Calls to {provider} are failing: {what}. Retrying won't help; "
        f"these calls keep failing until it is fixed. Users see "
        f"\"{user_message}\"\n\n"
        + "".join(f"{label}: {value}\n" for label, value in fields)
        + f"\nFurther failures with the same cause are not emailed for "
        f"{window}. Sentry groups them in one issue.\n"
    )
    html_body = _card(
        f"{escape(str(provider))} calls are failing",
        [f"Cause: <strong style=\"color: #ede8dd;\">{escape(what)}</strong>. "
         f"Retrying won't help; these calls keep failing until it is fixed. "
         f"Users see &ldquo;{escape(user_message)}&rdquo;",
         "<br>".join(f"{escape(label)}: {escape(str(value))}"
                     for label, value in fields)],
        footnotes=(f"Further failures with the same cause are not emailed "
                   f"for {window}. Sentry groups them in one issue.",))
    prefix = f"[{environment}] " if environment else ""
    _send(to_email,
          f"{prefix}Loore: {provider} calls are failing ({kind})",
          text_body, html_body,
          f"Provider account alert sent ({provider} {kind} {key_role})",
          "Failed to send provider account alert")


def send_user_spend_block_email(to_email, username, spend_usd, limit_usd,
                                carried_usd=0):
    """Alert the admin that a single user hit their monthly spend cap and has
    been hard-blocked until month rollover (issue #85 follow-up).
    ``carried_usd`` is the overflow of earlier months counted this month
    (#594); the cap is reached when it and this month's spend reach it."""
    carried_line = (f"Carried from earlier months: ${carried_usd:,.2f}\n"
                    if carried_usd else "")
    carried_html = (f'\n      (plus <strong style="color: #c4956a;">'
                    f'${carried_usd:,.2f}</strong> carried from earlier months)'
                    if carried_usd else "")
    text_body = (
        f"Per-user spend cap reached\n\n"
        f"User: {username}\n"
        f"Month-to-date spend: ${spend_usd:,.2f}\n"
        f"{carried_line}"
        f"Monthly cap: ${limit_usd:,.2f}\n\n"
        f"This user is now hard-blocked from cost-incurring actions until the "
        f"month rolls over.\n"
        f"Review usage in the admin dashboard: https://loore.org/admin\n"
    )
    html_body = _card(
        "User hit monthly cap",
        [f'<strong style="color: #ede8dd;">{escape(str(username))}</strong> reached\n'
         f'      <strong style="color: #c4956a;">${spend_usd:,.2f}</strong>{carried_html}\n'
         f'      of the <strong style="color: #ede8dd;">${limit_usd:,.2f}</strong> monthly cap\n'
         f'      and is now hard-blocked until the month rolls over.'],
        "Open admin dashboard", "https://loore.org/admin")
    _send(to_email,
          f"Loore: user {username} hit the ${limit_usd:,.0f} monthly cap",
          text_body, html_body,
          f"Spend block email sent (user {username})",
          "Failed to send spend block email")


def send_admin_signup_notification(username, user_email):
    admin_email = "signup@loore.org"
    admin_url = "https://loore.org/admin"
    text_body = (
        f"New signup on Loore\n\n"
        f"Username: {username}\n"
        f"Email: {user_email or 'not provided'}\n\n"
        f"Review and approve in the admin dashboard:\n{admin_url}\n"
    )
    shown_email = escape(user_email) if user_email else "<em>not provided</em>"
    html_body = _card(
        "New signup",
        [f'<strong style="color: #ede8dd;">{escape(str(username))}</strong> just accepted the terms.',
         f"Email: {shown_email}"],
        "Open admin dashboard", admin_url)
    _send(admin_email, f"New signup: {username}", text_body, html_body,
          f"Admin signup notification sent for user {username}",
          f"Failed to send admin signup notification for user {username}",
          best_effort=True)


def send_admin_signup_info(user):
    """Information email for a new signup while payments are on (#715):
    nobody waits for approval, so it asks for nothing. It holds only the
    username, how the person signed in, whether the account was prepared
    in advance, and the time: no address, no content the person wrote."""
    username = user.username
    method = "X" if user.twitter_id else "email"
    prepared = "yes" if (user.prefilled_handle or user.prefilled_at) else "no"
    when = (user.accepted_terms_at or datetime.utcnow()).strftime(
        "%Y-%m-%d %H:%M UTC")
    admin_url = "https://loore.org/admin"
    text_body = (
        f"New signup on Loore\n\n"
        f"Username: {username}\n"
        f"Signed in with: {method}\n"
        f"Prepared in advance: {prepared}\n"
        f"Time: {when}\n\n"
        f"No approval is needed. You can turn this email off in the admin "
        f"dashboard:\n{admin_url}\n"
    )
    html_body = _card(
        "New signup",
        [f'<strong style="color: #ede8dd;">{escape(str(username))}</strong> just accepted the terms.',
         f"Signed in with: {method}",
         f"Prepared in advance: {prepared}",
         f"Time: {when}",
         "No approval is needed."],
        "Open admin dashboard", admin_url)
    _send("signup@loore.org", f"New signup: {username}", text_body, html_body,
          f"Admin signup info sent for user {user.id}",
          f"Failed to send admin signup info for user {user.id}",
          best_effort=True)


def _yes_no_unknown(value):
    return "unknown" if value is None else ("yes" if value else "no")


def send_admin_came_through_notice(x_handle, username, cohort_name,
                                   invited_handle, in_archive, has_profile):
    """First letters (COHORT_V1): someone signed in with X from the page of
    an invitation made for someone else and now waits on the waiting list
    (utils/cohort.came_through; Peter, 2026-11-30). To the address of the
    signup notices, like them. It holds the X handle, the Loore name,
    which invitation, and whether the handle is in the Community Archive
    and a profile was prepared: no content the person wrote."""
    admin_url = "https://loore.org/admin"
    handle = f"@{x_handle}" if x_handle else "(no X handle)"
    via = (f"the invitation for @{invited_handle} in {cohort_name}"
           if invited_handle else f"an invitation in {cohort_name}")
    archive = _yes_no_unknown(in_archive)
    profile = "yes" if has_profile else "no"
    text_body = (
        f"Came through an invitation link\n\n"
        f"X: {handle}\n"
        f"Loore name: {username}\n"
        f"Came through: {via}\n"
        f"In the Community Archive: {archive}\n"
        f"Profile prepared in Loore: {profile}\n\n"
        f"The account waits on the waiting list. Admin -> Cohorts lists it, "
        f"with Invite and Activate:\n{admin_url}\n"
    )
    html_body = _card(
        "Came through an invitation link",
        [f'<strong style="color: #ede8dd;">{escape(handle)}</strong> '
         f"(Loore name {escape(str(username))}) signed in with X from "
         f"{escape(via)}, and waits on the waiting list.",
         f"In the Community Archive: {archive}",
         f"Profile prepared in Loore: {profile}",
         "Admin &rarr; Cohorts lists the account, with Invite and "
         "Activate."],
        "Open admin dashboard", admin_url)
    _send("signup@loore.org", f"Came through an invitation link: {handle}",
          text_body, html_body,
          f"Came-through notice sent for user {username}",
          f"Failed to send the came-through notice for user {username}",
          best_effort=True)


def send_admin_prefill_complete_notification(username, handle, versions,
                                             source_tokens, approved):
    """Admin heads-up that a pre-filled account's INITIAL profile chain has
    finished (single chunk, or chunks + integration) — the whole build, not
    just the first version. Sent once per account; routine updates of
    active users never trigger it (see profile_batch._notify_prefill_complete)."""
    admin_email = "signup@loore.org"
    admin_url = "https://loore.org/admin"
    status = "Active" if approved else "Inactive — not yet activated"
    tokens = f"{source_tokens:,}" if source_tokens else "?"
    text_body = (
        f"Pre-fill profile ready on Loore\n\n"
        f"Username: {username}\n"
        f"Seeded from: @{handle}\n"
        f"Chain: {versions} version(s), {tokens} source tokens\n"
        f"Account: {status}\n\n"
        f"Admin dashboard:\n{admin_url}\n"
    )
    html_body = _card(
        "Pre-fill profile ready",
        [f'<strong style="color: #ede8dd;">{escape(str(username))}</strong>\'s initial profile chain finished\n'
         f'      (seeded from <strong style="color: #ede8dd;">@{escape(str(handle))}</strong>).',
         f"{versions} version(s) &middot; {tokens} source tokens",
         f"Account: {status}"],
        "Open admin dashboard", admin_url)
    _send(admin_email, f"Pre-fill profile ready: {username}", text_body,
          html_body,
          f"Admin pre-fill-complete notification sent for user {username}",
          f"Failed to send admin pre-fill-complete notification for user {username}",
          best_effort=True)


def send_admin_feedback_notice(created_at, category, waiting):
    """One heads-up per private feedback entry (Peter, 2026-12-10). The text
    never leaves Loore: only the time, the category (a fixed list) and the
    number of entries waiting, with a link to the Feedback tab. Never the
    text, an excerpt, a username, an id or the person's address."""
    base = (current_app.config.get("PUBLIC_BASE_URL")
            or current_app.config.get("FRONTEND_URL") or "https://loore.org")
    admin_url = base.rstrip("/") + "/admin/feedback"
    when = (created_at or datetime.utcnow()).strftime("%Y-%m-%d %H:%M UTC")
    category = escape(str(category or "general"))
    text_body = (
        f"New private feedback in Loore\n\n"
        f"Time: {when}\n"
        f"Category: {category}\n"
        f"Waiting (new): {waiting}\n\n"
        f"The text stays in Loore. Read it in the admin panel, Feedback "
        f"tab:\n{admin_url}\n"
    )
    html_body = _card(
        "New private feedback",
        [f"Time: {when}", f"Category: {category}",
         f"Waiting (new): {waiting}",
         "The text stays in Loore."],
        "Open the Feedback tab", admin_url)
    _send("signup@loore.org", "New private feedback in Loore", text_body,
          html_body, "Admin feedback notice sent",
          "Failed to send the admin feedback notice", best_effort=True)
