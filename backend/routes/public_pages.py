"""Server-rendered public pages (#228 SEO/no-JS pass).

nginx routes these paths to Flask so that crawlers, social scrapers, and
any client without JavaScript get real HTML: the full article text in
semantic markup, per-route metadata, JSON-LD, a sitemap, and Atom/
markdown representations. JS visitors get the identical SPA — the shell
is the built index.html and React replaces the injected content on mount.

PRIVACY INVARIANT — the whole point of reviewing this file carefully:
every piece of content rendered here must satisfy the same predicate the
public JSON API uses: privacy_level == "public" AND deleted_at IS NULL
(via _public_alive from the commons blueprint). Session state is never
read; drafts, private and deleted nodes must be structurally unreachable.
Non-public URLs render the plain app shell with noindex and 404/410 —
never content.

A letter's page (/invitation/<code>, first letters) renders no content
either: its head names the invitation's X handle while the letter is
open, which the letter's own API gives anyone holding the link then, and
nothing of the letter (letter_page below). The page of a person somebody
wrote to (/introduction/<token>, introductions) gets the web app's page
unchanged (introduction_page below).

Status codes: 200 published, 404 unknown/private (identical on purpose),
410 for a permalink whose node was revoked or deleted (tombstone rows
still carry public_slug through the 30-day grace window).
"""
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

from flask import Blueprint, Response, current_app, redirect, request
from markupsafe import escape
from sqlalchemy import func

from backend.extensions import db
from backend.models import Node, ShareDraft, User
from backend.routes.commons import (
    MAX_THREAD_NODES,
    PUBLIC_LISTING_PAGE_SIZE,
    _public_alive,
    _publicly_visible,
    _serialize_public_subtree,
    listing_page,
    public_root_order,
)
from backend.utils import public_cache
from backend.utils.interrupted import for_a_reader, interrupted_of, said_only
from backend.utils.public_threads import (
    card_entries, public_prompt_roots, public_root_of, thread_top_filter,
)
from backend.utils.public_html import (
    RenderBudget,
    app_shell,
    base_url,
    plain_excerpt,
    render_markdown,
    render_page,
    split_title,
)
from backend.utils.timefmt import iso_utc

public_pages_bp = Blueprint("public_pages", __name__)

# INTRODUCED CONSTANT: entries in a person's Atom feed, the newest
# (pinned first, as on the profile). Feed readers poll for new entries;
# 20 covers any reader's gap between polls, and an account with 20
# pieces or fewer has its whole list in the feed, as before.
FEED_ENTRIES = 20


def _enabled():
    return bool(current_app.config.get("SHARE_V1", False))


def _html(body, status=200):
    return Response(body, status=status, mimetype="text/html")


def _shell_404(title="Not found"):
    """The app shell for a page that is not publicly renderable.

    Anonymous: 404 + "Not found" — private and missing are deliberately
    indistinguishable. Signed-in: the same 404 shell but titled plainly
    "Loore", because for a member this is usually their own private node
    which the SPA is about to render; a tab that reads "Not found" for a
    second before the real title arrives is a lie, not a safeguard. The
    status stays 404 so the page cache (200/410 only) never stores the
    member variant.
    """
    try:
        from flask_login import current_user
        signed_in = bool(current_user.is_authenticated)
    except Exception:
        signed_in = False
    page_title = "Loore" if signed_in else f"{title} — Loore"
    return _html(render_page({"title": page_title, "noindex": True}), 404)


def _shell_410():
    return _html(render_page({"title": "Gone — Loore", "noindex": True}), 410)


@public_pages_bp.app_errorhandler(404)
def _not_found(e):
    """Unmatched page URLs that nginx routes to Flask (e.g. /@user/x/y,
    /node/999999) get the SPA shell with noindex, not Werkzeug's default
    error page. API-ish paths keep their existing 404 bodies."""
    path = request.path
    if (path.startswith("/api") or path.startswith("/auth")
            or path.startswith("/media")):
        return e
    return _shell_404()


def _cached(render_fn, cacheable_statuses=(200, 410), binary=False):
    """Serve request.path from the Redis page cache, else render and
    cache. Bounds KMS decrypt cost under crawler traffic. A response
    marked no-store is not cached. *binary*: the body is stored as bytes
    (an image), not as text."""
    hit = public_cache.get(request.path)
    if hit:
        status, content_type, body = hit
        return Response(body, status=status, mimetype=content_type)
    resp = render_fn()
    if (resp.status_code in cacheable_statuses
            and not resp.cache_control.no_store):
        public_cache.put(request.path, resp.status_code, resp.mimetype,
                         resp.get_data(as_text=not binary))
    return resp


def _uncached(resp):
    """*resp*, kept out of the page cache (and browser caches): an answer
    for one spelling of a URL whose other spellings answer the same, so
    that each spelling does not get an entry of its own."""
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------------------
# Shared article machinery
# ---------------------------------------------------------------------------

def _public_root_of(node):
    """Walk up to the nearest public living root (same rule as the
    commons thread endpoint)."""
    return public_root_of(node, _publicly_visible)


def _published_at(root):
    share = ShareDraft.query.filter_by(
        public_node_id=root.id, status="published").first()
    return (share.published_at if share and share.published_at
            else root.created_at)


def _display_author(item):
    """Byline for a serialized thread node: '@user' for human nodes,
    'model · via @user' for LLM ones."""
    name = item.get("username")
    if item.get("node_type") == "llm" and item.get("llm_model"):
        model = item["llm_model"]
        return f"{model} · via @{name}" if name else model
    return f"@{name}" if name else "anonymous"


def _unsaid(parts, render):
    """What Loore did not say of an answer that somebody spoke over
    (utils/interrupted), under what it said. "" for any other entry."""
    if not parts:
        return ""
    line = escape(parts["line"])
    return (f'<section class="ssr-unsaid" aria-label="{line.rstrip(":")}">'
            f'<p>{line}</p>{render(parts["rest"])}</section>')


def _piece(node):
    """(text, parts) of a piece's own entry: all of it, or of an answer
    that somebody spoke over what was said, with *parts* (interrupted_of;
    else None)."""
    content = node.get_content() or ""
    return said_only(node, content), interrupted_of(node, content=content)


def _render_reply(item, budget, piece_author):
    """A reply and its replies, while the page's RenderBudget has room
    for their text; the rest of the thread is left to the app. A reply
    by someone other than *piece_author* (the username of the piece's
    author; for an AI reply, of whoever asked for it) is rendered as a
    guest's: its links are not followed by search engines."""
    content = item.get("content") or ""
    if not budget.take(content):
        return ""
    author = escape(_display_author(item))
    when = item.get("created_at") or ""
    date = when[:10]

    def render(text):
        return render_markdown(
            text, budget, node_id=item.get("id"),
            guest_reply=item.get("username") != piece_author)
    parts = item.get("interrupted")
    body = (render(parts["said"]) + _unsaid(parts, render) if parts
            else render(content))

    children = "".join(_render_reply(c, budget, piece_author)
                       for c in item.get("children", []))
    if children:
        children = f'<div class="ssr-children">{children}</div>'
    return (f"<article><header>{author}"
            f' · <time datetime="{escape(when)}">{escape(date)}</time>'
            f"</header>{body}{children}</article>")


def _article_document(root, author_user):
    """(html_body, meta) for a public root node and its public thread."""
    content, interrupted = _piece(root)
    title, body_md = split_title(content)
    thread = _serialize_public_subtree(root, [MAX_THREAD_NODES])
    replies = thread.get("children", []) if thread else []

    username = author_user.username
    origin = base_url()
    profile_url = f"{origin}/@{username}"
    canonical = (f"{origin}/@{username}/{root.public_slug}"
                 if root.public_slug else f"{origin}/node/{root.id}")
    published = _published_at(root)
    modified = root.updated_at or published

    budget = RenderBudget()
    budget.take(body_md)
    if interrupted:
        budget.take(interrupted["rest"])
    parts = ["<article>"]
    parts.append(f"<h1>{escape(title)}</h1>")
    parts.append(
        '<div class="ssr-meta">By <a href="{}">@{}</a> · '
        '<time datetime="{}">{}</time></div>'.format(
            escape(profile_url), escape(username),
            escape(iso_utc(published) or ""),
            escape((iso_utc(published) or "")[:10])))
    parts.append(render_markdown(body_md, budget, node_id=root.id))
    parts.append(_unsaid(interrupted, lambda text: render_markdown(
        text, budget, node_id=root.id)))
    if replies:
        parts.append('<section aria-label="Replies"><h2>Replies</h2>')
        parts.extend(_render_reply(r, budget, username) for r in replies)
        parts.append("</section>")
    parts.append("</article>")

    author_person = {
        "@type": "Person",
        "name": username,
        "url": profile_url,
    }
    twitter_id = author_user.twitter_id or ""
    # Only for accounts that signed up with X: an X account connected later
    # to sign in (#311) is not something the user chose to show publicly.
    if twitter_id.isdigit() and author_user.x_connected_at is None:
        # The numeric X id survives handle renames; /i/user/<id> resolves
        # to the current profile.
        author_person["sameAs"] = [f"https://x.com/i/user/{twitter_id}"]

    description = plain_excerpt(body_md or content)
    og_image = (f"{canonical}/og.png" if root.public_slug
                else f"{origin}/og-image.png")
    meta = {
        "title": f"{title} — Loore",
        "og_title": title,
        "description": description,
        "canonical": canonical,
        "og_type": "article",
        "image": og_image,
        "image_alt": f"{title} — by @{username} on Loore",
        "twitter_card": "summary",
        "twitter_image": f"{origin}/loore-logo.png",
        "published_time": iso_utc(published),
        "modified_time": iso_utc(modified),
        "author_url": profile_url,
        "alternates": [
            ("alternate", "application/atom+xml",
             f"{origin}/@{username}/feed.xml", f"@{username} on Loore"),
        ],
        "jsonld": {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": title[:110],
            "description": description,
            "author": author_person,
            "datePublished": iso_utc(published),
            "dateModified": iso_utc(modified),
            "publisher": {
                "@type": "Organization",
                "name": "Loore",
                "url": origin,
                "logo": {
                    "@type": "ImageObject",
                    "url": f"{origin}/loore-logo.png",
                },
            },
            "mainEntityOfPage": canonical,
            "image": og_image,
        },
    }
    if root.public_slug:
        meta["alternates"].append(
            ("alternate", "text/markdown",
             f"{canonical}.md", f"{title} (markdown)"))
    return "".join(parts), meta


def _public_roots_query(user, prompt_roots, query=None):
    """The user's living public thread tops (roots, and the public first
    entry under a private prompt root: utils/public_threads) — the same
    set the public JSON API serves. *prompt_roots* is the user's
    public_prompt_roots(): a public prompt root without a card is left
    out, and one with a card shows it (card_entries). *query* selects
    what to read (default: whole rows)."""
    query = query if query is not None else Node.query
    return _public_alive(query.filter(
        thread_top_filter(prompt_roots.bare),
        (Node.human_owner_id == user.id) | (Node.user_id == user.id),
    ))


def _public_roots_for(user, prompt_roots, limit, offset=0, slugged=False):
    """At most *limit* of the user's public roots from *offset* on,
    pinned first then newest; *slugged*: only those with a permalink to
    link by (PromptRoots.link_slug: a prompt root's card's, else its
    own)."""
    query = _public_roots_query(user, prompt_roots)
    if slugged:
        query = query.filter(prompt_roots.linked_filter())
    return (query.order_by(*public_root_order())
            .offset(offset).limit(limit).all())


def _has_public_roots(user):
    return _public_roots_query(
        user, public_prompt_roots(user.id),
        db.session.query(Node.id).select_from(Node)).first() is not None


# ---------------------------------------------------------------------------
# Routes: articles and profiles
# ---------------------------------------------------------------------------

def _canonical_redirect(path):
    """301 to *path* (the same page under the account's current handle,
    #253), keeping the query string; the fragment never reaches the
    server and browsers carry it over on their own. Not cacheable: a
    handle can be taken back, which flips the redirect's direction, and a
    browser that had pinned the old 301 would then bounce between the two
    URLs until its cache is cleared. Crawlers follow a 301 regardless."""
    if request.query_string:
        path = f"{path}?{request.query_string.decode('latin-1')}"
    resp = redirect(path, code=301)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _author(username):
    """(user, moved) for a /@<username> route: the account sharing
    publicly under the handle, now or formerly (moved=True: the page
    lives under user.username, so redirect once it is known to render).
    Resolved in the render path, after the page cache: a cache hit costs
    no query, and a redirect is never cached (only 200/410 are)."""
    from backend.utils.username_history import resolve_public_handle
    return resolve_public_handle(username)


@public_pages_bp.route("/@<username>/feed.xml")
def author_feed(username):
    if not _enabled():
        return Response("Not found", status=404, mimetype="text/plain")
    return _cached(lambda: _render_author_feed(username))


def _render_author_feed(username):
    user, moved = _author(username)
    count, updated = 0, None
    prompt_roots = public_prompt_roots(user.id) if user else None
    if user:
        # Over every public root (as before the feed held FEED_ENTRIES):
        # whether there is a feed, and when anything in it last changed.
        count, updated = _public_roots_query(
            user, prompt_roots, db.session.query(
                func.count(Node.id),
                func.max(func.coalesce(Node.updated_at, Node.created_at)),
            ).select_from(Node)).one()
    if not count:
        return Response("Not found", status=404, mimetype="text/plain")
    if moved:
        return _canonical_redirect(f"/@{user.username}/feed.xml")
    origin = base_url()
    feed_url = f"{origin}/@{username}/feed.xml"
    entries = []
    budget = RenderBudget()
    roots = _public_roots_for(user, prompt_roots, FEED_ENTRIES, slugged=True)
    cards = card_entries(roots, prompt_roots)
    for root in roots:
        # A public prompt root's entry is its card's (utils/public_threads).
        card = cards.get(root.id)
        shown = card or root
        content, interrupted = _piece(shown)
        title, body_md = split_title(content)
        if not budget.take(body_md + (
                interrupted["rest"] if interrupted else "")):
            break

        def render(text, node_id=shown.id):
            return render_markdown(text, budget, node_id=node_id)
        html = render(body_md) + _unsaid(interrupted, render)
        link = (f"{origin}/@{username}/"
                f"{prompt_roots.link_slug(root.id, root.public_slug)}")
        changed = max(n.updated_at or n.created_at for n in (root, shown))
        # A card's edit counts as a change of the feed too.
        if not isinstance(updated, datetime) or changed > updated:
            updated = changed
        entries.append(
            "<entry>"
            f"<title>{xml_escape(title)}</title>"
            f'<link rel="alternate" type="text/html" href="{xml_escape(link)}"/>'
            f"<id>{xml_escape(link)}</id>"
            f"<published>{xml_escape(iso_utc(_published_at(root)) or '')}</published>"
            f"<updated>{xml_escape(iso_utc(changed) or '')}</updated>"
            f'<content type="html">{xml_escape(html)}</content>'
            "</entry>")
    feed = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        f"<title>@{xml_escape(username)} on Loore</title>"
        f'<link rel="self" href="{xml_escape(feed_url)}"/>'
        f'<link rel="alternate" type="text/html" href="{xml_escape(origin)}/@{xml_escape(username)}"/>'
        f"<id>{xml_escape(feed_url)}</id>"
        f"<updated>{xml_escape(iso_utc(updated) or '')}</updated>"
        f"<author><name>{xml_escape(username)}</name></author>"
        + "".join(entries) + "</feed>")
    return Response(feed, mimetype="application/atom+xml")


# Browsers and link previews may keep a social card as long as the page
# cache keeps it (public_cache.TTL_SECONDS), so a card no client fetched
# again is at most that old after an edit or a takedown.
_CARD_CACHE_CONTROL = f"public, max-age={public_cache.TTL_SECONDS}"


def _cached_card(render_fn):
    """A social-card image through the page cache, so a repeat request
    does not draw it again. Only a drawn card (200) is stored: a 404 or a
    redirect draws nothing, and is answered live so that it can never
    outlive a change. The card's cache entry is dropped with its page's
    (public_cache.handle_paths, article_paths)."""
    resp = _cached(render_fn, cacheable_statuses=(200,), binary=True)
    if resp.status_code == 200:
        resp.headers["Cache-Control"] = _CARD_CACHE_CONTROL
    return resp


@public_pages_bp.route("/@<username>/<slug>/og.png")
def article_og_image(username, slug):
    """Per-article social card. Same visibility predicate as the page;
    rendering needs only the root's title."""
    if not _enabled():
        return Response("Not found", status=404, mimetype="text/plain")
    return _cached_card(lambda: _render_article_card(username, slug))


def _render_article_card(username, slug):
    user, node, _, moved = _resolve_permalink(username, slug)
    if node is None:
        return Response("Not found", status=404, mimetype="text/plain")
    if moved:
        return _canonical_redirect(f"/@{user.username}/{slug}/og.png")
    from backend.utils.og_image import render_article_card
    title, _body = split_title(_piece(node)[0])
    png = render_article_card(title, username, _published_at(node))
    return Response(png, mimetype="image/png")


@public_pages_bp.route("/@<username>/og.png")
def profile_og_image(username):
    if not _enabled():
        return Response("Not found", status=404, mimetype="text/plain")
    return _cached_card(lambda: _render_profile_card(username))


def _render_profile_card(username):
    user, moved = _author(username)
    if user is None or not _has_public_roots(user):
        return Response("Not found", status=404, mimetype="text/plain")
    if moved:
        return _canonical_redirect(f"/@{user.username}/og.png")
    from backend.utils.og_image import render_profile_card
    png = render_profile_card(username)
    return Response(png, mimetype="image/png")


@public_pages_bp.route("/@<username>/<slug>")
def article(username, slug):
    if not _enabled():
        return _shell_404()
    if slug.endswith(".md"):
        return _cached(lambda: _render_article_md(username, slug[:-3]))
    return _cached(lambda: _render_article(username, slug))


def _resolve_permalink(username, slug):
    """(user, node, tombstoned, moved). Only living public nodes by an
    opted-in author resolve (the toggle check lives in _public_alive); a
    soft-deleted row with this slug reports tombstoned for the 410.
    moved (#253): the URL used a former handle, or another case of the
    current one, and the caller should 301 to user.username — set only
    with a node, so a former handle never confirms more than the page
    that is public under the new one (a tombstone under it is a plain
    404; under another case of the current handle it keeps its 410, that
    is public already)."""
    user, moved = _author(username)
    if user is None:
        return None, None, False, False
    node = _public_alive(Node.query.filter(
        Node.human_owner_id == user.id,
        Node.public_slug == slug,
    )).first()
    if node is not None:
        return user, node, False, moved
    if moved == "former":
        return None, None, False, False
    tombstoned = db.session.query(Node.id).filter(
        Node.human_owner_id == user.id,
        Node.public_slug == slug,
        Node.deleted_at.isnot(None),
    ).first() is not None
    return user, None, tombstoned, False


def _gone(resp, user, username):
    """The 410 of a tombstone, cached only under the handle's own
    spelling (another letter case answers the same, uncached)."""
    return resp if username == user.username else _uncached(resp)


def _render_article(username, slug):
    user, node, tombstoned, moved = _resolve_permalink(username, slug)
    if node is None:
        if tombstoned:
            return _gone(_shell_410(), user, username)
        return _shell_404()
    if moved:
        return _canonical_redirect(f"/@{user.username}/{slug}")
    body, meta = _article_document(node, user)
    return _html(render_page(meta, body))


def _render_article_md(username, slug):
    user, node, tombstoned, moved = _resolve_permalink(username, slug)
    if node is None:
        if tombstoned:
            return _gone(Response("Not found", status=410,
                                  mimetype="text/plain"), user, username)
        return Response("Not found", status=404, mimetype="text/plain")
    if moved:
        return _canonical_redirect(f"/@{user.username}/{slug}.md")
    content = for_a_reader(node, node.get_content() or "").strip()
    footer = (f"\n\n---\n\nPublished by @{username} on Loore: "
              f"{base_url()}/@{username}/{slug}\n")
    return Response(content + footer,
                    mimetype="text/markdown; charset=utf-8")


@public_pages_bp.route("/@<username>")
def profile(username):
    """The newest PUBLIC_LISTING_PAGE_SIZE pieces; ?page=N for older
    ones. The page cache holds the first page only (it is keyed by path),
    so the later ones render on each request, a page's worth at most."""
    if not _enabled():
        return _shell_404()
    page = listing_page()
    if page > 1:
        return _render_profile(username, page)
    return _cached(lambda: _render_profile(username, 1))


def _render_profile(username, page):
    user, moved = _author(username)
    size = PUBLIC_LISTING_PAGE_SIZE
    prompt_roots = public_prompt_roots(user.id) if user else None
    roots = (_public_roots_for(user, prompt_roots, size + 1,
                               offset=(page - 1) * size)
             if user else [])
    has_older = len(roots) > size
    roots = roots[:size]
    # A user with nothing public is indistinguishable from a user that
    # doesn't exist — same as the JSON API's 404 parity. That holds for a
    # former handle too (#253): it redirects only to a page that renders.
    # A page past the last one is not found either.
    if not roots:
        return _shell_404()
    if moved:
        return _canonical_redirect(f"/@{user.username}")
    origin = base_url()
    canonical = f"{origin}/@{username}"
    page_url = canonical if page == 1 else f"{canonical}?page={page}"
    parts = [f"<h1>@{escape(username)}</h1>",
             '<section aria-label="Published pieces">']
    cards = card_entries(roots, prompt_roots)
    for root in roots:
        # A public prompt root's card shows its owner's first public
        # entry under it, not the prompt (utils/public_threads).
        card = cards.get(root.id)
        content = _piece(card or root)[0]
        title, body_md = split_title(content)
        preview = plain_excerpt(body_md or content, limit=300)
        when = iso_utc(_published_at(root)) or ""
        slug = prompt_roots.link_slug(root.id, root.public_slug)
        parts.append("<article>")
        if slug:
            parts.append(
                f'<h2><a href="{escape(origin)}/@{escape(username)}/'
                f'{escape(slug)}">{escape(title)}</a></h2>')
        else:
            parts.append(f"<h2>{escape(title)}</h2>")
        parts.append(
            f'<div class="ssr-meta"><time datetime="{escape(when)}">'
            f"{escape(when[:10])}</time></div>")
        parts.append(f"<p>{escape(preview)}</p>")
        parts.append("</article>")
    parts.append("</section>")
    if has_older:
        parts.append(
            f'<nav><a href="{escape(canonical)}?page={page + 1}">'
            "Older entries</a></nav>")

    description = f"Writing published by @{username} on Loore."
    meta = {
        "title": f"@{username} — Loore",
        "og_title": f"@{username}",
        "description": description,
        "canonical": page_url,
        "og_type": "profile",
        "image": f"{canonical}/og.png",
        "image_alt": f"@{username} on Loore",
        "twitter_card": "summary",
        "twitter_image": f"{origin}/loore-logo.png",
        "alternates": [
            ("alternate", "application/atom+xml",
             f"{canonical}/feed.xml", f"@{username} on Loore"),
        ],
        "jsonld": {
            "@context": "https://schema.org",
            "@type": "ProfilePage",
            "mainEntity": {
                "@type": "Person",
                "name": username,
                "url": canonical,
                "description": description,
            },
        },
    }
    if page > 1:
        # The app shows a profile from its first page whatever ?page says,
        # so a later page is for readers without JavaScript and crawlers
        # walking "Older entries": followed, not indexed. Every piece has
        # its own indexed page and sitemap entry.
        meta["robots"] = "noindex, follow"
    return _html(render_page(meta, "".join(parts)))


@public_pages_bp.route("/node/<int:node_id>")
def node_page(node_id):
    """/node/<id> is the id-addressed public thread URL. Public nodes get
    SSR with a canonical pointing at the pretty permalink; everything
    else gets the plain app shell (the SPA handles members' private
    views) with a 404 status and noindex.

    One URL per node: another spelling of the id (leading zeros) is
    redirected to it before the cache, so it never gets a cache entry of
    its own, one that a takedown's cache drop would miss."""
    if not _enabled():
        return _shell_404()
    canonical = f"/node/{node_id}"
    if request.path != canonical:
        return _canonical_redirect(canonical)
    return _cached(lambda: _render_node_page(node_id))


def _render_node_page(node_id):
    node = Node.query.get(node_id)
    if not _publicly_visible(node):
        return _shell_404()
    root = _public_root_of(node)
    owner_id = root.human_owner_id or root.user_id
    owner = User.query.get(owner_id) if owner_id else None
    if owner is None:
        return _shell_404()
    body, meta = _article_document(root, owner)
    return _html(render_page(meta, body))


# ---------------------------------------------------------------------------
# Sitemap
# ---------------------------------------------------------------------------

_MARKETING_PATHS = ["/", "/landing", "/why-loore", "/vision", "/how-to"]


@public_pages_bp.route("/sitemap.xml")
def sitemap():
    return _cached(_render_sitemap)


def _render_sitemap():
    origin = base_url()
    urls = [(f"{origin}{p}" if p != "/" else origin, None)
            for p in _MARKETING_PATHS]
    if _enabled():
        # Each thread top by the slug its card links to
        # (PromptRoots.link_slug: a public prompt root's card's, else its
        # own).
        prompt_roots = public_prompt_roots()
        rows = (db.session.query(
                    User.username, Node.id, Node.public_slug,
                    Node.updated_at, Node.created_at)
                .join(User, User.id == Node.human_owner_id)
                .filter(thread_top_filter(prompt_roots.bare),
                        Node.privacy_level == "public",
                        Node.deleted_at.is_(None),
                        prompt_roots.linked_filter(),
                        User.public_sharing_enabled.is_(True),
                        User.deleted_at.is_(None))
                .all())
        profiles = {}
        for username, top_id, own_slug, updated_at, created_at in rows:
            slug = prompt_roots.link_slug(top_id, own_slug)
            lastmod = updated_at or created_at
            urls.append((f"{origin}/@{username}/{slug}", lastmod))
            prev = profiles.get(username)
            if prev is None or (lastmod and lastmod > prev):
                profiles[username] = lastmod
        for username, lastmod in sorted(profiles.items()):
            urls.append((f"{origin}/@{username}", lastmod))
    entries = []
    for loc, lastmod in urls:
        lastmod_tag = ""
        if isinstance(lastmod, datetime):
            lastmod_tag = f"<lastmod>{lastmod.date().isoformat()}</lastmod>"
        entries.append(
            f"<url><loc>{xml_escape(loc)}</loc>{lastmod_tag}</url>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           + "".join(entries) + "</urlset>")
    return Response(xml, mimetype="application/xml")


# ---------------------------------------------------------------------------
# Marketing pages: per-route metadata, body stays the SPA's
# ---------------------------------------------------------------------------

_MARKETING_META = {
    "/": (
        "Loore — a place to become yourself",
        "Voice-first journaling with an AI that remembers. Uncover your "
        "lore. Unleash your hidden potential.",
    ),
    "/landing": (
        "Loore — uncover your lore",
        "Voice-first journaling with an AI that remembers. Uncover your "
        "lore. Unleash your hidden potential.",
    ),
    "/why-loore": (
        "Why Loore — a place to become yourself",
        "AI is powerful. Loore puts that power in service of something "
        "personal — understanding who you are and authoring who you're "
        "becoming.",
    ),
    "/vision": (
        "The Vision — from private reflection to effortless connection",
        "Loore is a complete ecosystem for self-authorship: a journal that "
        "grows into a living cycle of reflection, insight, sharing, and "
        "meaningful connection.",
    ),
    "/how-to": (
        "How to use Loore — practical tips & workflows",
        "Loore is flexible enough to fit how you think. The basics, plus "
        "workflows people use on Loore every day.",
    ),
    "/login": ("Sign in — Loore", "Sign in to Loore."),
    "/beta-thank-you": (
        "Thank you — Loore",
        "Thanks for your interest in the Loore Beta.",
    ),
    # The prices (the first-visit stories, 2026-12-14): the title the page
    # sets for itself (pages/PricingPage.js). The page sets no description
    # of its own, so the shell's default stays.
    "/pricing": ("Pricing — Loore", None),
}

# The web app's own description (frontend/public/index.html), for a page
# without one of its own: render_page removes the shell's tags.
_SHELL_DESCRIPTION = "Uncover your lore. Unleash your hidden potential."


def _marketing_page(path):
    title, description = _MARKETING_META[path]
    origin = base_url()
    canonical = origin if path == "/" else f"{origin}{path}"
    return _html(render_page({
        "title": title,
        "description": description or _SHELL_DESCRIPTION,
        "canonical": canonical,
    }))


@public_pages_bp.route("/")
def marketing_root():
    return _marketing_page("/")


@public_pages_bp.route("/landing")
def marketing_landing():
    return _marketing_page("/landing")


@public_pages_bp.route("/why-loore")
def marketing_why():
    return _marketing_page("/why-loore")


@public_pages_bp.route("/vision")
def marketing_vision():
    return _marketing_page("/vision")


@public_pages_bp.route("/how-to")
def marketing_howto():
    return _marketing_page("/how-to")


@public_pages_bp.route("/login")
def marketing_login():
    return _marketing_page("/login")


# The prices: the web app's page (it goes where an unknown address goes
# while payments are off, and the server has no prices then); its title
# here, for links shared before a browser runs the page.
@public_pages_bp.route("/pricing")
def marketing_pricing():
    return _marketing_page("/pricing")


@public_pages_bp.route("/beta-thank-you")
# The page's address until December 2026 (old links, old iPhone builds):
# the same page; the web app moves the address on.
@public_pages_bp.route("/alpha-thank-you")
def marketing_beta_thanks():
    return _marketing_page("/beta-thank-you")


# ---------------------------------------------------------------------------
# First letters: the head of a letter's page (COHORT_V1)
# ---------------------------------------------------------------------------

# INTRODUCED WORDING (docs/experiments/FIRST-LETTERS.md, "The link's
# preview"): what a messenger shows for the link of an open letter. Only
# the invitation's X handle is filled in, never anything of the letter.
LETTER_PREVIEW_TITLE = "A letter for @{handle}"
LETTER_PREVIEW_DESCRIPTION = (
    "Written for one person. Only @{handle} can read all of it.")
# A letter without a private part: anyone with the link reads all of it.
LETTER_PREVIEW_DESCRIPTION_NO_PRIVATE = "Written for one person: @{handle}."


def _open_letter(code):
    """The invitation behind /invitation/<code> while its link shows the
    letter to anyone holding it: COHORT_V1 on, the invitation neither
    accepted, declined nor closed, and made for an X handle. None
    otherwise. Reads the invitation's times and handle (and whether a
    private part exists, as the letter's own API says), never its
    text."""
    from backend.utils import cohort as ch
    if not ch.cohort_enabled():
        return None
    inv = ch.invitation_by_code(code)
    if inv is None or ch.public_state(inv) != "open":
        return None
    if not (inv.x_handle or "").strip():
        return None
    return inv


@public_pages_bp.route("/invitation/<code>")
def letter_page(code):
    """A letter's link, for the messengers and crawlers that read a page's
    head without running the web app (Peter, 2026-12-08: the preview
    should say the letter is personal to one account).

    The body is the web app's own page; the head says "A letter for
    @<handle>" only while the letter is open (_open_letter), the handle
    being what the letter's API gives anyone holding the link then. Every
    other case (the flag off, an unknown code, an accepted, declined or
    closed invitation, one without a handle) gets the web app's page
    unchanged, generic tags and status 200, so that the preview does not
    tell those cases apart.

    Records nothing: no first opening and no reading-record event (the
    page's own requests make those once it runs in a browser). Every
    answer is private and no-store, and noindex: never kept by the page
    cache or any shared cache, and never in a search engine.

    A failure never shows as an error page: a lookup or a head that fails
    is logged and the web app's page is served unchanged; when the built
    index.html itself can't be read, the answer is a 503, for which nginx
    serves its own copy of the page (error_page in configs/nginx*.txt).
    Without a build (dev, tests) it is the minimal shell, as for every
    server-rendered page."""
    try:
        body = _letter_page_html(code)
    except Exception:  # noqa: BLE001 - the person still gets the page
        current_app.logger.exception(
            "Letter page: the head could not be made; the web app's page "
            "is served unchanged")
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001 - nothing more to undo
            pass
        try:
            body = app_shell()
        except Exception:  # noqa: BLE001
            current_app.logger.exception(
                "Letter page: the built index.html could not be read")
            return _no_store_noindex(Response(
                "Service unavailable", status=503, mimetype="text/plain"))
    return _no_store_noindex(_html(body))


@public_pages_bp.route("/introduction/<token>")
def introduction_page(token):
    """The page a user made for the person they wrote to (introductions):
    the web app's page unchanged, for a token that works and one that
    does not alike, private, no-store and noindex. Nothing is looked up
    here; a preview never tells who wrote to whom."""
    try:
        body = app_shell()
    except Exception:  # noqa: BLE001 - nginx has its own copy
        current_app.logger.exception(
            "Introduction page: the built index.html could not be read")
        return _no_store_noindex(Response(
            "Service unavailable", status=503, mimetype="text/plain"))
    return _no_store_noindex(_html(body))


def _no_store_noindex(resp):
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


def _letter_page_html(code):
    """The letter page's HTML: the head of an open letter, else the web
    app's page unchanged."""
    inv = _open_letter(code)
    if inv is None:
        return app_shell()
    handle = inv.x_handle.strip()
    title = LETTER_PREVIEW_TITLE.format(handle=handle)
    description = (LETTER_PREVIEW_DESCRIPTION if inv.letter_private
                   else LETTER_PREVIEW_DESCRIPTION_NO_PRIVATE)
    origin = base_url()
    # The pictures and card size of the generic page (index.html): no
    # picture of its own for a letter.
    return render_page({
        "title": f"{title} — Loore",
        "og_title": title,
        "description": description.format(handle=handle),
        "robots": "noindex, nofollow",
        "image": f"{origin}/og-image.png",
        "twitter_card": "summary",
        "twitter_image": f"{origin}/loore-logo.png",
    })
