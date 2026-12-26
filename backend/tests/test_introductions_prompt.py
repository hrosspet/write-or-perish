"""What Loore knows of Introductions in a conversation (utils/share_
guidance): one paragraph in the prompt of an account that has them, and
not a byte more in anybody else's.

The harness is test_references_digest_off_prompt's: the real generation
loop with a scripted provider and a stand-in for the render cache.
"""
import pytest

import backend.utils.prompt_cache as prompt_cache
from backend.tests.test_prewarm_wait import _FakeRedis
from backend.tests.test_references_digest_off_prompt import (
    _render_keys, _turn,
)
from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _build_chain, _llm_task_mod,
)
from backend.extensions import db as _db
from backend.utils.share_guidance import (
    INTRODUCTIONS_GUIDANCE_TEXT, SHARE_GUIDANCE_TEXT,
)

PROMPT = "You are Loore.\n\nArtifacts:\n\n{share_guidance}\n\n## Next"


@pytest.fixture
def session(app, monkeypatch):  # noqa: F811
    redis = _FakeRedis()
    monkeypatch.setattr(prompt_cache, "_client", lambda config: redis)
    alice, system, _, node = _build_chain("textmode")
    system.get_artifact("prompt").set_content(PROMPT)
    system.set_content(PROMPT)
    _db.session.commit()
    config = _llm_task_mod.flask_app.config
    before = dict(config)
    config.update(SHARE_V1=True, INTRODUCTIONS_V1=False,
                  INTRODUCTIONS_FOR_ALL=False, INTRODUCTIONS_USER_IDS=set())
    yield alice, system, node, config, redis
    config.clear()
    config.update(before)


@pytest.mark.parametrize("sharing", [True, False])
def test_only_an_account_that_has_them_reads_of_them(session, sharing):
    alice, system, node, config, redis = session
    alice.public_sharing_enabled = sharing
    _db.session.commit()
    share = SHARE_GUIDANCE_TEXT if sharing else ""

    def sent():
        text, _ = _turn(alice, node, "textmode")
        # The pre-warm's render is the same, or its cache would be lost.
        assert text == _llm_task_mod.render_system_message(system, alice.id)
        return text.split("Artifacts:\n\n", 1)[1]

    assert sent() == f"{share}\n\n## Next"
    keys = _render_keys(redis)
    # The feature is on, for others.
    config.update(INTRODUCTIONS_V1=True, INTRODUCTIONS_USER_IDS={alice.id + 9})
    assert sent() == f"{share}\n\n## Next"
    assert _render_keys(redis) == keys
    config["INTRODUCTIONS_USER_IDS"] = {alice.id}
    both = "\n\n".join(t for t in (share, INTRODUCTIONS_GUIDANCE_TEXT) if t)
    assert sent() == f"{both}\n\n## Next"
    # Turned off again, no older render is served.
    config["INTRODUCTIONS_V1"] = False
    assert sent() == f"{share}\n\n## Next"


def test_the_paragraph_names_the_page_as_it_is():
    """The words on the page and in the menu, and what is never promised."""
    import pathlib
    web = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "src"
    if not web.is_dir():
        pytest.skip("no web source here")
    menu = (web / "components" / "NavBar.js").read_text()
    assert "Introductions" in menu
    text = INTRODUCTIONS_GUIDANCE_TEXT
    assert text.startswith("## Introductions\n\n")
    # One paragraph, without a placeholder in it.
    assert text.count("\n") == 2 and "{" not in text
    # Everybody's prompt says that nobody else can read their intentions
    # (prompts/agentic.txt, "Who can read what"). A published one is the
    # exception, and only this paragraph tells of it.
    everybodys = (web.parents[1] / "backend" / "prompts" / "agentic.txt"
                  ).read_text()
    assert "no other user can read the user's" in everybodys
    assert "published on the Intentions page" not in everybodys
    assert ("exactly as they were published; what was added to such an "
            "intention later, and its notes, no other user can read") in text
