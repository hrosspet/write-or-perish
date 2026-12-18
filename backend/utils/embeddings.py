"""Embedding generation + similarity for semantic search (#155).

Vectors are packed float32 blobs (stdlib array). Callers rank them with
rank_embeddings(), which has two paths:

* In Postgres with pgvector turned on (backend/utils/pgvector.py, #331),
  the database ranks a pgvector copy of each vector and returns only the
  top k rows; nothing else leaves the database.
* Everywhere else (sqlite, a database without the extension, before
  `flask pgvector-enable --apply`), a brute-force cosine scan over the
  user's rows, done in numpy in fixed-size chunks with a running top-k,
  so the cost is bounded by the chunk, not the archive: a 62k-node
  archive scores in ~0.2 s with a ~40 MB peak (12 MB of blobs plus the
  float64 working copy), where the previous pure-Python loop took ~8.6 s
  and held all 382 MB of blobs in the worker (#330 review; prod's largest
  archives are Twitter pre-fills of that size). Rows stream with
  .yield_per(EMBEDDING_SCAN_CHUNK) so the DB driver does not buffer the
  whole result set either.

Embedding calls use the OpenAI chat key (retrieval is 'chat' usage) and
log cost to APICostLog like every other provider call.
"""
import hashlib
import logging
import math
from array import array

import numpy as np
from sqlalchemy.exc import SQLAlchemyError

from backend.extensions import db
from backend.models import APICostLog
from backend.utils.cost import EMBEDDING_PRICE_PER_MTOK

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "text-embedding-3-small"
# The provider that runs EMBEDDING_MODEL: every embedding call sends its
# text there. An account that keeps its writing with another provider
# gets no embedding call (utils/profile_providers.kept_from_embeddings).
EMBEDDING_PROVIDER = "openai"
# Dimension of EMBEDDING_MODEL's vectors; the pgvector copies are typed to it.
EMBEDDING_DIM = 1536
# text-embedding-3-small hard-caps each input at 8191 tokens. We cap by
# chars (no tokenizer dependency). Prose runs ~4 chars/token in English but
# can be ~2.2 in Czech and lower still for code/CJK, so 30000 chars routinely
# blew past 8191 tokens and 400'd the whole batch. 16000 keeps typical
# token-dense prose under the limit; embed_texts halves-and-retries for any
# outlier that still trips it.
MAX_EMBED_CHARS = 16000
# Don't keep halving forever — 2000 chars is well under 8191 tokens for any
# realistic content, so if that still 400s we surface the error.
MIN_EMBED_CHARS = 2000


def content_hash(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def reference_index_filters():
    """What a saved reference needs, besides its owner's "External
    references" switch, to be sent to the embedding model by the search
    sweep (tasks/embeddings._candidate_external_items), as SQL conditions
    on ExternalItem joined to its owner (User): the account allows AI
    (#346), is not being deleted (#269), does not keep its writing with a
    provider other than the embedding model's, may run background work
    (payments, #438; nothing while payments are off), and the row is a
    saved reference (#352) that holds text. `flask
    external-references-on` counts with the same conditions."""
    from backend.models import ExternalItem, User
    from backend.utils.approval import background_work_clause
    from backend.utils.hidden_rows import account_on_hold_user_ids
    from backend.utils.privacy import AI_ALLOWED
    from backend.utils.profile_providers import kept_from_embeddings_clause
    return [
        User.default_ai_usage.in_(AI_ALLOWED),
        ~User.id.in_(account_on_hold_user_ids()),   # #269
        ~kept_from_embeddings_clause(),
        *background_work_clause(),
        # A Read pick nobody saved is not a reference (#352).
        ExternalItem.saved(),
        # A link saved without its text (Save a link, a page Loore could
        # not read) has nothing to embed; left in, it would come back in
        # every sweep ahead of older rows. Empty text is stored as it is,
        # never encrypted.
        ExternalItem.content != "",
    ]


def pack_vector(values):
    return array("f", values).tobytes()


def unpack_vector(blob):
    vec = array("f")
    vec.frombytes(blob)
    return vec


def cosine_similarity(a, b):
    """Reference scalar cosine (pure Python). top_k_similar is the scan;
    this stays as the definition it is tested against."""
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / math.sqrt(norm_a * norm_b)


def embed_texts(texts, api_key, user_id=None, request_type="embedding"):
    """Embed a batch of texts via OpenAI. Returns list of float lists.

    Logs cost per call (attributed to *user_id* when given). Raises on
    API errors — callers decide whether to retry or skip.
    """
    from openai import OpenAI

    client = OpenAI(api_key=api_key)
    # Cap by chars, then halve-and-retry if a token-dense input still exceeds
    # the 8191-token limit. Only the input that is over the limit is cut
    # shorter: a failed call is split in two and each half sent again, down
    # to the one input, whose cut is then halved. The other inputs of the
    # call keep the full cut. We only embed a prefix anyway (the head of a
    # node is representative for retrieval).
    texts = [t or "" for t in texts]
    spent = {"tokens": 0, "calls": 0}
    try:
        return _embed_with_cuts(
            client, texts, [MAX_EMBED_CHARS] * len(texts), spent)
    finally:
        if user_id is not None and spent["calls"]:
            # One row for all the calls of this batch that went through;
            # written also when a later call failed, so a billed call is
            # never left out.
            tokens = spent["tokens"]
            cost = int(tokens * EMBEDDING_PRICE_PER_MTOK)  # microdollars/Mtok
            db.session.add(APICostLog(
                user_id=user_id,
                model_id=EMBEDDING_MODEL,
                request_type=request_type,
                input_tokens=tokens,
                output_tokens=0,
                cost_microdollars=cost,
            ))


def _too_long(exc):
    return "maximum input length" in str(exc)


def _shorter_cut(text, cut):
    """Half the cut, halved again while the text would still be sent
    unchanged (it is shorter than the new cut); never below
    MIN_EMBED_CHARS."""
    new_cut = cut // 2
    while new_cut >= len(text) and new_cut > MIN_EMBED_CHARS:
        new_cut //= 2
    return max(new_cut, MIN_EMBED_CHARS)


def _embed_with_cuts(client, texts, cuts, spent):
    """Embed *texts*, each cut to its entry in *cuts*.

    On the token-limit error only the input that is too long gets a
    shorter cut. When one input of the call is longer than
    MIN_EMBED_CHARS (shorter ones are within the limit for any realistic
    text) its cut is halved and the call sent again, as before; with
    several such inputs the call is split in two halves sent on their
    own, down to the one input, so a call costs at most about two more
    requests per halving of the batch size. A single input that still
    fails at MIN_EMBED_CHARS raises. Vectors come back in input order;
    every call that went through is counted in *spent*."""
    try:
        response = client.embeddings.create(
            model=EMBEDDING_MODEL,
            input=[t[:cut] for t, cut in zip(texts, cuts)])
    except Exception as e:  # noqa: BLE001 — only the token-limit 400 retries
        if not _too_long(e):
            raise
        long_inputs = [i for i, (t, cut) in enumerate(zip(texts, cuts))
                       if min(len(t), cut) > MIN_EMBED_CHARS]
        if len(texts) > 1 and len(long_inputs) != 1:
            mid = len(texts) // 2
            return (_embed_with_cuts(client, texts[:mid], cuts[:mid], spent)
                    + _embed_with_cuts(client, texts[mid:], cuts[mid:], spent))
        i = long_inputs[0] if long_inputs else 0
        if cuts[i] <= MIN_EMBED_CHARS:
            raise
        cuts = list(cuts)
        new_cut = _shorter_cut(texts[i], cuts[i])
        logger.warning(
            "embed_texts: input over 8191 tokens at %d chars; "
            "retrying at %d chars", cuts[i], new_cut)
        cuts[i] = new_cut
        return _embed_with_cuts(client, texts, cuts, spent)
    spent["calls"] += 1
    spent["tokens"] += response.usage.total_tokens if response.usage else 0
    # API returns embeddings in input order
    return [item.embedding for item in response.data]


# Rows scored per numpy chunk. 2000 x 1536 float32 = 12 MB of blobs resident
# at a time (plus a float64 copy for the dot product, ~24 MB). Callers pass
# the same number to .yield_per() so the DB cursor streams in step with the
# scoring instead of buffering the whole archive client-side first.
EMBEDDING_SCAN_CHUNK = 2000


def top_k_similar(query_vector, rows, k=10, min_score=0.0):
    """Score (id, vector_blob) rows against *query_vector*; return the top
    *k* as [(id, score)] sorted desc, filtered by *min_score*.

    *rows* is any iterable of (id, blob) pairs — a list, or a
    `.yield_per(EMBEDDING_SCAN_CHUNK)` query — consumed one chunk at a
    time with a running top-k, so memory is bounded by the chunk, not
    the archive. Ties keep row order (stable), as the old global sort did.

    Two deliberate choices (#330 review):
    * Rows whose blob is not *query_vector*'s dimension are SKIPPED. The
      old zip()-based loop silently truncated to the shorter vector and
      produced a garbage score that could outrank real matches; a row
      embedded under a different model is better missing than wrong, and
      the sweep re-embeds it on its next pass.
    * The dot product accumulates in float64, as the Python loop did, so
      scores match the previous implementation to rounding and a match
      sitting on the min_score boundary does not flip.
    """
    query = np.asarray(query_vector, dtype=np.float64).ravel()
    q_norm = float(np.linalg.norm(query))
    if k <= 0 or query.size == 0 or q_norm == 0.0:
        return []
    dim = query.size
    blob_len = dim * 4  # float32
    best = []  # running top-k [(id, score)], sorted desc
    ids, blobs = [], []
    skipped = 0

    def flush():
        if not ids:
            return
        mat = np.frombuffer(b"".join(blobs), dtype=np.float32)
        mat = mat.reshape(len(ids), dim).astype(np.float64)
        norms = np.sqrt(np.einsum("ij,ij->i", mat, mat))
        scores = np.zeros(len(ids))
        # Zero-norm rows score 0.0, as cosine_similarity returns.
        np.divide(mat @ query, norms * q_norm, out=scores, where=norms > 0)
        keep = np.flatnonzero(scores >= min_score)
        if keep.size > k:
            keep = keep[np.argsort(-scores[keep], kind="stable")[:k]]
            keep.sort()
        best.extend((ids[i], float(scores[i])) for i in keep)
        best.sort(key=lambda pair: pair[1], reverse=True)
        del best[k:]
        ids.clear()
        blobs.clear()

    for row_id, blob in rows:
        if len(blob) != blob_len:
            skipped += 1
            continue
        ids.append(row_id)
        blobs.append(blob)
        if len(ids) >= EMBEDDING_SCAN_CHUNK:
            flush()
    flush()
    if skipped:
        logger.warning(
            "top_k_similar: skipped %d rows whose vector is not %d-dim "
            "(embedded under another model?)", skipped, dim)
    return best


def rank_embeddings(query_vector, query, source, k=10, min_score=0.0):
    """Top-*k* [(id, score)] of *query*, sorted desc, filtered by
    *min_score*. *query* selects (id, vector blob) rows of *source*
    (NodeEmbedding or ExternalItemEmbedding) with the caller's filters,
    not yet executed.

    With pgvector on, the database ranks the rows that have a matching
    copy and returns its top *k*; the few rows without one (embedded since
    the last copy sync) are scored here and merged in, so the result
    covers every row either way. Otherwise every row streams through
    top_k_similar, as before. A database error on the pgvector path rolls
    back to a savepoint, is logged (Sentry), and this process ranks in
    Python from then on.
    """
    from backend.utils import pgvector

    literal = None
    if k > 0 and pgvector.enabled():
        literal = pgvector.vector_literal(query_vector)
    if literal is not None:
        try:
            with db.session.begin_nested():
                in_db = pgvector.finite_scores(
                    pgvector.ranked_in_db(query, source, literal, k).all(),
                    min_score)
                rest = top_k_similar(
                    query_vector,
                    pgvector.without_copy(query, source).yield_per(
                        EMBEDDING_SCAN_CHUNK),
                    k=k, min_score=min_score)
        except SQLAlchemyError:
            logger.exception(
                "pgvector ranking failed; this process ranks in Python")
            pgvector.turn_off()
        else:
            merged = sorted(in_db + rest, key=lambda pair: pair[1],
                            reverse=True)
            return merged[:k]
    return top_k_similar(query_vector, query.yield_per(EMBEDDING_SCAN_CHUNK),
                         k=k, min_score=min_score)


def retrieve_relevant_snippets(user_id, query_text, exclude_node_ids,
                               api_key, k=4, min_score=0.35,
                               snippet_chars=400, query_vector=None):
    """Top-k archive snippets relevant to *query_text* for agentic context
    injection (#155). Returns [(node_id, created_at, snippet, score)].

    Excludes nodes already present in the conversation. Any failure is the
    caller's to swallow — retrieval must never break a completion.
    Pass *query_vector* to reuse an embedding computed by the caller
    (e.g. when the same query also ranks external references).
    """
    from backend.models import Node, NodeEmbedding

    if query_vector is None:
        query_vector = embed_texts(
            [query_text], api_key, user_id=user_id,
            request_type="embedding_query",
        )[0]

    rows = db.session.query(
        NodeEmbedding.node_id, NodeEmbedding.vector
    ).filter(
        NodeEmbedding.user_id == user_id,
        ~NodeEmbedding.node_id.in_(exclude_node_ids or [-1]),
    )
    from backend.utils.privacy import (
        PREFILL_PROVENANCES, withheld_prefill_clauses)
    if withheld_prefill_clauses(user_id):
        # After a no to the tweet seed, the AI's search of the archive
        # skips the tweets a pre-fill brought in (#662).
        from sqlalchemy import or_
        rows = rows.filter(~NodeEmbedding.node_id.in_(
            db.session.query(Node.id).filter(
                or_(Node.user_id == user_id, Node.human_owner_id == user_id),
                Node.provenance.in_(PREFILL_PROVENANCES))))
    ranked = rank_embeddings(query_vector, rows, NodeEmbedding, k=k,
                             min_score=min_score)
    if not ranked:
        return []

    nodes_by_id = {
        n.id: n for n in Node.query.filter(
            Node.id.in_([nid for nid, _ in ranked]),
            Node.deleted_at.is_(None),
        ).all()
    }
    results = []
    for node_id, score in ranked:
        node = nodes_by_id.get(node_id)
        if node is None:
            continue
        text = (node.get_content() or "").strip()
        if not text:
            continue
        snippet = text[:snippet_chars] + (
            "…" if len(text) > snippet_chars else "")
        results.append((node_id, node.created_at, snippet, score))
    return results


def retrieve_relevant_references(user_id, query_vector, k=4, min_score=0.35,
                                 snippet_chars=400):
    """Top-k of the user's external references (imported tweets/bookmarks)
    for an already-embedded query. Returns a list of dicts with the item's
    identity, a preview snippet, and its surfacing history — the metadata
    travels WITH the result so the model can weigh repetition itself.
    """
    from backend.models import ExternalItem, ExternalItemEmbedding

    rows = db.session.query(
        ExternalItemEmbedding.item_id, ExternalItemEmbedding.vector
    ).filter(
        ExternalItemEmbedding.user_id == user_id,
    )
    ranked = rank_embeddings(query_vector, rows, ExternalItemEmbedding, k=k,
                             min_score=min_score)
    if not ranked:
        return []

    items_by_id = {
        i.id: i for i in ExternalItem.query.filter(
            ExternalItem.id.in_([iid for iid, _ in ranked]),
            ExternalItem.user_id == user_id,
            ExternalItem.saved(),  # never a Read pick (#352)
        ).all()
    }
    results = []
    for item_id, score in ranked:
        item = items_by_id.get(item_id)
        if item is None:
            continue
        text = (item.get_content() or "").strip()
        if not text:
            continue
        snippet = text[:snippet_chars] + (
            "…" if len(text) > snippet_chars else "")
        results.append({
            "item_id": item.id,
            "source": item.source,
            "author_handle": item.author_handle,
            "title": item.title,
            "posted_at": item.posted_at,
            "snippet": snippet,
            "score": score,
            "surfaced_count": item.surfaced_count or 0,
            "last_surfaced_at": item.last_surfaced_at,
        })
    return results
