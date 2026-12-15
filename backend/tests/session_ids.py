"""Since A.153 a sign-in carries "<id>.<token>" in the session and the
remember cookie (backend/utils/session_tokens.py), where it carried the
bare id before. Tests that ask which account a session is signed in to
read the id part."""


def account_id(value):
    """The account id (a string, as the tests compare it) of a session's
    ``_user_id``, either form; None when signed out."""
    if value is None:
        return None
    return str(value).partition(".")[0]


def load_by_id(get, value):
    """A test app's own user loader, for either form: *get* takes the int
    id. The token is checked by the real loader (create_app), not here."""
    try:
        return get(int(account_id(value)))
    except (TypeError, ValueError):
        return None
