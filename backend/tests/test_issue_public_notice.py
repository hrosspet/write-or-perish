"""The AI tells the person an issue is public before it files one.

apply_github_issue files with no button press when the person says "yes,
file it" in Voice or Text mode, so the tool's description and both prompts
tell the model to say first that the issue will be public on GitHub and
show the person's Loore username, and to file only after that is heard.
"""
import os

_PROMPTS = os.path.join(os.path.dirname(__file__), "..", "prompts")
NOTICE = ("This issue will be public on GitHub and will show your Loore "
          "username. Check that the text has nothing private in it.")


def _read(name):
    with open(os.path.join(_PROMPTS, name)) as f:
        return " ".join(f.read().split())


def test_tool_description_requires_the_notice_before_filing():
    # Imported here, not at collection: llm_completion loads the Celery app
    # and every task module with it, and test files collected later import
    # some of those modules afresh (conftest imports the Celery app once
    # collection ends; backend/tests/module_guard.py).
    from backend.tasks.llm_completion import VOICE_TOOLS
    tool = next(t for t in VOICE_TOOLS if t["name"] == "apply_github_issue")
    text = tool["description"]
    assert "public on GitHub" in text
    assert "Loore username" in text
    assert "tell them and ask first" in text


def test_both_prompts_have_the_proposal_sentence_and_the_condition():
    for name in ("voice.txt", "agentic.txt"):
        text = _read(name)
        assert NOTICE in text, name
        assert ("after you have told them that the issue will be public"
                in text), name
