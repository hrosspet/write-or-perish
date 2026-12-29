from flask import Flask, request, jsonify, redirect, url_for, current_app
from dotenv import load_dotenv
import logging
import re
import os

# Load environment variables - check for .env.production first, then fall back to .env
# Use absolute path based on the project root (parent of backend/)
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
env_production_path = os.path.join(project_root, '.env.production')
env_path = os.path.join(project_root, '.env')

if os.path.exists(env_production_path):
    load_dotenv(env_production_path)
elif os.path.exists(env_path):
    load_dotenv(env_path)
else:
    # Fall back to default behavior (looks in current directory and parents)
    load_dotenv()

from backend.config import Config
from backend.extensions import db
from backend.utils.error_privacy import (
    install_traceback_scrubbing, mask_addresses, scrub_sentry_breadcrumb,
    scrub_sentry_event,
)
from flask_migrate import Migrate
from flask_login import LoginManager, current_user
from backend.models import User  # noqa: F401 - registers every model (migrations)
from backend.oauth import init_twitter_blueprint
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

# Tracebacks written by any backend.* logger (Flask's line for an unhandled
# exception is the "backend" logger's) keep each exception's type and
# frames, not its message, in every process that imports the backend (web,
# Celery, scripts, tests) and whatever handlers are configured
# (Peter, 2026-10-20).
install_traceback_scrubbing("backend")


PROFILE_MODEL_KEYS = (
    ("PROFILE_VERSION_MODEL_ANTHROPIC", "anthropic"),
    ("PROFILE_VERSION_MODEL_OPENAI", "openai"),
    ("PROFILE_MERGE_MODEL_ANTHROPIC", "anthropic"),
    ("PROFILE_MERGE_MODEL_OPENAI", "openai"),
)
PROFILE_CROSS_PROVIDER_KEYS = ("PROFILE_VERSION_MODEL_CROSS_PROVIDER",
                               "PROFILE_MERGE_MODEL_CROSS_PROVIDER")
PROFILE_REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high",
                             "xhigh")
# The Saved References Digest's model per provider of the account's own
# model (Peter, 2026-11-24: the middle model of that provider).
DIGEST_MODEL_KEYS = (
    ("DIGEST_MODEL_ANTHROPIC", "anthropic"),
    ("DIGEST_MODEL_OPENAI", "openai"),
)


def validate_profile_models(config):
    """Refuse to boot on a profile version or merge model (#545) that is
    not an active SUPPORTED_MODELS key of the provider its setting names.
    Unlike the Glean settings, these never cross providers: a user's
    writing reaches only models of their own chat model's provider. No
    "chat" requirement: Haiku 5.5 and GPT-6.1 Sol are read only in the
    pickers and still run background jobs."""
    supported = config.get("SUPPORTED_MODELS") or {}
    for key, provider in PROFILE_MODEL_KEYS:
        model_id = config.get(key)
        if not model_id:
            continue
        cfg = supported.get(model_id) or {}
        if not cfg or cfg.get("deprecated") or cfg.get("provider") != provider:
            raise RuntimeError(
                f"{key}={model_id!r} is not an active {provider} model.")
    # The cross-provider pair (public-only writing, or the user's consent):
    # any provider, but an active model.
    for key in PROFILE_CROSS_PROVIDER_KEYS:
        model_id = config.get(key)
        if not model_id:
            continue
        cfg = supported.get(model_id) or {}
        if (not cfg or cfg.get("deprecated")
                or cfg.get("provider") not in ("anthropic", "openai")):
            raise RuntimeError(f"{key}={model_id!r} is not an active model.")
    effort = config.get("PROFILE_MERGE_REASONING_EFFORT_OPENAI")
    if effort and effort not in PROFILE_REASONING_EFFORTS:
        raise RuntimeError(
            f"PROFILE_MERGE_REASONING_EFFORT_OPENAI={effort!r} is not one "
            f"of {', '.join(PROFILE_REASONING_EFFORTS)}.")
    structure = config.get("PROFILE_MERGE_STRUCTURE")
    if structure and structure not in ("flat", "grouped"):
        raise RuntimeError(
            f"PROFILE_MERGE_STRUCTURE={structure!r} is not 'flat' or "
            f"'grouped'.")
    size = config.get("PROFILE_MERGE_GROUP_SIZE")
    if size is not None and int(size) < 2:
        raise RuntimeError(
            f"PROFILE_MERGE_GROUP_SIZE={size!r} must be at least 2.")


def validate_digest_settings(config):
    """Refuse to boot on a digest model that is not an active
    SUPPORTED_MODELS key of the provider its setting names, as for the
    profile models: an account's references reach only models of its own
    provider. No "chat" requirement: Sonnet 5.5 is read only in the
    pickers and still runs background jobs. A cap below one token would
    leave every digest empty."""
    supported = config.get("SUPPORTED_MODELS") or {}
    for key, provider in DIGEST_MODEL_KEYS:
        model_id = config.get(key)
        if not model_id:
            continue
        cfg = supported.get(model_id) or {}
        if not cfg or cfg.get("deprecated") or cfg.get("provider") != provider:
            raise RuntimeError(
                f"{key}={model_id!r} is not an active {provider} model.")
    tokens = config.get("DIGEST_MAX_PROMPT_TOKENS")
    if tokens is not None and int(tokens) < 1:
        raise RuntimeError(
            f"DIGEST_MAX_PROMPT_TOKENS={tokens!r} must be at least 1.")


def _validate_speech_key(config, engine, name):
    """The key of the engine that is switched on is there and can be one.
    No key has a space, a line break or a sign outside ASCII in it, and the
    error of a request with a line break in its key quotes the key. The
    sentences here never do."""
    if not config.get(name):
        raise RuntimeError(f"TTS_ENGINE={engine} needs {name}.")
    if not re.fullmatch(r"[!-~]+", config[name]):
        raise RuntimeError(
            f"{name} holds a space, a line break or a sign that no key has.")


def _validate_azure_speech(config, engine):
    """validate_tts_settings for TTS_ENGINE=azure (A.238)."""
    from backend.utils import azure_speech
    voice = config.get("TTS_AZURE_VOICE")
    if not azure_speech.is_voice(voice):
        raise RuntimeError(
            f"TTS_AZURE_VOICE={voice!r} is not the name of a voice (as "
            f"de-DE-SeraphinaMultilingualNeural or "
            f"en-US-Nova:DragonHDLatestNeural).")
    try:
        azure_speech.parse_voices(config.get("TTS_AZURE_VOICES"))
    except ValueError as e:
        raise RuntimeError(
            f"TTS_AZURE_VOICES: {str(e)!r} is not a language and a voice "
            f"that speaks it (as cs=cs-CZ-AntoninNeural).") from None
    region = config.get("AZURE_SPEECH_REGION")
    if not azure_speech.is_region(region):
        raise RuntimeError(
            f"AZURE_SPEECH_REGION={region!r} is not the name of a region "
            f"(as germanywestcentral).")
    prices = config.get("AZURE_SPEECH_PRICING") or {}
    for model in (azure_speech.MODEL, azure_speech.HD_MODEL):
        if model not in prices:
            raise RuntimeError(f"AZURE_SPEECH_PRICING has no row for {model}.")
        name = prices[model]["own_price"]
        if (config.get(name) or 0) < 0:
            raise RuntimeError(f"{name} must be 0 or more.")
    if engine == "azure":
        _validate_speech_key(config, engine, "AZURE_SPEECH_KEY")


def validate_tts_settings(config):
    """Refuse to boot on a speech setting that would fail every spoken
    reply or record it as free (#848): an unknown TTS_ENGINE, a
    TTS_REALTIME_VOICE the Realtime API does not offer, or a
    TTS_REALTIME_MODEL with no REALTIME_SPEECH_PRICING row; for
    ElevenLabs (A.237) an unknown model, a voice that is no id, and, once
    it is the engine, a missing key; for Azure (A.238) the same of its
    voices, region and key. Checked with every engine, so a typo shows
    before production is switched. As with LLM_NAME, a red deploy instead
    of silent failures."""
    from backend.utils.elevenlabs_speech import MODELS as ELEVENLABS_MODELS
    from backend.utils.realtime_speech import REALTIME_VOICES
    engine = config.get("TTS_ENGINE") or "speech"
    if engine not in ("speech", "realtime", "elevenlabs", "azure"):
        raise RuntimeError(
            f"TTS_ENGINE={engine!r} is not 'speech', 'realtime', "
            f"'elevenlabs' or 'azure'.")
    _validate_azure_speech(config, engine)
    model = config.get("TTS_ELEVENLABS_MODEL")
    prices = config.get("ELEVENLABS_SPEECH_PRICING") or {}
    if model not in ELEVENLABS_MODELS or model not in prices:
        raise RuntimeError(
            f"TTS_ELEVENLABS_MODEL={model!r} is not one of: "
            f"{', '.join(m for m in ELEVENLABS_MODELS if m in prices)}.")
    voice = config.get("TTS_ELEVENLABS_VOICE") or ""
    if not (voice.isascii() and voice.isalnum()):
        raise RuntimeError(
            f"TTS_ELEVENLABS_VOICE={voice!r} is not a voice id (letters "
            f"and digits, from the voice's page at ElevenLabs).")
    if (config.get("TTS_ELEVENLABS_USD_PER_1K_CHARS") or 0) < 0:
        raise RuntimeError(
            "TTS_ELEVENLABS_USD_PER_1K_CHARS must be 0 or more.")
    if engine == "elevenlabs":
        _validate_speech_key(config, engine, "ELEVENLABS_API_KEY")
    voice = config.get("TTS_REALTIME_VOICE")
    if voice not in REALTIME_VOICES:
        raise RuntimeError(
            f"TTS_REALTIME_VOICE={voice!r} is not a Realtime API voice: "
            f"{', '.join(REALTIME_VOICES)}.")
    model = config.get("TTS_REALTIME_MODEL")
    prices = config.get("REALTIME_SPEECH_PRICING") or {}
    if model not in prices:
        raise RuntimeError(
            f"TTS_REALTIME_MODEL={model!r} has no REALTIME_SPEECH_PRICING "
            f"row (priced: {', '.join(sorted(prices))}).")
    retries = config.get("TTS_READ_CHECK_RETRIES")
    if retries is not None and int(retries) < 0:
        raise RuntimeError(
            f"TTS_READ_CHECK_RETRIES={retries!r} must be 0 or more.")


def validate_clipper_settings(config):
    """Refuse to boot on a CLIPPER_WEB_STORE_URL that is not an https
    address with a host (the check SENTINEL_SITE gets): the References
    page links to it as the place to install the clipper. Empty is fine:
    the card then says the clipper is not in the Chrome Web Store yet."""
    raw = (config.get("CLIPPER_WEB_STORE_URL") or "").strip()
    if not raw:
        return
    from urllib.parse import urlsplit
    parts = urlsplit(raw)
    if parts.scheme != "https" or not parts.hostname:
        raise RuntimeError(
            "CLIPPER_WEB_STORE_URL must be an https address, or empty.")


_encryption_off_noted = False


def note_encryption_off(environ=None):
    """Write the line about encryption being off to the log, once per
    process (a process builds the app more than once: the web app's
    imports build the Celery app's). Nothing when this instance
    encrypts."""
    global _encryption_off_noted
    from backend.utils.encryption import encryption_off_notice
    notice = encryption_off_notice(environ)
    if notice and not _encryption_off_noted:
        _encryption_off_noted = True
        logging.getLogger(__name__).warning(notice)


def validate_keys(config, environ=None):
    """Refuse to boot without the two keys the data depends on.

    Encryption, in every environment: ENCRYPTION_DISABLED=true is the
    only switch that turns it off (the local and staging Compose files
    and the tests set it), with or without a key name beside it (a key
    name then only serves reads of what was stored encrypted earlier). Where
    it is not turned off, GCP_KMS_KEY_NAME names the key users' writing
    is encrypted with, and the app does not start without it. The
    rule is encryption_choice() in backend/utils/encryption.py, the same
    one every write and read follows afterwards. An instance that starts
    with encryption off writes one fixed line to its log saying so
    (note_encryption_off).

    SECRET_KEY, in production and on staging (DEPLOY_ENV: every
    FLASK_ENV but "development" and "testing"): it signs the sign-in
    cookies and links. It must be set in the env file and differ from
    the placeholder in config.py.

    A missing or placeholder value stops the start, as for LLM_NAME
    below. The messages name the setting, never a value."""
    from backend.config import PLACEHOLDER_SECRET_KEY
    from backend.utils.encryption import encryption_choice
    environ = os.environ if environ is None else environ
    encryption_choice(environ)
    env = (config.get("DEPLOY_ENV") or "production").lower()
    if env in ("development", "testing"):
        return
    key = config.get("SECRET_KEY")
    if not key or key == PLACEHOLDER_SECRET_KEY:
        raise RuntimeError(
            f"SECRET_KEY is not set (FLASK_ENV counts as {env!r}). Set it "
            "in the env file this instance reads; an instance that had "
            "one must get the same value back.")


def validate_model_successors(supported):
    """Refuse to boot on a ``replaced_by`` (the model that takes a retired
    model's place) that does not lead to an active model of the retired
    model's provider, or that is set on an active model: a typo would
    move nobody and say nothing, and another provider's model would move
    users to that provider, which is never acceptable. A replacement that
    is retired itself is followed to its own replacement (as
    llm_nodes.successor_model does). A retired model that could chat
    needs a chat successor, one that could Read a Read successor."""
    for model_id, cfg in supported.items():
        successor = cfg.get("replaced_by")
        if not successor:
            continue
        if not cfg.get("deprecated"):
            raise RuntimeError(
                f"{model_id!r} names replaced_by={successor!r} but is not "
                f"deprecated.")
        seen = {model_id}
        target = supported.get(successor) or {}
        while (target.get("deprecated") and target.get("replaced_by")
               and successor not in seen
               and target.get("provider") == cfg.get("provider")):
            seen.add(successor)
            successor = target["replaced_by"]
            target = supported.get(successor) or {}
        if (not target or target.get("deprecated")
                or target.get("provider") != cfg.get("provider")):
            raise RuntimeError(
                f"{model_id!r}: replaced_by={successor!r} is not an active "
                f"{cfg.get('provider')} model.")
        if cfg.get("chat", True) and not target.get("chat", True):
            raise RuntimeError(
                f"{model_id!r}: replaced_by={successor!r} is read only, "
                f"and {model_id!r} was a chat model.")
        if cfg.get("read") and not target.get("read"):
            raise RuntimeError(
                f"{model_id!r}: replaced_by={successor!r} is not flagged "
                f"'read', and {model_id!r} was a Read model.")


# The settings that name a model: (config key, the variable to set, the
# provider it must be of or None, what it must do: "chat", "read" or
# None). The variable names the boot warning of replace_retired_settings.
MODEL_SETTINGS = (
    ("DEFAULT_LLM_MODEL", "LLM_NAME", None, "chat"),
    ("CHAT_MODEL_ANTHROPIC", "CHAT_MODEL_ANTHROPIC", "anthropic", "chat"),
    ("CHAT_MODEL_OPENAI", "CHAT_MODEL_OPENAI", "openai", "chat"),
    ("READ_DEFAULT_MODEL", "READ_DEFAULT_MODEL", None, "read"),
    ("GLEAN_MODEL_ANTHROPIC", "GLEAN_MODEL_ANTHROPIC", None, "read"),
    ("GLEAN_MODEL_OPENAI", "GLEAN_MODEL_OPENAI", None, "read"),
    ("GLEAN_MODEL_ANTHROPIC_ONLY", "GLEAN_MODEL_ANTHROPIC_ONLY", "anthropic",
     "read"),
    ("GLEAN_MODEL_OPENAI_ONLY", "GLEAN_MODEL_OPENAI_ONLY", "openai", "read"),
    *((key, key, provider, None) for key, provider in PROFILE_MODEL_KEYS),
    *((key, key, None, None) for key in PROFILE_CROSS_PROVIDER_KEYS),
    *((key, key, provider, None) for key, provider in DIGEST_MODEL_KEYS),
)


def retired_model_replacement(supported, model_id):
    """The active model that replaces *model_id* when it is a retired
    (deprecated) model naming one (``replaced_by``, followed while the
    named model is retired too, within its provider); else None."""
    cfg = supported.get(model_id) or {}
    if not cfg.get("deprecated"):
        return None
    seen = {model_id}
    successor = cfg.get("replaced_by")
    while successor and successor not in seen:
        target = supported.get(successor) or {}
        if target.get("provider") != cfg.get("provider"):
            return None
        if not target.get("deprecated"):
            return successor
        seen.add(successor)
        successor = target.get("replaced_by")
    return None


def replace_retired_settings(config, warn):
    """A setting that names a retired model with a replacement runs on
    the replacement, with one warning line naming the variable, the
    retired id and the replacement: a server whose env file still names
    GPT-6 Astra keeps serving (2026-11-24, #793 review). Before this, the
    boot check refused it, and a graceful reload whose new workers refuse
    to boot takes the site down. Only where the replacement fits the
    setting (its provider, chat or Read); anything else is left for the
    checks in validate_default_model to refuse, as before: an unknown id,
    a model of another provider, a retired model without a replacement.
    Returns {config key: (retired id, replacement)}."""
    supported = config.get("SUPPORTED_MODELS") or {}
    replaced = {}
    for key, variable, provider, use in MODEL_SETTINGS:
        model_id = config.get(key)
        successor = retired_model_replacement(supported, model_id)
        if not successor:
            continue
        cfg = supported[successor]
        if ((provider and cfg.get("provider") != provider)
                or (use == "chat" and not cfg.get("chat", True))
                or (use == "read" and not cfg.get("read"))):
            continue
        config[key] = successor
        replaced[key] = (model_id, successor)
        warn(f"{variable}={model_id!r} names a retired model; running on "
             f"its replacement {successor!r}. Set {variable}={successor} "
             f"in the environment to silence this warning.")
    return replaced


# Boot warnings already written by this process: a web or Celery process
# builds the app more than once (backend.celery_app builds its own when a
# route first imports it), and one line per process is enough.
_BOOT_WARNINGS_WRITTEN = set()


def _warn_once(logger):
    def warn(message):
        if message not in _BOOT_WARNINGS_WRITTEN:
            _BOOT_WARNINGS_WRITTEN.add(message)
            logger.warning(message)
    return warn


def validate_default_model(config, warn=None):
    """Refuse to boot on an ``LLM_NAME`` that is not an active (non-
    deprecated) chat (not ``"chat": False``) SUPPORTED_MODELS key, on
    a READ_DEFAULT_MODEL that is not an active read model, or on a
    CHAT_MODEL_<PROVIDER> that is not an active chat model of that
    provider, or on a retired model's replacement that does not fit
    (validate_model_successors). A setting naming a retired model that
    has a replacement is first moved to it, with a warning through *warn*
    (replace_retired_settings), so it boots.

    The keys are the dotted display ids (``claude-opus-4.6``); the API ids
    use dashes (``claude-opus-4-6``). Setting the API id in the env file
    does not fail anywhere visible: every reply route 400s for users with
    no preferred model, and every periodic task (profile seeder, recent
    context, digest) logs a per-user warning and skips — prod ran that way
    for five days on 2026-09-10..15 and once before in May. A boot failure
    turns the typo into a red deploy instead."""
    supported = config.get("SUPPORTED_MODELS") or {}
    validate_model_successors(supported)
    replace_retired_settings(
        config, warn or logging.getLogger("backend").warning)
    model_id = config.get("DEFAULT_LLM_MODEL")
    if model_id in supported:
        # A deprecated default is in no picker and never inherited, so
        # every user without a preference would start on a model the UI
        # cannot show, and the periodic tasks would keep running on it
        # (#355). A read-only model is in no chat picker either, and the
        # default runs every reply and background job (2026-10-02).
        chat_models = ', '.join(
            k for k, v in supported.items()
            if 'provider' in v and not v.get('deprecated')
            and v.get('chat', True))
        if supported[model_id].get("deprecated"):
            raise RuntimeError(
                f"LLM_NAME={model_id!r} is deprecated. Active chat "
                f"models: {chat_models}")
        if not supported[model_id].get("chat", True):
            raise RuntimeError(
                f"LLM_NAME={model_id!r} is read only (\"chat\": False). "
                f"Active chat models: {chat_models}")
        read_default = config.get("READ_DEFAULT_MODEL")
        read_cfg = supported.get(read_default) or {}
        if read_default and (not read_cfg.get("read")
                             or read_cfg.get("deprecated")):
            raise RuntimeError(
                f"READ_DEFAULT_MODEL={read_default!r} is not an active "
                f"model flagged 'read'.")
        # Each provider's default glean model (#435). It may be another
        # provider's model: during Glean's testing both default to
        # GPT-5.6 Luna (Peter, 2026-10-14). A typo here would refuse
        # every glean of that provider's users: a red deploy instead.
        for key in ("GLEAN_MODEL_ANTHROPIC", "GLEAN_MODEL_OPENAI"):
            glean_model = config.get(key)
            cfg = supported.get(glean_model) or {}
            if glean_model and (not cfg.get("read") or cfg.get("deprecated")
                                or not cfg.get("provider")):
                raise RuntimeError(
                    f"{key}={glean_model!r} is not an active model "
                    f"flagged 'read'.")
        # The default Glean model of an account that keeps to one provider
        # (Peter, 2026-12-21): of that provider and nothing else, since
        # Loore must not send such an account's profile to the provider it
        # refused unless the person picks it. Unset on the server, each
        # takes its default (Haiku 5.5, GPT-5.6 Luna).
        for provider, key in (("anthropic", "GLEAN_MODEL_ANTHROPIC_ONLY"),
                              ("openai", "GLEAN_MODEL_OPENAI_ONLY")):
            glean_model = config.get(key)
            cfg = supported.get(glean_model) or {}
            if glean_model and (cfg.get("provider") != provider
                                or not cfg.get("read")
                                or cfg.get("deprecated")):
                raise RuntimeError(
                    f"{key}={glean_model!r} is not an active {provider} "
                    f"model flagged 'read'.")
        # Each provider's default chat model (#487): a saved model no
        # longer offered moves to it. Another provider's model here would
        # move the user to that provider, which is never acceptable.
        for provider, key in (("anthropic", "CHAT_MODEL_ANTHROPIC"),
                              ("openai", "CHAT_MODEL_OPENAI")):
            chat_model = config.get(key)
            cfg = supported.get(chat_model) or {}
            if chat_model and (cfg.get("provider") != provider
                               or cfg.get("deprecated")
                               or not cfg.get("chat", True)):
                raise RuntimeError(
                    f"{key}={chat_model!r} is not an active {provider} "
                    f"chat model. Active chat models: {chat_models}")
        validate_profile_models(config)
        validate_digest_settings(config)
        return
    hint = ""
    dotted = (model_id or "").replace("-", ".")
    for key in supported:
        if key.replace("-", ".") == dotted:
            hint = f" (did you mean {key!r}?)"
            break
    raise RuntimeError(
        f"LLM_NAME={model_id!r} is not a SUPPORTED_MODELS key{hint}. "
        f"Known keys: {', '.join(sorted(supported))}")


# What Sentry may receive. send_default_pii=False only drops cookies, IPs
# and user ids: the SDK still attaches each stack frame's local variables
# and request bodies up to 10 KB, and both can hold decrypted user content
# (an entry being saved, a todo list being merged). Nobody outside the
# user's own session reads their content, so neither is sent.
SENTRY_PRIVACY_OPTIONS = {
    "send_default_pii": False,
    "include_local_variables": False,
    "max_request_body_size": "never",
    "traces_sample_rate": 0.0,   # errors only, no perf tracing
}


def _without_query(url):
    """*url* without its query and fragment, and without the artifact
    name an artifact address carries or the token of an introduction's
    page (mask_addresses)."""
    return mask_addresses(url.split("?", 1)[0].split("#", 1)[0])


def _drop_query_strings(event):
    """Query strings can carry user input (the search box sends its words
    as ?q=), and send_default_pii=False does not remove them: the SDK
    sends the request's query string, the Referer header carries the
    query of the page that made the call, and outgoing-HTTP breadcrumbs
    keep each call's query in `http.query`. All are removed; the paths
    stay, so the route is still identifiable, except the name of an
    artifact, which an artifact address carries in its path, and the
    token of an introduction's page (mask_addresses). (Access-log lines, which hold whole request
    lines, are kept out by ignore_logger in create_app.)"""
    if isinstance(event.get("transaction"), str):
        event["transaction"] = mask_addresses(event["transaction"])
    request_info = event.get("request")
    if isinstance(request_info, dict):
        request_info.pop("query_string", None)
        if isinstance(request_info.get("url"), str):
            request_info["url"] = _without_query(request_info["url"])
        headers = request_info.get("headers")
        if isinstance(headers, dict):
            for name, value in list(headers.items()):
                if name.lower() == "referer" and isinstance(value, str):
                    headers[name] = _without_query(value)
    breadcrumbs = event.get("breadcrumbs")
    if isinstance(breadcrumbs, dict):
        for crumb in breadcrumbs.get("values") or ():
            data = crumb.get("data") if isinstance(crumb, dict) else None
            if isinstance(data, dict):
                data.pop("http.query", None)
                data.pop("http.fragment", None)
                if isinstance(data.get("url"), str):
                    data["url"] = _without_query(data["url"])
                    # A request to an address (the careful reader of the
                    # news glean and Save a link) keeps only its origin:
                    # its path is the page a person saved.
                    data["url"] = _ADDRESS_PATH_RE.sub(r"\1", data["url"])
    return event


# A public address (the careful reader never connects to loopback).
_ADDRESS_PATH_RE = re.compile(
    r"^(https?://(?:(?!127\.)\d{1,3}(?:\.\d{1,3}){3}|\[(?!::1\])[0-9A-Fa-f:.]+\])"
    r"(?::\d+)?)/.*$")


def create_app():
    # Error monitoring (roadmap Phase 0). No-op unless SENTRY_DSN is set.
    sentry_dsn = os.environ.get("SENTRY_DSN")
    if sentry_dsn:
        import sentry_sdk
        from sentry_sdk.integrations.logging import ignore_logger

        # Access-log lines hold each request's full request line and
        # Referer, query strings included. Logged at INFO they become
        # breadcrumbs, and an event captured outside the request scope
        # (gunicorn's own "Error handling request" when a streamed
        # response fails) carries them. Sentry ignores these loggers.
        ignore_logger("gunicorn.access")
        ignore_logger("werkzeug")

        def _before_send(event, hint):
            _drop_query_strings(event)
            # Drop known, expected noise. Match against BOTH the exception text
            # and the log-record message so it's caught regardless of which
            # Sentry path captured it (OpenAI integration, logging, or the
            # Celery task-failure hook).
            exc = (hint.get("exc_info") or (None, None, None))[1]
            rec = hint.get("log_record")
            text = " ".join(filter(None, [
                str(exc) if exc else "",
                rec.getMessage() if rec is not None else "",
            ]))
            # 1) embed_texts intentionally trips the 8191-token limit on
            #    token-dense nodes, catches the 400, and retries at a smaller
            #    char cap — a handled, transient condition.
            if "maximum input length" in text:
                return None
            # A WorkerLostError("…signal 15 (SIGTERM)…") used to follow every
            # deploy and was dropped here as noise. Since #312 a restart lets
            # running tasks finish; a pool process gets SIGTERM only when a
            # task outlives the 90 s drain (scripts/celery-graceful-stop.sh),
            # and that task is lost, so it reports.
            # 2) A call refused for an account reason (#369): every event
            #    about it — task failures, logged exceptions, log lines
            #    tagged with provider_alerts.log_extra — groups into one
            #    issue per cause, whatever the call site.
            try:
                from backend.utils.provider_alerts import apply_fingerprint
                apply_fingerprint(event, exc, rec)
            except Exception:  # never lose an event over grouping
                pass
            # Last, after the checks above have read the raw text: the
            # event keeps each exception's type and stack frames, not its
            # message, and no database values (Peter, 2026-10-20).
            return scrub_sentry_event(event, hint)

        sentry_sdk.init(
            dsn=sentry_dsn,
            environment=os.environ.get("SENTRY_ENVIRONMENT", "production"),
            before_send=_before_send,
            before_breadcrumb=scrub_sentry_breadcrumb,
            **SENTRY_PRIVACY_OPTIONS,
        )

    app = Flask(__name__)
    app.config.from_object(Config)
    # Request bodies: DEFAULT_MAX_BODY_BYTES unless the route allows more
    # (utils/request_size); a larger body gets a JSON 413 before it is
    # read.
    from backend.utils import request_size
    app.request_class = request_size.SizedRequest
    app.config["MAX_CONTENT_LENGTH"] = request_size.DEFAULT_MAX_BODY_BYTES
    app.register_error_handler(413, request_size.too_large_response)
    validate_keys(app.config)
    note_encryption_off()
    validate_default_model(app.config, warn=_warn_once(app.logger))
    validate_tts_settings(app.config)
    validate_clipper_settings(app.config)
    # Payments (#438): never on in production with a sandbox key.
    from backend.utils.subscriptions import (
        check_free_periods_config, check_payments_config)
    _payments_off = check_payments_config(app.config)
    if _payments_off:
        app.logger.error(_payments_off)
    # The Beta's rules before the payment provider is live: they need
    # COHORT_V1 (utils/subscriptions.beta_rules_apply).
    _free_periods_off = check_free_periods_config(app.config)
    if _free_periods_off:
        app.logger.warning(_free_periods_off)

    # Behind nginx: the client address and scheme come from the
    # X-Forwarded-For and X-Forwarded-Proto nginx sets. The host is the Host
    # header nginx sets; X-Forwarded-Host and X-Forwarded-Prefix are not
    # read: the app is served at the root of one host.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0, x_prefix=0)

    # Configure CORS to allow credentials from your frontend
    CORS(app, supports_credentials=True, origins=[app.config.get("FRONTEND_URL")])

    # Initialize extensions:
    db.init_app(app)
    migrate = Migrate(app, db)
    login_manager = LoginManager(app)
    login_manager.login_view = "auth_bp.login"
    # Each sign-in gets an id of its own in its session, so what it made
    # for itself (the iPhone share sheet's tokens, A.171) ends when it signs
    # out (utils/session_tokens). Connecting the same function again, as
    # every create_app does, changes nothing.
    from flask_login import user_logged_in
    from backend.utils.session_tokens import give_sign_in_id
    user_logged_in.connect(give_sign_in_id)

    @login_manager.unauthorized_handler
    def unauthorized():
        if request.path.startswith("/api"):
            # A sign-in of a deleted account also says until when it can
            # be restored (#777).
            from backend.utils.account_deletion import unauthorized_answer
            return unauthorized_answer()
        return redirect(url_for("auth_bp.login"))

    @login_manager.user_loader
    def load_user(user_id):
        # A deleted account in its grace period (#269) loads as nobody:
        # every session and remember cookie stops working at once.
        from backend.utils.account_deletion import session_user
        return session_user(user_id)

    # --------------------------------------------------------------------
    # BLOCK UNAPPROVED USERS
    #
    # If the user is logged in but not approved:
    #   - Allow access to /auth, /static, and /favicon.ico.
    #   - Exempt GET requests to /api/dashboard (for retrieving current user info),
    #     PUT requests to /api/dashboard/user (for updating user info) and the
    #     email flow under /api/dashboard/email (a waitlisted signup leaves
    #     their address before approval).
    #   - For other API requests, return a 403 JSON error.
    #   - For other (HTML) requests, redirect to "/" with the query flag ?alpha=1.
    # While payments are on, only an account the admin blocked or marked as
    # spam is held here (utils/approval.py): every other one is approved on
    # arrival.
    @app.before_request
    def touch_last_seen_hook():
        # Admin Activity tab: who came back, and where they last were.
        if (current_user.is_authenticated and request.path.startswith("/api/")
                and not request.path.startswith("/api/admin")):
            from backend.utils.activity import touch_last_seen
            touch_last_seen(current_user, request.path)

    @app.before_request
    def block_unapproved_users():
        if not current_user.is_authenticated:
            return  # nothing to check

        # `approved`, except, payments off, an account the gate let in by
        # itself while they were on (#697: approval.waiting_again), and,
        # payments on, one held as spam (#713: approval.held_as_spam).
        from backend.utils import approval
        if approval.counts_as_approved(current_user):
            return  # approved users proceed

        # Payments on (#697; Peter, 2026-11-13): nobody waits for approval.
        # An account never approved is approved on its first request and
        # goes on to the trial step (block_accounts_without_subscription
        # below); one the admin blocked or marked as spam is refused here,
        # with its own text. From a day's number of new accounts not
        # prepared in advance, the next one waits for approval as before
        # payments (approval.let_in_at_gate). No-op while payments are off.
        if approval.let_in_at_gate(current_user):
            db.session.commit()
            return

        # Allow access to specific URL prefixes regardless.
        allowed_prefixes = ["/auth", "/static", "/favicon.ico"]
        if any(request.path.startswith(prefix) for prefix in allowed_prefixes):
            return

        # Server-rendered public pages are world-readable by definition —
        # approval is irrelevant there (and /landing must stay reachable
        # or the redirect below would loop).
        if request.endpoint and request.endpoint.startswith("public_pages."):
            return
        # First letters' letter page needs no account (COHORT_V1): its
        # routes, its preview cards included.
        from backend.utils.cohort import open_without_approval
        from backend.utils.introduction_jobs import open_page
        if open_without_approval(request.path) or open_page(request.path):
            return

        # Payments on (#697): an account the admin blocked, or one held as
        # spam (#713), reaches only who it is, its subscription and
        # Stripe's page to cancel it, its data download, the terms and
        # deleting itself (approval.BLOCKED_OPEN).
        if approval.not_active(current_user):
            if approval.open_while_blocked(request.method, request.path):
                return
            return _refuse_unapproved()

        # Exempt endpoints that the frontend needs:
        # Allow GET requests to /api/dashboard to fetch current user info.
        # Allow PUT requests to /api/dashboard/user to update the profile.
        # Allow the email flow (#260): request, confirm, cancel, remove. A
        # waitlisted signup leaves their address on the thank-you page, and
        # Activate & Welcome refuses an account without one. PUT
        # /api/dashboard/user no longer takes an email.
        email_path = request.path.rstrip("/")
        if (request.method == "GET" and request.path.startswith("/api/dashboard")) or \
           (request.method == "PUT" and request.path.startswith("/api/dashboard/user")) or \
           (request.method in ("POST", "DELETE")
                and (email_path == "/api/dashboard/email"
                     or email_path.startswith("/api/dashboard/email/"))) or \
           request.path.startswith("/api/terms"):
            return

        # The public pricing page's numbers, the same for everyone and
        # nothing of any account (routes/pricing; a blocked account has
        # them in approval.BLOCKED_OPEN).
        from backend.utils.subscriptions import is_pricing_request
        if is_pricing_request(request.method, request.path):
            return

        # What a page shown before sign-in needs to know about this
        # server (routes/public_status: the Beta's wording), the same for
        # everyone; a blocked account has it in approval.BLOCKED_OPEN.
        from backend.utils.public_status import is_public_status_request
        if is_public_status_request(request.method, request.path):
            return

        # Deleting the account (#269) is open to every account, waitlisted
        # ones included (Deletion rule; App Store 5.1.1(v)): the request,
        # the emailed link's confirmation, and the restore question. The
        # restore routes act on the offer in the session, not on the
        # signed-in account, so another waitlisted account signed in in the
        # same browser must not block them either.
        account_path = request.path.rstrip("/")
        if (request.method == "POST" and account_path in (
                "/api/account/delete", "/api/account/delete/confirm",
                "/api/account/restore", "/api/account/restore/decline")) or \
           (request.method == "GET" and account_path == "/api/account/restore"):
            return

        return _refuse_unapproved()

    def _refuse_unapproved():
        # For API calls, check if the request expects JSON.
        accept_header = request.headers.get("Accept", "")
        if request.path.startswith("/api") or request.is_json or "application/json" in accept_header:
            # The waiting text, or, payments on, the blocked account's.
            from backend.utils.approval import refusal_body
            return jsonify(refusal_body(current_user)), 403

        # For HTML (or non-JSON) requests, redirect to the landing page with an alpha flag.
        return redirect("/landing?alpha=1")

    # Payments on (#438): an approved account that never had a subscription
    # (and whose plan was not set by hand) reaches only who-am-I, its
    # subscription, the terms and deleting itself; every other /api and
    # /media route answers 402 {"error": "no_subscription"}. No-op while
    # payments are off.
    from backend.utils.subscriptions import block_accounts_without_subscription
    app.before_request(block_accounts_without_subscription)
    # A review account (the level "test"): what it may not do, refused
    # before the view runs (utils/review_account.REFUSED).
    from backend.utils.review_account import refuse_review_account_actions
    app.before_request(refuse_review_account_actions)
    # --------------------------------------------------------------------

    # Initialize Twitter blueprint.
    init_twitter_blueprint(app)

    # Register blueprints.
    from backend.routes.auth import auth_bp
    app.register_blueprint(auth_bp, url_prefix="/auth")

    from backend.routes.nodes import nodes_bp
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")

    from backend.routes.dashboard import dashboard_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")

    # "Delete all my content" (#268).
    from backend.routes.account_data import account_data_bp
    app.register_blueprint(account_data_bp, url_prefix="/api/account")

    # Account deletion and restore (#269).
    from backend.routes.account_deletion import account_deletion_bp
    app.register_blueprint(account_deletion_bp, url_prefix="/api/account")

    from backend.routes.export_data import export_bp
    app.register_blueprint(export_bp, url_prefix="/api")

    from backend.routes.import_data import import_bp
    app.register_blueprint(import_bp, url_prefix="/api")

    from backend.routes.log import log_bp
    app.register_blueprint(log_bp, url_prefix="/api")

    from backend.routes.search import search_bp
    app.register_blueprint(search_bp, url_prefix="/api")

    from backend.routes.terms import terms_bp
    app.register_blueprint(terms_bp, url_prefix="/api/terms")

    from backend.routes.admin import admin_bp
    app.register_blueprint(admin_bp, url_prefix="/api/admin")

    # Admin: pre-fill bundles from the lab (#698).
    from backend.routes.prefill_bundles import prefill_bundles_bp
    app.register_blueprint(prefill_bundles_bp,
                           url_prefix="/api/admin/prefill-bundles")

    from backend.routes.profile import profile_bp
    app.register_blueprint(profile_bp, url_prefix="/api/profile")

    from backend.routes.drafts import drafts_bp
    app.register_blueprint(drafts_bp, url_prefix="/api/drafts")

    from backend.routes.todo import todo_bp
    app.register_blueprint(todo_bp, url_prefix="/api/todo")

    from backend.routes.textmode import textmode_bp
    app.register_blueprint(textmode_bp, url_prefix="/api/textmode")

    from backend.routes.voice import voice_bp
    app.register_blueprint(voice_bp, url_prefix="/api/voice")

    from backend.routes.call import call_bp
    app.register_blueprint(call_bp, url_prefix="/api/call")
    from backend.routes.voices import voices_bp
    app.register_blueprint(voices_bp, url_prefix="/api/voices")

    from backend.routes.read import read_bp
    app.register_blueprint(read_bp, url_prefix="/api/read")

    from backend.routes.github_issues import github_bp
    app.register_blueprint(github_bp, url_prefix="/api/github")

    from backend.routes.feedback import feedback_bp
    app.register_blueprint(feedback_bp, url_prefix="/api/feedback")

    # Upload v1 / Share (dark behind SHARE_V1; routes 404 while off).
    from backend.routes.share import share_bp
    app.register_blueprint(share_bp, url_prefix="/api/share")

    # Share suggestions (dark behind SHARE_SUGGEST_V1; 404 while off).
    from backend.routes.share_suggestions import share_suggestions_bp
    app.register_blueprint(share_suggestions_bp,
                           url_prefix="/api/share-suggestions")

    # The Commons — public forum (#228, same dark flag as the Share family).
    from backend.routes.commons import commons_bp
    app.register_blueprint(commons_bp, url_prefix="/api/commons")

    # Server-rendered public pages: articles, profiles, sitemap, feeds —
    # real HTML for crawlers and no-JS clients. nginx routes /@…, /node/…,
    # /sitemap.xml and the marketing paths here; everything else still
    # goes straight to the static SPA shell.
    from backend.routes.public_pages import public_pages_bp
    app.register_blueprint(public_pages_bp)

    # Circles: sharing with chosen people (dark behind CIRCLES_V1 /
    # CIRCLES_USER_IDS; the routes answer 404 while off for the user).
    from backend.routes.circles import circles_bp
    app.register_blueprint(circles_bp, url_prefix="/api/circles")

    # What the person asked for, and the private copy to try a fix in
    # (FIX_REQUESTS_V1; routes 404 while off).
    from backend.routes.fix_requests import fix_requests_bp
    app.register_blueprint(fix_requests_bp, url_prefix="/api/fix-requests")

    # Dev-update channel: changelog + notifications + polls (#207).
    from backend.routes.updates import updates_bp
    app.register_blueprint(updates_bp, url_prefix="/api/updates")

    # Inbound webhooks (GitHub issue-close → fix_ready notification;
    # Stripe subscription events, #438).
    from backend.routes.webhooks import webhooks_bp
    app.register_blueprint(webhooks_bp, url_prefix="/api/webhooks")

    # The signed-in user's subscription (#438): 404 unless PAYMENTS_ENABLED.
    from backend.routes.billing import billing_bp
    app.register_blueprint(billing_bp, url_prefix="/api/billing")

    # The public pricing page's numbers: 404 unless the Beta's rules apply
    # (FREE_PERIODS_ENABLED or PAYMENTS_ENABLED); open to everyone, signed
    # out or in.
    from backend.routes.pricing import pricing_bp
    app.register_blueprint(pricing_bp, url_prefix="/api/pricing")

    # What a page shown before sign-in needs to know about this server
    # (the Beta's wording); open to everyone, signed out or in.
    from backend.routes.public_status import public_status_bp
    app.register_blueprint(public_status_bp, url_prefix="/api/public")

    # The invite (#439): 404 unless payments and referrals are on.
    from backend.routes.referrals import referrals_bp
    app.register_blueprint(referrals_bp, url_prefix="/api/referrals")

    # AI preferences folded into the artifact model (#158 Slice 5): managed via
    # the generic /api/artifacts CRUD (kind="ai_preferences"); the dedicated
    # /api/ai-preferences blueprint was removed.

    from backend.routes.artifacts import artifacts_bp
    app.register_blueprint(artifacts_bp, url_prefix="/api/artifacts")

    # A Home page of one's own (OWN_HOME_V1; routes 404 while off).
    from backend.routes.own_home import own_home_bp
    app.register_blueprint(own_home_bp, url_prefix="/api/own-home")

    # Write tool calls waiting for the user's approval (Peter, 2026-11-12).
    from backend.routes.tool_approvals import tool_approvals_bp
    app.register_blueprint(tool_approvals_bp,
                           url_prefix="/api/tool-approvals")

    from backend.routes.external import external_bp
    app.register_blueprint(external_bp, url_prefix="/api/external")

    from backend.routes.errands import errands_bp
    app.register_blueprint(errands_bp, url_prefix="/api/errands")

    from backend.routes.prompts import prompts_bp
    app.register_blueprint(prompts_bp, url_prefix="/api/prompts")

    # Your year (dark behind YEAR_V1; every route answers 404 while it is
    # off).
    from backend.routes.year import year_bp
    app.register_blueprint(year_bp, url_prefix="/api/year")

    # First letters (experiment, dark behind COHORT_V1; every route
    # answers 404 while it is off): the public letter page and its preview
    # cards, the invited person's own routes and the founder's admin
    # routes.
    from backend.routes.cohort import (
        cohort_admin_bp, cohort_bp, invitation_bp)
    from backend.routes.letter_cards import letter_cards_bp
    app.register_blueprint(invitation_bp, url_prefix="/api/invitation")
    app.register_blueprint(letter_cards_bp, url_prefix="/api/invitation")
    app.register_blueprint(cohort_bp, url_prefix="/api/cohort")
    app.register_blueprint(cohort_admin_bp, url_prefix="/api/admin/cohorts")
    # The letter screen (COHORT_V1): drafts of letters from prepared
    # material, under the founder's cohorts.
    from backend.routes.letter_drafts import letter_drafts_bp
    app.register_blueprint(letter_drafts_bp, url_prefix="/api/admin/cohorts")
    # Its reading record (routes/letter_tracking, also 404 while off).
    from backend.routes.letter_tracking import letter_tracking_bp
    app.register_blueprint(letter_tracking_bp, url_prefix="/api")
    # Introductions (INTRODUCTIONS_V1; every route answers 404 while it is
    # off): the user's page, and the page of the person written to.
    from backend.routes.introductions import (
        introduction_page_bp, introductions_bp)
    app.register_blueprint(introductions_bp, url_prefix="/api/introductions")
    app.register_blueprint(introduction_page_bp,
                           url_prefix="/api/introductions/page")
    # The same switch: the Intentions page's buttons (this is mine, delete,
    # publish).
    from backend.routes.intentions import intentions_bp
    app.register_blueprint(intentions_bp, url_prefix="/api/intentions")
    # The free period that starts per person, in a dialog (#849; 404 while
    # COHORT_V1 is off, its only source so far).
    from backend.routes.free_period import free_period_bp
    app.register_blueprint(free_period_bp, url_prefix="/api/free-period")

    # --------------------------------------------------------------------
    # Voice‑mode media blueprint – serves audio files in dev & tests.
    # --------------------------------------------------------------------
    from backend.routes.media import media_bp
    app.register_blueprint(media_bp, url_prefix="/media")

    # --------------------------------------------------------------------
    # SSE (Server-Sent Events) blueprint – real-time streaming updates.
    # --------------------------------------------------------------------
    from backend.routes.sse import sse_bp
    app.register_blueprint(sse_bp, url_prefix="/api/sse")

    # Per-user spend cap: any HTTP path that tries to create an LLM
    # placeholder for a blocked user raises SpendCapExceeded; surface it as
    # the standard 402 payload so the frontend shows the spend-cap banner.
    from backend.utils.spend import SpendCapExceeded

    @app.errorhandler(SpendCapExceeded)
    def _handle_spend_cap(_exc):
        from flask_login import current_user
        from backend.utils.spend import spend_cap_response
        return spend_cap_response(current_user)

    # Payments on (#438): a reply for an account without AI replies (no
    # subscription, or one that ended) raises SubscriptionRequired in
    # create_llm_placeholder before any write; any route that lets it
    # escape answers 402 {"error": "subscription_required", "message"}.
    # Whatever the route flushed before the call is not kept.
    from backend.utils.subscriptions import SubscriptionRequired

    @app.errorhandler(SubscriptionRequired)
    def _handle_subscription_required(exc):
        from flask import jsonify as _jsonify
        from backend.extensions import db
        db.session.rollback()
        return _jsonify({"error": getattr(exc, "code",
                                          "subscription_required"),
                         "message": exc.message}), 402

    # A reply (or a Voice turn) where AI may not read: create_llm_placeholder
    # raises AIUsageRefused before any write. Routes answer it themselves
    # where they keep the user's entry; any that lets it escape gets the
    # same 403 {"error", "code": "ai_usage_none", "scope"}.
    from backend.utils.llm_nodes import AIUsageRefused

    @app.errorhandler(AIUsageRefused)
    def _handle_ai_usage_refused(exc):
        from backend.utils.llm_nodes import ai_usage_refused_response
        return ai_usage_refused_response(exc)

    # A reply that is not a read, asked for on a read-only model:
    # create_llm_placeholder raises ReadOnlyModelRefused before any write
    # (the reply is never moved to another model, 2026-10-02). Routes that
    # let it escape get 400 {"error", "code": "model_read_only", "model"},
    # and whatever they flushed before the call is not kept.
    from backend.utils.llm_nodes import ReadOnlyModelRefused

    @app.errorhandler(ReadOnlyModelRefused)
    def _handle_read_only_model(exc):
        from backend.extensions import db
        from backend.utils.llm_nodes import read_only_model_response
        db.session.rollback()
        return read_only_model_response(exc)

    # A reply whose prompt would be over THREAD_PROMPT_TOKEN_LIMIT (#648):
    # create_llm_placeholder raises ThreadTooLong before any write. Routes
    # that keep the user's entry answer it themselves; any that lets it
    # escape gets 409 {"error", "code": "thread_too_long"}, and whatever it
    # flushed before the call is not kept (nothing to keep without the
    # reply: a Glean's prompt node, a Voice prompt node).
    from backend.utils.thread_size import ThreadTooLong

    @app.errorhandler(ThreadTooLong)
    def _handle_thread_too_long(exc):
        from backend.extensions import db
        from backend.utils.thread_size import thread_too_long_response
        db.session.rollback()
        return thread_too_long_response(exc)

    # A reply while the account already has MAX_REPLIES_IN_PROGRESS replies
    # waiting or being written: create_llm_placeholder raises TooManyReplies
    # before the reply is written. Routes that keep the user's entry answer
    # it themselves; any that lets it escape gets 429 {"error", "code":
    # "too_many_replies"}, and whatever it flushed before the call is not
    # kept (a Glean's prompt node).
    from backend.utils.llm_nodes import TooManyReplies

    @app.errorhandler(TooManyReplies)
    def _handle_too_many_replies(exc):
        from backend.extensions import db
        from backend.utils.llm_nodes import too_many_replies_response
        db.session.rollback()
        return too_many_replies_response(exc)

    # --------------------------------------------------------------------
    # Health checks – liveness/readiness for monitoring (no auth).
    # --------------------------------------------------------------------
    from backend.routes.health import health_bp
    app.register_blueprint(health_bp)
    # Also under /api so the checks are reachable through the public
    # nginx proxy (which only forwards /api, /auth, /media to Flask).
    app.register_blueprint(health_bp, url_prefix="/api", name="health_api_bp")

    # Register CLI commands
    from backend.init_db import (
        init_db_command, backfill_human_owner_command,
    )
    app.cli.add_command(init_db_command)
    app.cli.add_command(backfill_human_owner_command)
    from backend.pgvector_cli import (
        pgvector_compare_command, pgvector_enable_command,
    )
    app.cli.add_command(pgvector_enable_command)
    app.cli.add_command(pgvector_compare_command)
    from backend.billing_cli import (
        alpha_free_month_command, alpha_to_waiting_list_command,
        stripe_forget_customer_command, stripe_sync_catalog_command)
    app.cli.add_command(stripe_sync_catalog_command)
    app.cli.add_command(alpha_free_month_command)
    app.cli.add_command(alpha_to_waiting_list_command)
    app.cli.add_command(stripe_forget_customer_command)
    from backend.unclaimed_cli import unclaimed_accounts_command
    app.cli.add_command(unclaimed_accounts_command)
    from backend.activity_cli import artifact_names_cleanup_command
    app.cli.add_command(artifact_names_cleanup_command)
    from backend.references_cli import external_references_on_command
    app.cli.add_command(external_references_on_command)
    from backend.voices_cli import voice_samples_command
    app.cli.add_command(voice_samples_command)
    from backend.news_cli import (
        news_fetch_command, news_sentinel_fetch_command,
        news_sentinel_login_command, news_sentinel_logout_command)
    app.cli.add_command(news_fetch_command)
    app.cli.add_command(news_sentinel_login_command)
    app.cli.add_command(news_sentinel_logout_command)
    app.cli.add_command(news_sentinel_fetch_command)
    from backend.introductions_cli import introductions_pool_group
    app.cli.add_command(introductions_pool_group)
    from backend.dependency_check_cli import dependency_check_command
    app.cli.add_command(dependency_check_command)
    from backend.review_account_cli import review_account_command
    app.cli.add_command(review_account_command)
    from backend.fix_requests_cli import fix_requests_command
    app.cli.add_command(fix_requests_command)

    try:
        from experiments.prompt_rct.run_rct import rct_cli
        app.cli.add_command(rct_cli)
    except ImportError:
        pass  # experiments not available (e.g. Docker/staging)

    return app
