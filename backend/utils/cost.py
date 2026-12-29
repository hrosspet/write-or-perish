"""
Cost calculation utilities for API usage tracking.

All costs are in microdollars (1 USD = 1,000,000 microdollars) to avoid
floating-point precision issues while supporting sub-cent costs.
"""
from flask import current_app


# Prompt-caching multipliers on the input price (#187, #241, #286):
# cache reads bill at 0.1x, cache writes at 1.25x — the same write
# premium on both providers (Anthropic 5-min TTL creation; OpenAI
# GPT-5.6+ cache writes). A model entry may override either via
# "cache_read_multiplier" (Fable 5.1 reads at 0.025x, Opus 5.5 and
# Sonnet 5.5 at 0.05x, per the Anthropic pricing page) /
# "cache_write_multiplier".
CACHE_READ_MULTIPLIER = 0.1
CACHE_WRITE_MULTIPLIER = 1.25

# X API v2 pay-per-use, per returned resource (docs.x.com pricing, 2026-08):
# post reads $0.005 (retweets included — see x_api.iter_user_tweets for
# why we can't exclude them server-side), user reads $0.010. There is no
# flat per-request price any more (#271): a bookmarks page costs
# len(page) * POST, and the /users/me call on connect is one USER read.
# The admin "Pre-fill from X" logs one APICostLog row per pull
# (posts * POST + 1 USER) and one per Check.
X_POST_READ_COST_MICRODOLLARS = 5000
X_USER_READ_COST_MICRODOLLARS = 10000

# OpenAI text-embedding-3-small: $0.02/MTok, i.e. 0.02 microdollars per
# token-millionth — used as (tokens * price) since the million factors
# cancel (same convention as calculate_llm_cost_microdollars).
EMBEDDING_PRICE_PER_MTOK = 0.02


def calculate_llm_cost_microdollars(model_id, input_tokens, output_tokens,
                                    batch=False, cache_read_tokens=0,
                                    cache_write_tokens=0,
                                    cached_input_tokens=0,
                                    cache_write_subset_tokens=0):
    """
    Calculate LLM API cost in microdollars.

    Formula: input_tokens * input_price_per_mtok + output_tokens * output_price_per_mtok
    (the million factors in microdollars and per-million-token pricing cancel out)

    Anthropic (#187): input_tokens must be the UNCACHED portion (what the
    provider reports in usage.input_tokens); cache reads/writes are passed
    separately and billed at their multipliers.

    OpenAI (#189): cached_input_tokens is the cached SUBSET of
    input_tokens (usage.input_tokens_details.cached_tokens), billed at
    the model's cached_input_multiplier (default 0.5). Fixes the prior
    over-count where the auto-cache discount was ignored.

    OpenAI (#286): cache_write_subset_tokens is likewise a SUBSET of
    input_tokens (usage.input_tokens_details.cache_write_tokens, GPT-5.6
    and later) billed at the write premium. Both subsets are taken out
    of the full-price remainder — passing the OpenAI write count through
    the Anthropic-style (disjoint) cache_write_tokens parameter would
    bill those tokens twice (1.0x inside input_tokens + 1.25x on top).

    batch=True applies the Batch API discount (~50% of synchronous pricing,
    issue #173). Long-context multipliers still apply to the per-call input
    before the discount.
    """
    config = current_app.config["SUPPORTED_MODELS"].get(model_id)
    if not config:
        return 0
    input_price = config.get("input_price_per_mtok", 0)
    output_price = config.get("output_price_per_mtok", 0)
    threshold = config.get("long_context_threshold")
    total_prompt = input_tokens + cache_read_tokens + cache_write_tokens
    if threshold and total_prompt > threshold:
        input_price *= config.get("long_context_input_multiplier", 1)
        output_price *= config.get("long_context_output_multiplier", 1)
    cached_subset = min(cached_input_tokens or 0, input_tokens)
    write_subset = min(cache_write_subset_tokens or 0,
                       input_tokens - cached_subset)
    ordinary = input_tokens - cached_subset - write_subset
    cached_multiplier = config.get("cached_input_multiplier", 0.5)
    cache_read_multiplier = config.get(
        "cache_read_multiplier", CACHE_READ_MULTIPLIER)
    cache_write_multiplier = config.get(
        "cache_write_multiplier", CACHE_WRITE_MULTIPLIER)
    cost = (ordinary * input_price
            + cached_subset * input_price * cached_multiplier
            + write_subset * input_price * cache_write_multiplier
            + cache_read_tokens * input_price * cache_read_multiplier
            + cache_write_tokens * input_price * cache_write_multiplier
            + output_tokens * output_price)
    if batch:
        cost *= 0.5
    return round(cost)


def _response_counters(response):
    """The token counters a provider response dict (LLMProvider.get_completion
    / llm_batch result) may carry, as calculate_llm_cost_microdollars's
    keyword names, 0 when absent. Anthropic reports cache_read_tokens /
    cache_write_tokens, OpenAI cached_input_tokens /
    cache_write_subset_tokens; the other pair is always 0."""
    def get(key):
        return response.get(key, 0) or 0
    return {
        "input_tokens": get("input_tokens"),
        "output_tokens": get("output_tokens"),
        "cache_read_tokens": get("cache_read_input_tokens"),
        "cache_write_tokens": get("cache_creation_input_tokens"),
        "cached_input_tokens": get("cached_tokens"),
        "cache_write_subset_tokens": get("cache_write_subset_tokens"),
    }


def llm_cost_from_response(model_id, response, batch=None):
    """calculate_llm_cost_microdollars fed from a provider response dict
    (LLMProvider.get_completion / llm_batch result): picks up every cache
    counter the provider reported so single-shot pipeline calls (profile,
    recent context, todo merge, ...) price cache reads and writes the
    same way conversation turns do. batch=None reads the dict's own
    "batch" flag."""
    return calculate_llm_cost_microdollars(
        model_id,
        batch=bool(response.get("batch")) if batch is None else batch,
        **_response_counters(response),
    )


def llm_cost_log_fields(model_id, response, batch=None):
    """The APICostLog token + cost columns for one model call, from the
    provider response dict — the ONE place the two providers' counters
    are folded into the unified column semantics (#187/#189/#286):

    input_tokens       = full prompt size. Anthropic reports the uncached
                         portion, so its cache reads + writes complete it;
                         OpenAI's input_tokens is already the full prompt.
    cache_read_tokens  = input SERVED from cache: Anthropic cache reads +
                         OpenAI cached_tokens (one of the two is always 0).
    cache_write_tokens = input WRITTEN to cache: Anthropic cache creation
                         + the OpenAI write subset (likewise).
    cost_microdollars  = llm_cost_from_response.

    Spread into APICostLog(...) so every call site (conversation turns,
    cache warm, profile, digest, poll draft, ...) fills the same columns
    the same way; the admin hit-rate (served / full prompt input) then
    holds for any request_type."""
    c = _response_counters(response)
    return {
        "input_tokens": (c["input_tokens"] + c["cache_read_tokens"]
                         + c["cache_write_tokens"]),
        "output_tokens": c["output_tokens"],
        "cache_read_tokens": c["cache_read_tokens"] + c["cached_input_tokens"],
        "cache_write_tokens": (c["cache_write_tokens"]
                               + c["cache_write_subset_tokens"]),
        "cost_microdollars": llm_cost_from_response(
            model_id, response, batch=batch),
    }


def calculate_audio_cost_microdollars(model_id, duration_seconds):
    """
    Calculate audio API cost in microdollars from duration.

    Uses per-minute pricing since TTS/STT APIs don't return token counts.
    """
    pricing = current_app.config.get("AUDIO_PRICING", {}).get(model_id)
    if not pricing:
        current_app.logger.warning(
            "No per-minute price for %s: its cost is recorded as 0", model_id)
        return 0
    price_per_min = pricing["price_per_minute_usd"]
    return round(duration_seconds / 60 * price_per_min * 1_000_000)


def realtime_usage_tokens(usage):
    """The token counts of a Realtime response's ``usage`` (response.done):
    {text_in, cached_text_in, audio_in, cached_audio_in, text_out,
    audio_out}. Cached input is part of the input counts; reasoning
    tokens are part of the text output (measured 2026-12-09: text +
    audio output = output_tokens)."""
    usage = usage or {}
    inp = usage.get("input_token_details") or {}
    out = usage.get("output_token_details") or {}
    cached = inp.get("cached_tokens_details") or {}
    text_in = int(inp.get("text_tokens") or 0)
    audio_in = int(inp.get("audio_tokens") or 0)
    if not inp and usage.get("input_tokens"):
        text_in = int(usage["input_tokens"])
    cached_text = int(cached.get("text_tokens") or 0)
    cached_audio = int(cached.get("audio_tokens") or 0)
    if not cached and inp.get("cached_tokens"):
        cached_text = int(inp["cached_tokens"])
    text_out = int(out.get("text_tokens") or 0)
    audio_out = int(out.get("audio_tokens") or 0)
    if not out and usage.get("output_tokens"):
        text_out = int(usage["output_tokens"])
    return {"text_in": text_in, "cached_text_in": min(cached_text, text_in),
            "audio_in": audio_in, "cached_audio_in": min(cached_audio, audio_in),
            "text_out": text_out, "audio_out": audio_out}


def calculate_elevenlabs_speech_cost_microdollars(model_id, chars,
                                                  credits=None):
    """The cost of one ElevenLabs request (A.237): the characters sent
    times the model's price per 1,000 (ELEVENLABS_SPEECH_PRICING, or
    TTS_ELEVENLABS_USD_PER_1K_CHARS for a plan with another price). With
    *credits*, what ElevenLabs says it charged, that amount counts. Raises
    KeyError for a model with no price row, so no request is ever recorded
    as free (validate_tts_settings)."""
    row = current_app.config["ELEVENLABS_SPEECH_PRICING"][model_id]
    usd = (current_app.config.get("TTS_ELEVENLABS_USD_PER_1K_CHARS")
           or row["usd_per_1k_chars"])
    if credits:
        chars = credits / row["credits_per_char"]
    return round(chars * usd / 1000 * 1_000_000)


def calculate_azure_speech_cost_microdollars(model_id, chars):
    """The cost of one Azure Speech request (A.238): its billed characters
    (utils/azure_speech.ssml) times the price per million of its kind of
    voice (AZURE_SPEECH_PRICING, or the setting the row names). Raises
    KeyError for a model with no price row, so no request is ever recorded
    as free (validate_tts_settings)."""
    row = current_app.config["AZURE_SPEECH_PRICING"][model_id]
    usd = (current_app.config.get(row["own_price"])
           or row["usd_per_1m_chars"])
    return round(chars * usd)


def calculate_realtime_speech_cost_microdollars(model_id, usage):
    """The cost of one Realtime speech response from the tokens it
    reported (REALTIME_SPEECH_PRICING). Raises KeyError for a model with
    no price row, so a reading is never recorded as free: the boot check
    (validate_tts_settings) keeps that from happening with the setting."""
    prices = current_app.config["REALTIME_SPEECH_PRICING"][model_id]
    t = realtime_usage_tokens(usage)
    usd = ((t["text_in"] - t["cached_text_in"]) * prices["text_input_per_mtok"]
           + t["cached_text_in"] * prices["cached_text_input_per_mtok"]
           + (t["audio_in"] - t["cached_audio_in"])
           * prices["audio_input_per_mtok"]
           + t["cached_audio_in"] * prices["cached_audio_input_per_mtok"]
           + t["text_out"] * prices["text_output_per_mtok"]
           + t["audio_out"] * prices["audio_output_per_mtok"]) / 1_000_000
    return round(usd * 1_000_000)
