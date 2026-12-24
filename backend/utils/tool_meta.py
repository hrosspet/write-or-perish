"""Shared helpers for voice tool call metadata."""
import json
import re


def update_tool_meta(node, tool_name, updates, append_if_missing=False):
    """Update a specific tool call's metadata in node.tool_calls_meta.

    *append_if_missing* adds a fresh entry when none exists — used for
    user-authored share nodes, which never went through the LLM proposal
    flow and so have no propose_share entry to update."""
    meta = []
    if node.tool_calls_meta:
        try:
            meta = json.loads(node.tool_calls_meta)
        except (json.JSONDecodeError, TypeError):
            meta = []
    for entry in meta:
        if entry.get("name") == tool_name:
            entry.update(updates)
            break
    else:
        if append_if_missing:
            meta.append({"name": tool_name, **updates})
    node.tool_calls_meta = json.dumps(meta)


def get_tool_meta_entry(node, tool_name):
    """Return a specific tool call's metadata dict from node.tool_calls_meta,
    or None. Read-only companion to update_tool_meta."""
    if not node.tool_calls_meta:
        return None
    try:
        meta = json.loads(node.tool_calls_meta)
    except (json.JSONDecodeError, TypeError):
        return None
    for entry in meta:
        if entry.get("name") == tool_name:
            return entry
    return None


# The fields of a tool_calls_meta entry that anyone who can see an AI
# reply gets: which action it was and whether it worked. Every other field
# (a search query, a saved reference's link and author, an artifact's kind
# and title, the ids of entries, references, artifacts, todos, drafts and
# shares, errors, apply state, batch details) belongs to the reply's owner.
SHARED_TOOL_FIELDS = ("name", "status")


def share_owner_id(node):
    """The user a node's saved-share state belongs to: the user an AI
    reply was written for, else the entry's author (the owner
    utils/share.may_save_shares_from lets save)."""
    if node.node_type == "llm":
        return node.human_owner_id or node.user_id
    return node.user_id


def _without_saved_share_state(node, meta):
    """*meta* without the saved-share state Save to shares writes:
    entries marked owner-only, and a propose_share entry on a node that
    is not an AI reply (only a save writes one there)."""
    from backend.utils.tool_record import OWNER_ONLY_KEY
    return [m for m in meta if not (
        isinstance(m, dict)
        and (m.get(OWNER_ONLY_KEY) is True
             or (m.get("name") == "propose_share"
                 and node.node_type != "llm")))]


def tool_calls_meta_for(node, viewer_id):
    """*node*'s tool_calls_meta as *viewer_id* may see it: a list (empty
    when nothing is left), or None when the column is empty or unreadable.

    The reply's owner (the user who asked for it, else the node's author:
    the owner the access checks use) gets every entry in full. Anyone
    else, admins included, gets each entry's SHARED_TOOL_FIELDS only.
    Nobody gets the app marker (utils/client_platform). An entry's
    saved-share state goes to its owner only (share_owner_id): anyone
    else gets the record as if no share had been saved. While errands are
    off for the owner, an offer of one is left out (errands.shown_record)."""
    from backend.utils.client_platform import without_client_marker
    from backend.utils.tool_record import shown_exactly
    if not node.tool_calls_meta_stored:
        return None
    owner = viewer_id is not None \
        and (node.human_owner_id or node.user_id) == viewer_id
    share_owner = viewer_id is not None and share_owner_id(node) == viewer_id
    if not owner:
        # The stored value repeats these fields beside the encrypted
        # record, so another viewer's answer decrypts nothing.
        shown = shown_exactly(node.tool_calls_meta_stored)
        if shown is not None:
            shown = without_client_marker(shown)
            return shown if share_owner else _without_saved_share_state(
                node, shown)
    try:
        meta = json.loads(node.tool_calls_meta)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(meta, list):
        return None
    meta = without_client_marker(meta)
    if not share_owner:
        meta = _without_saved_share_state(node, meta)
    if owner:
        from backend.utils.errands import shown_record
        return shown_record(meta, viewer_id)
    return [{k: m[k] for k in SHARED_TOOL_FIELDS if k in m}
            for m in meta if isinstance(m, dict)]


def parse_github_issue(content):
    """Parse ### Issue Title, ### Description, ### Category from LLM text."""
    result = {}
    parts = content.split('### ')
    for part in parts:
        if not part.strip():
            continue
        first_newline = part.find('\n')
        if first_newline < 0:
            continue
        heading = part[:first_newline].strip().lower()
        body = part[first_newline + 1:].strip()
        if 'issue title' in heading or heading == 'title':
            result['title'] = body
        elif heading == 'description':
            result['description'] = body
        elif heading == 'category':
            # Take only the first line to avoid trailing tags
            first_line = body.split('\n')[0].strip().lower()
            result['category'] = first_line
    return result


def strip_share_fences(text):
    """Remove fenced :::share blocks: their bodies may legitimately contain
    ### headings, which must never count as proposal headings (todo, issue,
    feedback). The card does the same (stripShareBlocks)."""
    return re.sub(
        r'^:::share(?:[ \t]+[A-Za-z]+)?[ \t]*\r?\n.*?(?:^:::[ \t]*$\n?|\Z)',
        '', text, flags=re.MULTILINE | re.DOTALL | re.IGNORECASE)


def parse_github_issues(content):
    """Every issue proposed in LLM text, in content order: a list of
    ``{'title', 'description', 'category'}`` dicts (keys missing when the
    block lacks them). A new issue starts at each ``### Issue Title`` (or
    ``### Title``) heading; its ``### Description`` and ``### Category``
    belong to it. Share fences are left out and the text is split at
    line-start ``###`` headings, as the card does (parseIssueBlocks), so
    both number the issues the same way."""
    issues = []
    current = None
    parts = re.split(r'^###\s+', strip_share_fences(content), flags=re.MULTILINE)
    for part in parts[1:]:
        if not part.strip():
            continue
        first_newline = part.find('\n')
        if first_newline < 0:
            continue
        heading = part[:first_newline].strip().lower()
        body = part[first_newline + 1:].strip()
        if 'issue title' in heading or heading == 'title':
            current = {'title': body}
            issues.append(current)
        elif current is None:
            continue
        elif heading == 'description':
            current['description'] = body
        elif heading == 'category':
            # Take only the first line to avoid trailing tags
            current['category'] = body.split('\n')[0].strip().lower()
    return issues


def parse_feedback(content):
    """Parse ### Feedback and ### Feedback category from LLM text.

    Mirrors parse_github_issue: the feedback the AI proposes to send lives in
    the visible node content (so the user reads it before confirming) rather
    than in a hidden tool input. Returns {'content', 'category'} — category
    defaults blank if absent (the submit path falls back to 'other')."""
    result = {}
    parts = content.split('### ')
    for part in parts:
        if not part.strip():
            continue
        first_newline = part.find('\n')
        if first_newline < 0:
            continue
        heading = part[:first_newline].strip().lower()
        body = part[first_newline + 1:].strip()
        if heading == 'feedback':
            result['content'] = body
        elif heading == 'feedback category':
            first_line = body.split('\n')[0].strip().lower()
            result['category'] = first_line
    return result


# A share block is fenced: an opening line `:::share <type>` (type word
# optional), the shareable text (any markdown, ### headings included),
# and a closing line of bare `:::`. An unclosed block runs to the end of
# the text. Fences replaced the legacy `### Share` / `### Share type`
# headings, which mis-parsed whenever the share body used ### itself and
# couldn't carry more than one post per node.
_SHARE_FENCE_RE = re.compile(
    r'^:::share(?:[ \t]+([A-Za-z]+))?[ \t]*\r?\n'
    r'(.*?)'
    r'(?:^:::[ \t]*$|\Z)',
    re.MULTILINE | re.DOTALL | re.IGNORECASE)


def parse_share(content):
    """Parse share blocks out of node text (SHARE_V1).

    Like parse_feedback, the shareable text lives in the visible node
    content (so the user reads exactly what would be shared before
    confirming), never in a hidden tool input. Returns {'shares':
    [{'content', 'share_type'}, ...]} — one entry per fenced `:::share`
    block, in order. share_type defaults blank if absent (the save path
    falls back to 'other').

    Falls back to the legacy `### Share` / `### Share type` headings
    (single share) when no fence is present, so pre-existing proposal
    nodes — and models imitating old conversation history — keep working.
    """
    shares = []
    for m in _SHARE_FENCE_RE.finditer(content or ""):
        body = (m.group(2) or "").strip()
        if not body:
            continue
        shares.append({
            'content': body,
            'share_type': (m.group(1) or "").strip().lower(),
        })
    if shares:
        return {'shares': shares}
    # Legacy heading fallback.
    legacy = {}
    parts = (content or "").split('### ')
    for part in parts:
        if not part.strip():
            continue
        first_newline = part.find('\n')
        if first_newline < 0:
            continue
        heading = part[:first_newline].strip().lower()
        body = part[first_newline + 1:].strip()
        if heading == 'share':
            legacy['content'] = body
        elif heading == 'share type':
            first_line = body.split('\n')[0].strip().lower()
            legacy['share_type'] = first_line
    if legacy.get('content'):
        return {'shares': [{
            'content': legacy['content'],
            'share_type': legacy.get('share_type', ''),
        }]}
    return {'shares': []}
