import html
import logging
import time
import unicodedata
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request
from flask_login import login_required, current_user
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import selectinload
from backend.config import Config
from backend.models import (
    ExternalItem, Node, NodeContextArtifact,
)
from backend.extensions import db
from backend.utils.encryption import (
    DEK_PREFETCH_CONCURRENCY, key_service_unavailable, prefetch_deks,
)
from backend.utils.timefmt import iso_utc

search_bp = Blueprint("search_bp", __name__)
logger = logging.getLogger(__name__)

# The clock the keyword scan's time budget is measured with (a test
# replaces it with a fake one).
_clock = time.monotonic

# Search by meaning sends the search words to an embedding model, so an
# account whose Default AI usage is None has no search (Peter, 2026-11-13:
# "disable search for accounts with ai_usage None"; No AI means no AI).
# Keyword search is the admins' own tool and stays as it is. The clients
# show their own copy of this text (web SearchModal, iOS SearchView).
SEARCH_REFUSED_MESSAGE = (
    "Search needs AI to find things by meaning. Your Default AI usage is "
    "set to None, so Loore keeps your entries away from AI. You can change "
    "it in Account settings.")
# Search by meaning sends the search words to the embedding model's
# provider. An account that answered that its writing stays with its own
# provider, when that is another one, has no search by meaning
# (utils/profile_providers.kept_from_embeddings): 403 with this code and
# the provider's id. The clients show their own copy of the text (web
# SearchModal, iOS SearchView) and read `search_kept_to_provider` of the
# user (profile_providers.search_kept_to_provider) to say so before a
# search is made.
SEARCH_ONE_PROVIDER_CODE = "search_one_provider"
SEARCH_ONE_PROVIDER_MESSAGE = (
    "Search by meaning is off for this account, in the app and in the "
    "AI's search of your archive. Search data would be computed by "
    "OpenAI, and you chose to keep your background work with {provider}. "
    "You can change this under Background tasks in Account settings on "
    "loore.org.")
_PROVIDER_NAMES = {"anthropic": "Anthropic", "openai": "OpenAI"}


def search_one_provider_response(provider):
    name = _PROVIDER_NAMES.get(provider, "your default model's provider")
    return jsonify({
        "error": SEARCH_ONE_PROVIDER_MESSAGE.format(provider=name),
        "code": SEARCH_ONE_PROVIDER_CODE,
        "provider": provider,
    }), 403


KEYWORD_SEARCH_ADMIN_ONLY_MESSAGE = "Keyword search is only for admins."


def _strip_diacritics(text):
    """Remove diacritics/accents: 'štědrá' -> 'stedra', 'café' -> 'cafe'."""
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join(c for c in nfkd if unicodedata.category(c) != 'Mn')


# Search results carry `snippet` and `preview` as HTML fragments: every
# character of the stored text is escaped, and the only markup is the
# <mark>…</mark> that _snippet adds around matches AFTER escaping. Both
# clients (web SearchModal, iOS SearchView) parse these two fields as
# escaped text with <mark> runs, and a web bundle from before #445 still
# open in a tab renders them as HTML. Stored text includes what other
# people wrote — bookmarked tweets, Community Archive tweets, clipped
# pages — so unescaped text here is script on loore.org. Other
# endpoints' `preview` (e.g. /search/neighbors) stays plain text.
PREVIEW_CHARS = 200


def _preview(content):
    """The opening of `content` as an escaped HTML fragment."""
    return (html.escape(content[:PREVIEW_CHARS])
            + ("..." if len(content) > PREVIEW_CHARS else ""))


def _snippet(text, keyword, context_chars=80):
    """Return an escaped snippet around the first keyword match, with <mark>
    around each match.

    Matches are found diacritics-insensitively but the original text is
    preserved in the output. Each slice of it is escaped first and the
    <mark> tags go around the escaped matches, so the result is safe to
    render as HTML whatever the stored text contains.
    """
    stripped = _strip_diacritics(text).lower()
    kw_stripped = _strip_diacritics(keyword).lower()
    # A keyword of nothing but combining marks folds to "": it matches
    # everywhere and would never advance the highlight loop below.
    idx = stripped.find(kw_stripped) if kw_stripped else -1
    if idx == -1:
        return _preview(text)

    # idx/len refer to positions in the stripped string, which is
    # char-for-char the same length as the original (NFKD + remove Mn
    # only drops combining marks that don't occupy a position in the
    # original), so we can slice the original text at the same offsets.
    start = max(0, idx - context_chars)
    end = min(len(text), idx + len(keyword) + context_chars)
    fragment = text[start:end]

    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""

    # Build a regex from the stripped keyword that matches each character
    # with or without its diacritics in the original text.
    fragment_stripped = _strip_diacritics(fragment).lower()
    highlighted = []
    i = 0
    while i < len(fragment):
        match_start = fragment_stripped.find(kw_stripped, i)
        if match_start == -1:
            highlighted.append(html.escape(fragment[i:]))
            break
        highlighted.append(html.escape(fragment[i:match_start]))
        match_end = match_start + len(kw_stripped)
        highlighted.append(
            f"<mark>{html.escape(fragment[match_start:match_end])}</mark>")
        i = match_end

    return prefix + ''.join(highlighted) + suffix


def _parse_date_range(date_from, date_to):
    """ISO 8601 'from'/'to' query params -> (datetime|None, datetime|None).

    Raises ValueError with a user-facing message on a malformed value.
    """
    dt_from = dt_to = None
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from)
        except ValueError:
            raise ValueError("Invalid 'from' date format. Use ISO 8601.")
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
        except ValueError:
            raise ValueError("Invalid 'to' date format. Use ISO 8601.")
    return dt_from, dt_to


# A reference's date is when it was posted, or when it was saved if the
# source has no post date (web clips). Used by both search modes so the
# date filter means the same thing in either.
_EXTERNAL_DATE = func.coalesce(ExternalItem.posted_at, ExternalItem.fetched_at)


def _external_result(item, content, score, snippet=None):
    """One saved reference in search-result shape (kind='external')."""
    from backend.utils import document_reference
    title, author, content = document_reference.display(item, content)
    return {
        "id": item.id,
        "kind": "external",
        "source": item.source,
        "author_handle": author,
        "title": title,
        "external_url": item.url,
        "preview": _preview(content),
        "snippet": snippet,
        "created_at": iso_utc(item.posted_at or item.fetched_at),
        "score": score,
    }


# ---------------------------------------------------------------------------
# Keyword scan (GET /api/search with q)
#
# Each entry has its own data key, and unwrapping one is a key-service
# call (~80 ms). The scan reads the caller's rows newest first, a batch
# of KEYWORD_SEARCH_BATCH_ROWS at a time (keyset on the sort date and id,
# never all rows at once), unwraps each key group's data keys together
# with the batched helper (encryption.prefetch_deks, 8 in flight), then
# decrypts and matches row by row exactly as before. It stops at a full
# page, when KEYWORD_SEARCH_BUDGET_SECONDS have passed since the request
# started, or at the end of the rows, and answers with a cursor the
# client continues from ("Search further"). Nothing is stored between
# requests: no index, no cache of results, no task.
#
# Order: the sort date descending with rows without a date after all
# dated rows, then id descending. The cursor names the last row the scan
# covered, "<sort date ISO>|<id>", or "null|<id>" for a row without a
# date; the next request starts after it, so rows that share a date are
# neither repeated nor skipped.
# ---------------------------------------------------------------------------

KEYWORD_SEARCH_REFUSED_KEY_SERVICE = (
    "Search could not read your entries just now. Try again in a minute.")


class _KeyServiceUnavailable(Exception):
    """The key service did not answer: the search ends with a 503."""


def _setting(key):
    """A keyword-search setting of the app's config, else its default in
    config.py (an app built without it, as in some tests)."""
    value = current_app.config.get(key)
    return getattr(Config, key) if value in (None, "") else value


def _normalized(text):
    """What a keyword is matched against: case- and diacritics-folded."""
    return _strip_diacritics(text).lower()


def _encode_cursor(key):
    sort_date, row_id = key
    return f"{sort_date.isoformat() if sort_date else 'null'}|{row_id}"


def _decode_cursor(raw):
    """(sort date or None, id) from a cursor; ValueError if malformed."""
    sort_date, sep, row_id = raw.rpartition("|")
    if not sep:
        raise ValueError("no separator")
    if sort_date == "null":
        return None, int(row_id)
    parsed = datetime.fromisoformat(sort_date)
    if parsed.tzinfo is not None:
        # The server's own cursors carry no time zone. One that does is
        # not ours, and an offset the database does not accept would fail
        # the query instead of being refused here.
        raise ValueError("time zone in cursor")
    return parsed, int(row_id)


def _scan_order(sort, ident):
    """Newest first, rows without a date last (the same in Postgres and
    sqlite, whose defaults for NULL differ), then by id."""
    return (sort.is_(None), sort.desc(), ident.desc())


def _after(sort, ident, key):
    """Rows after *key* in _scan_order."""
    sort_date, row_id = key
    if sort_date is None:
        return and_(sort.is_(None), ident < row_id)
    return or_(sort < sort_date,
               and_(sort == sort_date, ident < row_id),
               sort.is_(None))


class _Scan:
    """What one request's scan found and how far it got."""

    def __init__(self, start_key, q, date_of, haystack_of, kind):
        self.wanted = _normalized(q)
        self.date_of = date_of
        self.haystack_of = haystack_of
        self.kind = kind
        self.found = []            # (row, decrypted text)
        self.key = start_key       # the last row covered, as a cursor key
        self.covered = 0
        self.unreadable = 0
        self.exhausted = False
        self.back_to = start_key[0] if start_key else None
        self.undated_seen = bool(start_key) and start_key[0] is None

    def read(self, row):
        """Decrypt *row*, keep it if it matches, and move past it."""
        try:
            text = row.get_content() or ""
        except Exception as exc:  # noqa: BLE001 - sorted below
            if key_service_unavailable(exc):
                raise _KeyServiceUnavailable() from exc
            self.unreadable += 1
            # The id and the error's type only: never text or the query.
            logger.warning("Keyword search skipped an unreadable %s %s (%s)",
                           self.kind, row.id, type(exc).__name__)
        else:
            if self.wanted in _normalized(self.haystack_of(row, text)):
                self.found.append((row, text))
        row_date = self.date_of(row)
        self.key = (row_date, row.id)
        self.covered += 1
        if row_date is not None:
            self.back_to = row_date
        else:
            self.undated_seen = True


def _keyword_scan(base_query, sort, ident, date_of, haystack_of, q,
                  per_page, start_key, started, kind, load_options=()):
    """Scan *base_query* (filtered in SQL, unordered) after *start_key* for
    rows whose haystack_of(row, text) contains *q*; see the block comment
    above. *date_of(row)* is the row's value of *sort*. Raises
    _KeyServiceUnavailable when the key service is out of reach; a row
    whose text does not decrypt for any other reason is skipped and
    counted in `unreadable`. *load_options* go on each batch's query
    (eager loads that keep the per-row reads free of queries)."""
    deadline = started + float(_setting("KEYWORD_SEARCH_BUDGET_SECONDS"))
    batch_rows = int(_setting("KEYWORD_SEARCH_BATCH_ROWS"))
    group_rows = int(_setting("KEYWORD_SEARCH_KEY_GROUP_ROWS"))
    pause = float(_setting("KEYWORD_SEARCH_PAUSE_SECONDS"))
    scan = _Scan(start_key, q, date_of, haystack_of, kind)

    def done():
        # A full page, or the budget used up. At least one row is read
        # per request, so every answer that is not the last one moves the
        # cursor.
        return len(scan.found) >= per_page or (
            scan.covered > 0 and _clock() >= deadline)

    while not done():
        query = base_query
        if scan.key is not None:
            query = query.filter(_after(sort, ident, scan.key))
        rows = query.options(*load_options).order_by(
            *_scan_order(sort, ident)).limit(batch_rows).all()
        i = 0
        while i < len(rows) and not done():
            # The request's first key group is one round of the unwrap
            # pool, so a key service that is down costs one round of
            # retries, not eight; then KEYWORD_SEARCH_KEY_GROUP_ROWS.
            size = DEK_PREFETCH_CONCURRENCY if not scan.covered else group_rows
            chunk = rows[i:i + size]
            prefetch_deks(row.content for row in chunk)
            for row in chunk:
                if done():
                    break
                scan.read(row)
                i += 1
            # Give the gevent worker's other requests a turn.
            time.sleep(pause)
        if i < len(rows):
            break               # stopped inside the batch
        if len(rows) < batch_rows:
            scan.exhausted = True
            break

    if scan.back_to is None and scan.undated_seen:
        # Only rows without a date in this answer: every dated row was
        # covered before them, so the scan reaches back to the oldest one.
        scan.back_to = base_query.with_entities(func.min(sort)).scalar()
    return scan


def _scan_answer(scan, results, page, per_page, **extra):
    """The keyword scan's answer. `total` is the results in this answer
    and `has_more` is "not exhausted": an older iPhone build shows "Show
    more" only while total is above the results it holds, so it shows
    this answer and loads nothing more."""
    body = {
        "results": results,
        "page": page,
        "per_page": per_page,
        "total": len(results),
        "has_more": not scan.exhausted,
        "next_cursor": (None if scan.exhausted or scan.key is None
                        else _encode_cursor(scan.key)),
        "searched_back_to": iso_utc(scan.back_to),
        "exhausted": scan.exhausted,
        "search_type": "keyword",
    }
    if scan.unreadable:
        body["unreadable"] = scan.unreadable
    body.update(extra)
    return jsonify(body)


def _old_client_page(page, per_page, **extra):
    """An older client's "page 2" (no cursor): the scan has no pages, so
    an empty, final one."""
    return jsonify({
        "results": [], "page": page, "per_page": per_page, "total": 0,
        "has_more": False, "next_cursor": None, "searched_back_to": None,
        "exhausted": True, "search_type": "keyword", **extra,
    })


def _key_service_down():
    logger.error("Keyword search stopped: the key service is unavailable")
    return jsonify({"error": KEYWORD_SEARCH_REFUSED_KEY_SERVICE}), 503


# A reference's place in the keyword scan: when it was saved (saved_at,
# else fetched_at for rows from before saved_at existed), as the
# References page's "newest saved" lists it.
_EXTERNAL_SAVED = func.coalesce(ExternalItem.saved_at, ExternalItem.fetched_at)


def _external_saved_of(item):
    return item.saved_at if item.saved_at is not None else item.fetched_at


def _external_keyword_search(q, dt_from, dt_to, page, per_page, cursor_key,
                             started):
    """Keyword search over the user's saved references (scope=external).

    With a keyword: the keyword scan, matching diacritics-insensitively
    (title counts too — a clip's title is often the only place its
    subject is named), newest saved first. Without one (dates only): one
    page of the references in the range, newest saved first, as before.
    """
    query = ExternalItem.query.filter(
        ExternalItem.user_id == current_user.id,
        ExternalItem.saved())  # a Read pick is not a reference (#352)
    if dt_from is not None:
        query = query.filter(_EXTERNAL_DATE >= dt_from)
    if dt_to is not None:
        query = query.filter(_EXTERNAL_DATE <= dt_to)

    if not q:
        items = query.order_by(ExternalItem.id.desc()).all()
        start = (page - 1) * per_page
        total = len(items)
        results = [
            _external_result(item, item.get_content() or "", 1.0)
            for item in items[start:start + per_page]
        ]
        return jsonify({
            "results": results,
            "page": page,
            "per_page": per_page,
            "total": total,
            "has_more": (start + per_page) < total,
            "search_type": "keyword",
            "scope": "external",
        })

    if cursor_key is None and page > 1:
        return _old_client_page(page, per_page, scope="external")
    try:
        scan = _keyword_scan(
            query, _EXTERNAL_SAVED, ExternalItem.id, _external_saved_of,
            lambda item, text: f"{item.title or ''}\n{text}",
            q, per_page, cursor_key, started, "reference")
    except _KeyServiceUnavailable:
        return _key_service_down()
    results = [
        _external_result(item, content, 1.0, snippet=_snippet(content, q))
        for item, content in scan.found
    ]
    return _scan_answer(scan, results, page, per_page, scope="external")


@search_bp.route("/search", methods=["GET"])
@login_required
def search():
    started = _clock()
    # Keyword search decrypts the caller's entries (or references) on
    # each request, so it is the admins' tool only (Peter, 2026-11-13:
    # "keyword search is costly because of KMS, and is allowed only for
    # admins"); the clients offer everyone else search by meaning. Refused
    # before anything is read. An admin set to AI usage None keeps it: no
    # AI is involved.
    if getattr(current_user, "is_admin", False) is not True:
        return jsonify({"error": KEYWORD_SEARCH_ADMIN_ONLY_MESSAGE}), 403

    q = request.args.get("q", "").strip()
    date_from = request.args.get("from")
    date_to = request.args.get("to")
    node_type = request.args.get("node_type")
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get(
        "per_page", int(_setting("KEYWORD_SEARCH_PAGE_SIZE")), type=int)
    per_page = max(1, min(per_page,
                          int(_setting("KEYWORD_SEARCH_MAX_PAGE_SIZE"))))

    if not q and not date_from and not date_to:
        return jsonify({"error": "Provide at least a keyword (q) or date range (from/to)."}), 400

    try:
        dt_from, dt_to = _parse_date_range(date_from, date_to)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    # A keyword search continues from the previous answer's next_cursor.
    cursor_key = None
    if q and request.args.get("cursor"):
        try:
            cursor_key = _decode_cursor(request.args["cursor"])
        except ValueError:
            return jsonify({"error": "Invalid cursor"}), 400

    # scope=external searches saved references instead of the archive
    # (the References page's search button); default is the archive.
    if request.args.get("scope") == "external":
        return _external_keyword_search(q, dt_from, dt_to, page, per_page,
                                        cursor_key, started)

    # Base query: user's own nodes + nodes where they are the human owner
    # Exclude system prompt nodes (content resolved from UserPrompt)
    prompt_node_ids = db.session.query(
        NodeContextArtifact.node_id
    ).filter(NodeContextArtifact.artifact_type == "prompt").subquery()

    query = Node.query.filter(
        Node.deleted_at.is_(None),
        or_(
            Node.user_id == current_user.id,
            Node.human_owner_id == current_user.id,
        ),
        ~Node.id.in_(db.session.query(prompt_node_ids)),
        # ...and roots whose per-thread edit detached that link but kept
        # the prompt_key stamp: still prompt text, not the user's writing.
        Node.prompt_key.is_(None),
    )

    # Date filters and the type (SQL-level, before anything is decrypted)
    if dt_from is not None:
        query = query.filter(Node.created_at >= dt_from)
    if dt_to is not None:
        query = query.filter(Node.created_at <= dt_to)

    if node_type:
        query = query.filter(Node.node_type == node_type)

    if not q:
        # No keyword — paginate at SQL level
        all_nodes = query.order_by(Node.created_at.desc()).all()
        total = len(all_nodes)
        start = (page - 1) * per_page
        page_nodes = all_nodes[start:start + per_page]
        results = []
        for node in page_nodes:
            content = node.get_content()
            results.append({
                "id": node.id,
                "preview": _preview(content),
                "snippet": None,
                "node_type": node.node_type,
                "created_at": iso_utc(node.created_at),
                "username": node.user.username if node.user else "Unknown",
                "child_count": len(node.children),
                "parent_id": node.parent_id,
                "score": 1.0,
            })
        return jsonify({
            "results": results,
            "page": page,
            "per_page": per_page,
            "total": total,
            "has_more": (start + per_page) < total,
            "search_type": "keyword",
        })

    return _archive_keyword_search(query, q, page, per_page, cursor_key,
                                   started)


def _archive_keyword_search(query, q, page, per_page, cursor_key, started):
    """The keyword scan over the entries *query* selects (see "Keyword
    scan" above). Diacritics-insensitive: "stedra" matches "štědrá"."""
    if cursor_key is None and page > 1:
        return _old_client_page(page, per_page)
    try:
        # get_content() looks for a prompt link on each row
        # (context_artifacts, a lazy SELECT per row). The query already
        # leaves out every node that has one, so it is never found; each
        # batch's links are loaded with the batch in one query instead,
        # and get_content() stays the one way an entry's text is read.
        scan = _keyword_scan(
            query, Node.created_at, Node.id, lambda node: node.created_at,
            lambda node, text: text, q, per_page, cursor_key, started,
            "entry", load_options=(selectinload(Node.context_artifacts),))
    except _KeyServiceUnavailable:
        return _key_service_down()

    # The results' replies, counted in one query (len(node.children) was
    # a query per result).
    ids = [node.id for node, _ in scan.found]
    replies = dict(
        db.session.query(Node.parent_id, func.count(Node.id))
        .filter(Node.parent_id.in_(ids))
        .group_by(Node.parent_id).all()) if ids else {}
    results = []
    for node, content in scan.found:
        results.append({
            "id": node.id,
            "preview": _preview(content),
            "snippet": _snippet(content, q),
            "node_type": node.node_type,
            "created_at": iso_utc(node.created_at),
            "username": node.user.username if node.user else "Unknown",
            "child_count": replies.get(node.id, 0),
            "parent_id": node.parent_id,
            "score": 1.0,
        })
    return _scan_answer(scan, results, page, per_page)


@search_bp.route("/search/semantic", methods=["GET"])
@login_required
def semantic_search():
    """Semantic search over the user's own archive (#155).

    Embeds the query and ranks the user's NodeEmbedding rows by cosine
    similarity (rank_embeddings: in Postgres with pgvector on, otherwise a
    chunked scan in Python). Only AI-readable nodes are embedded, so
    ai_usage='none' content never appears here (keyword search still
    covers it). An account set to None is refused before anything else
    (SEARCH_REFUSED_MESSAGE), and so is an account that keeps to a
    provider other than the embedding model's
    (SEARCH_ONE_PROVIDER_MESSAGE); an account at its spend cap gets the spend
    cap's 402, as for its other billed calls.
    """
    from flask import current_app
    from backend.models import NodeEmbedding
    from backend.utils.api_keys import get_openai_chat_key
    from backend.utils.embeddings import embed_texts, rank_embeddings
    from backend.utils.llm_nodes import (
        AIUsageRefused, ai_usage_refused_response,
    )
    from backend.utils.privacy import account_allows_ai

    if not account_allows_ai(current_user):
        return ai_usage_refused_response(
            AIUsageRefused(SEARCH_REFUSED_MESSAGE, "account"))
    from backend.utils.profile_providers import search_kept_to_provider
    kept_to = search_kept_to_provider(current_user)
    if kept_to is not None:
        return search_one_provider_response(kept_to)

    q = request.args.get("q", "").strip()
    limit = min(request.args.get("limit", 20, type=int), 50)
    min_score = request.args.get("min_score", 0.2, type=float)

    if not q:
        return jsonify({"error": "Provide a query (q)."}), 400
    # Embedding the query is a billed call: payments on, none without the
    # paid set (#438). Keyword search (admins only) stays.
    from backend.utils.subscriptions import refuse_billed_call
    refused = refuse_billed_call(current_user, "search")
    if refused is not None:
        return refused
    # An account at its spend cap makes no billed call, as for its other
    # AI use (utils/spend.require_spend_headroom): the same 402, which the
    # web and iPhone apps show in their limit banner.
    from backend.utils.spend import spend_cap_response, user_is_capped
    if user_is_capped(current_user):
        return spend_cap_response(current_user)

    try:
        dt_from, dt_to = _parse_date_range(
            request.args.get("from"), request.args.get("to"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    # scope=external: saved references only (the References page's
    # search). Default 'archive' ranks the user's nodes and, unless
    # include_external=0, merges references in by score.
    external_only = request.args.get("scope") == "external"

    api_key = get_openai_chat_key(current_app.config)
    if not api_key:
        return jsonify({"error": "Semantic search is not configured."}), 503

    try:
        query_vector = embed_texts(
            [q], api_key, user_id=current_user.id,
            request_type="embedding_query",
        )[0]
        db.session.commit()  # persist the query cost log
    except Exception:
        db.session.rollback()
        return jsonify({"error": "Embedding the query failed."}), 502

    ranked = []
    if not external_only:
        emb_query = db.session.query(
            NodeEmbedding.node_id, NodeEmbedding.vector
        ).filter(NodeEmbedding.user_id == current_user.id)
        if dt_from is not None or dt_to is not None:
            emb_query = emb_query.join(
                Node, Node.id == NodeEmbedding.node_id)
            if dt_from is not None:
                emb_query = emb_query.filter(Node.created_at >= dt_from)
            if dt_to is not None:
                emb_query = emb_query.filter(Node.created_at <= dt_to)
        # Never a buffered full-archive scan: this runs inside a gevent
        # worker, where one would block every request on the hub, not just
        # this one (rank_embeddings streams in chunks or ranks in SQL).
        ranked = rank_embeddings(
            query_vector, emb_query, NodeEmbedding, k=limit,
            min_score=min_score)

    # External references (#155 component 2) — included unless opted out
    include_external = external_only or request.args.get(
        "include_external", "1") not in ("0", "false")
    external_results = []
    if include_external:
        from backend.models import ExternalItemEmbedding
        ext_query = db.session.query(
            ExternalItemEmbedding.item_id, ExternalItemEmbedding.vector
        ).filter(ExternalItemEmbedding.user_id == current_user.id)
        if dt_from is not None or dt_to is not None:
            ext_query = ext_query.join(
                ExternalItem,
                ExternalItem.id == ExternalItemEmbedding.item_id)
            if dt_from is not None:
                ext_query = ext_query.filter(_EXTERNAL_DATE >= dt_from)
            if dt_to is not None:
                ext_query = ext_query.filter(_EXTERNAL_DATE <= dt_to)
        ext_ranked = rank_embeddings(
            query_vector, ext_query, ExternalItemEmbedding, k=limit,
            min_score=min_score)
        items_by_id = {
            i.id: i for i in ExternalItem.query.filter(
                ExternalItem.id.in_([iid for iid, _ in ext_ranked]),
                ExternalItem.user_id == current_user.id,
                ExternalItem.saved(),  # never a Read pick (#352)
            ).all()
        } if ext_ranked else {}
        for item_id, score in ext_ranked:
            item = items_by_id.get(item_id)
            if item is None:
                continue
            external_results.append(_external_result(
                item, item.get_content() or "", round(score, 4)))
    nodes_by_id = {
        n.id: n for n in Node.query.filter(
            Node.id.in_([node_id for node_id, _ in ranked]),
            Node.deleted_at.is_(None),
        ).all()
    } if ranked else {}

    results = []
    for node_id, score in ranked:
        node = nodes_by_id.get(node_id)
        if node is None:
            continue
        # Defense in depth: embeddings are already scoped by user_id,
        # but re-check ownership on the node itself.
        if (node.user_id != current_user.id
                and node.human_owner_id != current_user.id):
            continue
        content = node.get_content() or ""
        results.append({
            "id": node.id,
            "preview": _preview(content),
            "snippet": None,
            "node_type": node.node_type,
            "created_at": iso_utc(node.created_at),
            "username": node.user.username if node.user else "Unknown",
            "child_count": len(node.children),
            "parent_id": node.parent_id,
            "score": round(score, 4),
        })

    # Merge node + external results by score
    merged = sorted(
        results + external_results,
        key=lambda r: r["score"], reverse=True,
    )[:limit]

    return jsonify({
        "results": merged,
        "total": len(merged),
        "mode": "semantic",
        "scope": "external" if external_only else "archive",
    }), 200


@search_bp.route("/search/neighbors", methods=["GET"])
@login_required
def semantic_neighbors():
    """The most semantically similar nodes to a given node — the node's own
    embedding used as the query vector (no re-embed, no LLM guess). This is
    the 'source zero' guess-free neighborhood, surfaced for inspecting what
    semantic retrieval returns from a given point in the archive (#155/#197).

    Scoped to the requesting user's own archive (own + AI replies they own).
    Returns [] if the node isn't embedded yet (e.g. ai_usage='none', or the
    sweep hasn't reached it).
    """
    from backend.models import NodeEmbedding
    from backend.utils.embeddings import rank_embeddings, unpack_vector

    node_id = request.args.get("node_id", type=int)
    limit = min(request.args.get("limit", 5, type=int), 20)
    if not node_id:
        return jsonify({"error": "Provide a node_id."}), 400

    node = Node.query.get(node_id)
    if node is None or node.deleted_at is not None:
        return jsonify({"error": "Node not found."}), 404
    if (node.user_id != current_user.id
            and node.human_owner_id != current_user.id):
        return jsonify({"error": "Not authorized."}), 403

    src = NodeEmbedding.query.filter_by(node_id=node_id).first()
    if src is None:
        # Not embedded yet — no neighborhood to show.
        return jsonify({"results": [], "total": 0, "mode": "neighbors"}), 200

    query_vector = unpack_vector(src.vector)
    rows = db.session.query(
        NodeEmbedding.node_id, NodeEmbedding.vector
    ).filter(
        NodeEmbedding.user_id == current_user.id,
        NodeEmbedding.node_id != node_id,
    )
    ranked = rank_embeddings(query_vector, rows, NodeEmbedding, k=limit,
                             min_score=0.0)
    nodes_by_id = {
        n.id: n for n in Node.query.filter(
            Node.id.in_([nid for nid, _ in ranked]),
            Node.deleted_at.is_(None),
        ).all()
    } if ranked else {}

    results = []
    for nid, score in ranked:
        n = nodes_by_id.get(nid)
        if n is None:
            continue
        if (n.user_id != current_user.id
                and n.human_owner_id != current_user.id):
            continue
        content = n.get_content() or ""
        results.append({
            "id": n.id,
            "preview": content[:160] + ("..." if len(content) > 160 else ""),
            "node_type": n.node_type,
            "created_at": iso_utc(n.created_at),
            "username": n.user.username if n.user else "Unknown",
            "score": round(score, 4),
        })

    return jsonify({
        "results": results,
        "total": len(results),
        "mode": "neighbors",
    }), 200
