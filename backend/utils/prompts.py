import hashlib
import os

PROMPT_DEFAULTS = {
    'reflect': {'title': 'Reflect', 'file': 'reflect.txt', 'hidden': True},
    'orient': {'title': 'Orient', 'file': 'orient.txt', 'hidden': True},
    'profile_generation': {
        'title': 'Profile Generation', 'file': 'profile_generation.txt',
    },
    'profile_update': {
        'title': 'Profile Update', 'file': 'profile_update.txt',
    },
    'profile_integration': {
        'title': 'Profile Integration', 'file': 'profile_integration.txt',
    },
    'narrative_detection': {
        'title': 'Narrative Detection', 'file': 'narrative_detection.txt',
    },
    'letter_from_the_future': {
        'title': 'Letter from the Future',
        'file': 'letter_from_the_future.txt',
    },
    'orient_apply_todo': {
        'title': 'Apply to Todo',
        'file': 'orient_apply_todo.txt',
    },
    'voice': {
        'title': 'Voice Mode',
        'file': 'agentic.txt',
    },
    'textmode': {
        'title': 'Text Mode',
        'file': 'agentic.txt',
    },
    # Community Archive reading (PoC, 2026-09-13), called Glean since
    # #435: the prompt carries {ca_tweets}; the prompts page lists these
    # for admins only (`admin`). 'read' roots a fresh thread on the
    # profile and intentions alone (admin experiments); 'read_thread' is
    # attached under an existing thread and reads the archive against it
    # (every glean). The titles are what the thread page shows on the
    # prompt node, also for versions saved under the old titles.
    'read': {
        'title': 'Glean from your profile',
        'file': 'read.txt',
        'admin': True,
    },
    'read_thread': {
        'title': 'Glean',
        'file': 'read_thread.txt',
        'admin': True,
    },
    # The news glean (NEWS_GLEAN_V1, experimental; utils/news_glean.py):
    # attached under an existing thread by "Glean news", it carries
    # {news_items} in place of {ca_tweets}. Admins only, like the others.
    'read_news': {
        'title': 'Glean news',
        'file': 'read_news.txt',
        'admin': True,
        'flag': 'NEWS_GLEAN_V1',
    },
    # The first, broad step of a two-step news glean (NEWS_GLEAN_STEPS =
    # 2): its instructions replace read_news's for that step; the profile,
    # intentions and list sections are read_news's own.
    'read_news_shortlist': {
        'title': 'Glean news: shortlist',
        'file': 'read_news_shortlist.txt',
        'admin': True,
        'flag': 'NEWS_GLEAN_V1',
    },
    # The scoring first step (NEWS_GLEAN_STEP1 = "score", the default):
    # every article of the day scored 1-10 in batches.
    'read_news_score': {
        'title': 'Glean news: scores',
        'file': 'read_news_score.txt',
        'admin': True,
        'flag': 'NEWS_GLEAN_V1',
    },
    # The World risks glean (NEWS_GLEAN_V1; utils/world_risks.py): the
    # Sentinel monitor's digest in place of the news, {world_risks} in
    # place of {news_items}, and its own scoring first step.
    'read_world_risks': {
        'title': 'Glean World risks',
        'file': 'read_world_risks.txt',
        'admin': True,
        'flag': 'NEWS_GLEAN_V1',
    },
    'read_world_risks_score': {
        'title': 'Glean World risks: scores',
        'file': 'read_world_risks_score.txt',
        'admin': True,
        'flag': 'NEWS_GLEAN_V1',
    },
    # First letters (experiment, COHORT_V1; utils/first_reflection.py): the
    # prompt of the private reflection an invited person starts from their
    # letter, a prompt of its own (not the agentic one, no tools), with
    # {founder_name} and {invitation_letter} filled in when its thread is
    # made; {user_profile} and {user_intentions} are the prompt layer's.
    # Listed on the Prompts page only for a founder and invited people
    # (`cohort`). An invited person sees and edits their own filled prompt
    # like any other prompt (Peter, 2026-12-18; routes/prompts.py); the
    # founder reads the template there and cannot change it.
    'cohort_first_reflection': {
        'title': 'First reflection',
        'file': 'cohort_first_reflection.txt',
        'cohort': True,
    },
}

PROMPTS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts"
)


def load_default_prompt(prompt_key):
    """Load prompt content from the file system."""
    meta = PROMPT_DEFAULTS.get(prompt_key)
    if not meta:
        return None
    path = os.path.join(PROMPTS_DIR, meta['file'])
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def default_prompt_hash(prompt_key):
    """Return SHA-256 hex digest of the file default for *prompt_key*."""
    content = load_default_prompt(prompt_key)
    if not content:
        return None
    return hashlib.sha256(content.encode()).hexdigest()


def is_loores_prompt(prompt_key, prompt=None, text=None):
    """Whether Loore wrote a session's instructions, or the person did
    (the page names whose they are).

    *prompt* is the version the entry is linked to; without one (the text
    was changed for that thread) *text* is what the entry holds. A version
    made from the default is Loore's. One the person saved or restored is
    theirs, unless its text is one of Loore's after all: the default of
    today, or an earlier one, which a restore copies as it is stored."""
    from backend.models import UserPrompt
    from backend.utils.cohort import PERSON_PROMPT_WRITERS
    if prompt is not None:
        if prompt.generated_by not in PERSON_PROMPT_WRITERS:
            return True
        text = prompt.get_content()
    if (text or "").strip() == (load_default_prompt(prompt_key) or "").strip():
        return True
    return prompt is not None and UserPrompt.query.filter(
        UserPrompt.user_id == prompt.user_id,
        UserPrompt.prompt_key == prompt.prompt_key,
        UserPrompt.generated_by.notin_(PERSON_PROMPT_WRITERS),
        UserPrompt.content == prompt.content,
    ).first() is not None


def get_user_prompt_record(user_id, prompt_key):
    """Get the UserPrompt ORM row for a feature, creating from default if needed.

    Returns the exact version row (for FK assignment). If the latest DB row
    was created via "default" and the file default has since changed, creates
    a new row with the updated content.
    """
    from backend.models import UserPrompt
    from backend.extensions import db

    prompt = UserPrompt.query.filter_by(
        user_id=user_id, prompt_key=prompt_key
    ).order_by(UserPrompt.created_at.desc()).first()

    if prompt:
        if prompt.generated_by == "default":
            current_hash = default_prompt_hash(prompt_key)
            if current_hash and prompt.based_on_default_hash != current_hash:
                # File default changed — create a new row with updated content
                meta = PROMPT_DEFAULTS.get(prompt_key, {})
                new_content = load_default_prompt(prompt_key)
                new_prompt = UserPrompt(
                    user_id=user_id,
                    prompt_key=prompt_key,
                    title=meta.get('title', prompt_key),
                    generated_by="default",
                    based_on_default_hash=current_hash,
                )
                new_prompt.set_content(new_content)
                db.session.add(new_prompt)
                db.session.flush()
                return new_prompt
        return prompt

    # No DB row — create one from the file default
    content = load_default_prompt(prompt_key)
    if not content:
        return None
    meta = PROMPT_DEFAULTS.get(prompt_key, {})
    new_prompt = UserPrompt(
        user_id=user_id,
        prompt_key=prompt_key,
        title=meta.get('title', prompt_key),
        generated_by="default",
        based_on_default_hash=default_prompt_hash(prompt_key),
    )
    new_prompt.set_content(content)
    db.session.add(new_prompt)
    db.session.flush()
    return new_prompt


def get_user_prompt(user_id, prompt_key):
    """Get user's active prompt for a feature, or load the file default.

    If the latest DB row was created via "default" (i.e. the user accepted the
    default without customising) and the file default has since changed, return
    the updated file default instead of the stale DB content.
    """
    from backend.models import UserPrompt
    prompt = UserPrompt.query.filter_by(
        user_id=user_id, prompt_key=prompt_key
    ).order_by(UserPrompt.created_at.desc()).first()
    if prompt:
        if prompt.generated_by == "default":
            current_hash = default_prompt_hash(prompt_key)
            if current_hash and prompt.based_on_default_hash != current_hash:
                return load_default_prompt(prompt_key)
        return prompt.get_content()
    return load_default_prompt(prompt_key)
