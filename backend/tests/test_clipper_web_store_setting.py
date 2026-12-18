"""CLIPPER_WEB_STORE_URL (Peter, 2026-12-14): the Chrome clipper's page in
the Chrome Web Store, empty by default. Checked at boot as SENTINEL_SITE is
checked where it is used: an https address with a host, or nothing."""
import pytest

from backend.config import Config


def test_empty_by_default():
    assert Config.CLIPPER_WEB_STORE_URL == ""


@pytest.mark.parametrize("value", [
    "",
    "   ",
    None,
    "https://chromewebstore.google.com/detail/example",
])
def test_empty_or_https_boots(value):
    from backend import validate_clipper_settings
    validate_clipper_settings({"CLIPPER_WEB_STORE_URL": value})
    validate_clipper_settings({})


@pytest.mark.parametrize("value", [
    "http://chromewebstore.google.com/detail/example",
    "chromewebstore.google.com/detail/example",
    "javascript:alert(1)",
    "https://",
    "ftp://example.org/clipper",
])
def test_anything_else_refuses_to_boot(value):
    from backend import validate_clipper_settings
    with pytest.raises(RuntimeError) as e:
        validate_clipper_settings({"CLIPPER_WEB_STORE_URL": value})
    assert "CLIPPER_WEB_STORE_URL" in str(e.value)
