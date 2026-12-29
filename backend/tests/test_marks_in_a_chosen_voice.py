"""The two parts of Loore's voice together: a text with language marks
(A.260) read in the voice a person has chosen (A.259), and read by the
default when Microsoft refuses that voice. The service is the stand-in of
test_azure_speech: no request leaves the machine."""
import pytest

from backend.tests.test_azure_speech import (  # noqa: F401
    HD, VOICE, azure, needs_ffmpeg, switched_on)
from backend.tests.test_speech_engine_switch import (  # noqa: F401
    TEXT, _node, alice, app, tts)
from backend.tests.test_speech_voice_choice import (
    ADA, NOVA, _choose, _read, _voices)

MARKED = ("That walk by the river sounds good. You wrote <lang cs>řeka"
          "</lang> and <lang de>der Fluss im Tal</lang>, and then you went "
          "home. What made you sure it was time to go?")


def _marked(request):
    return [(text.strip(" ,"), lang) for lang, text in request.passages
            if lang != "en-US" and text.strip()]


@needs_ffmpeg
@pytest.mark.parametrize("answers, voices", [
    ((None,), [ADA]),
    ((400, None), [HD, VOICE]),     # refused: the default reads the same
])
def test_a_marked_text_in_a_chosen_voice(
        app, tts, alice, azure, switched_on, answers, voices):  # noqa: F811
    server = azure(*answers)
    switched_on(server)
    _choose(alice, ADA if len(voices) == 1 else NOVA)
    node = _node(alice, MARKED)
    assert _read(tts, app, node, alice)["status"] == "completed"
    assert _voices(server) == voices
    for request in server.requests:
        assert _marked(request) == [("řeka", "cs-CZ"),
                                    ("der Fluss im Tal", "de-DE")]
        assert "lang cs" not in request.text
    assert "<lang" not in node.get_content()
