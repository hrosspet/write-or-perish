import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import api from '../api';
import { formatDate } from '../utils/date';
import { useUser } from '../contexts/UserContext';
import { authorLabel, sourceLabel } from '../utils/references';
import { highlightRuns } from '../utils/searchHighlight';
import { isAiAllowed, isAiUsageRefusedError } from '../utils/aiUsage';
import { PROVIDER_NAMES } from './BothProvidersDialog';

// Search by meaning sends the search words to an embedding model, so an
// account whose Default AI usage is None has no search (Peter, 2026-11-13;
// the server refuses it: backend/routes/search.py SEARCH_REFUSED_MESSAGE).
// The iPhone app says the same (SearchView).
export const SEARCH_NEEDS_AI_TITLE = 'Search needs AI';
export const SEARCH_NEEDS_AI_TEXT = 'Search needs AI to find things by '
  + 'meaning. Your Default AI usage is set to None, so Loore keeps your '
  + 'entries away from AI. You can change it in Account settings.';

// Search by meaning uses an embedding model from OpenAI. An account that
// answered that its background work stays with another provider has no
// search by meaning: no search data is computed for it (the server
// refuses the search with
// this code; backend/routes/search.py SEARCH_ONE_PROVIDER_MESSAGE). The
// user JSON carries the provider's id in `search_kept_to_provider`.
// The iPhone app says the same (SearchView).
export const SEARCH_ONE_PROVIDER_CODE = 'search_one_provider';
export const SEARCH_ONE_PROVIDER_TITLE = 'Search is off';
export function searchOneProviderText(provider) {
  const own = PROVIDER_NAMES[provider] || "your default model's provider";
  return 'Search by meaning is off for this account, in the app and in '
    + "the AI's search of your archive. Search data would be computed by "
    + `OpenAI, and you chose to keep your background work with ${own}. `
    + 'You can change this under Background tasks in Account settings on '
    + 'loore.org.';
}

/** The provider id of the server's one-provider refusal, else null. */
function oneProviderRefusal(err) {
  const data = err && err.response && err.response.data;
  if (!data || data.code !== SEARCH_ONE_PROVIDER_CODE) return null;
  return data.provider || 'unknown';
}

// In place of the search box and its results.
function SearchNeedsAi({
  onAccount,
  title = SEARCH_NEEDS_AI_TITLE,
  text = SEARCH_NEEDS_AI_TEXT,
}) {
  return (
    <div style={{ padding: '32px 28px', textAlign: 'center' }}>
      <p style={{
        fontFamily: 'var(--serif)',
        fontStyle: 'italic',
        fontSize: '1.3rem',
        fontWeight: 300,
        color: 'var(--text-muted)',
        margin: '0 0 16px 0',
      }}>
        {title}
      </p>
      <p style={{
        fontFamily: 'var(--sans)',
        fontSize: '0.95rem',
        fontWeight: 300,
        color: 'var(--text-secondary)',
        lineHeight: 1.7,
        maxWidth: '420px',
        margin: '0 auto 24px auto',
      }}>
        {text}
      </p>
      <button
        type="button"
        onClick={onAccount}
        style={{
          background: 'transparent',
          border: 'none',
          borderBottom: '1px solid var(--border)',
          padding: '0 0 2px 0',
          fontFamily: 'var(--sans)',
          fontSize: '0.9rem',
          fontWeight: 300,
          color: 'var(--accent)',
          cursor: 'pointer',
        }}
      >
        Account settings
      </button>
    </div>
  );
}

export const SEARCH_FAILED_TEXT = 'Search failed. Try again.';

const moreButtonStyle = (busy) => ({
  background: 'transparent',
  border: '1px solid var(--border)',
  borderRadius: '6px',
  padding: '6px 16px',
  fontSize: '13px',
  color: 'var(--text-secondary)',
  cursor: busy ? 'default' : 'pointer',
  fontFamily: 'var(--sans)',
});

const quietLineStyle = {
  marginTop: '8px',
  fontSize: '12px',
  color: 'var(--text-muted)',
};

/** What a keyword scan's status line says: how far back it read, or that
 * it read everything. `found` is the number of results shown. */
export function keywordScanLine(scan, found, externalOnly) {
  if (scan.exhausted) {
    return found === 0 ? 'No results found' : 'Searched everything';
  }
  const noun = externalOnly ? 'references' : 'entries';
  const backTo = scan.searchedBackTo
    ? `Searched back to ${formatDate(scan.searchedBackTo, { relative: false })}`
    : `Searched some of your ${noun}`;
  return found === 0 ? `Nothing yet. ${backTo}.` : backTo;
}

/** "N entries could not be read." for rows the server had to skip. */
export function unreadableLine(count, externalOnly) {
  const noun = externalOnly
    ? (count === 1 ? 'reference' : 'references')
    : (count === 1 ? 'entry' : 'entries');
  return `${count} ${noun} could not be read.`;
}

// Under a keyword scan's results: how far back it read, "Search further"
// while there is more to read, the rows it could not read, and a failed
// continuation. "No results found" only once everything was read.
function KeywordScanStatus({
  scan, found, externalOnly, continuing, continueFailed, onContinue,
}) {
  const line = keywordScanLine(scan, found, externalOnly);
  const canContinue = !scan.exhausted && !!scan.nextCursor;
  const nothingAtAll = scan.exhausted && found === 0;
  return (
    <div style={{ padding: nothingAtAll ? '24px' : '12px 20px', textAlign: 'center' }}>
      <div
        role="status"
        aria-live="polite"
        style={{
          color: 'var(--text-muted)',
          fontSize: nothingAtAll ? '14px' : '13px',
          marginBottom: canContinue ? '10px' : 0,
        }}
      >
        {line}
      </div>
      {canContinue && (
        <button
          type="button"
          onClick={onContinue}
          disabled={continuing}
          aria-label={continuing ? 'Searching further back' : 'Search further back'}
          style={moreButtonStyle(continuing)}
        >
          {continuing ? 'Searching...' : 'Search further'}
        </button>
      )}
      {continueFailed && (
        <div role="alert" style={quietLineStyle}>{SEARCH_FAILED_TEXT}</div>
      )}
      {scan.unreadable > 0 && (
        <div style={quietLineStyle}>{unreadableLine(scan.unreadable, externalOnly)}</div>
      )}
    </div>
  );
}

// Two surfaces share this modal: the Log (scope 'archive', the default —
// the user's own entries, with saved references merged into semantic
// results) and the References page (scope 'external' — saved references
// only, in both modes).
// `onOpenNode(id)` opens a result's thread once its node is in (App's
// useNodePrefetch: the modal closes, the page under it shows the spinner).
function SearchModal({ onClose, onOpenNode, scope = 'archive' }) {
  const { user } = useUser();
  const externalOnly = scope === 'external';
  const isAdmin = !!(user && user.is_admin);
  // An account set to None: no search by meaning. Admins keep their
  // keyword search; everyone else sees why there is no search.
  const accountAiOff = !!user && !isAiAllowed(user.default_ai_usage);
  // The server said the same (the setting changed elsewhere).
  const [refused, setRefused] = useState(false);
  // An account that keeps to a provider other than the embedding
  // model's: the same, with its own text. From the user JSON, or from
  // the server's refusal (the answer changed elsewhere).
  const [refusedProvider, setRefusedProvider] = useState(null);
  const keptToProvider = (user && user.search_kept_to_provider)
    || refusedProvider;
  const meaningOff = accountAiOff || !!keptToProvider;
  const searchOff = refused || (meaningOff && !isAdmin);
  const [query, setQuery] = useState('');
  // Semantic is the default for everyone; the Keyword toggle is admin-only.
  const [chosenMode, setMode] = useState('semantic'); // 'keyword' | 'semantic'
  const mode = meaningOff ? 'keyword' : chosenMode;
  const [showDateFilter, setShowDateFilter] = useState(false);
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [results, setResults] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [page, setPage] = useState(1);
  // Keyword search (admins): the parameters it started with, so "Search
  // further" and "Show more" continue that search, not the inputs as
  // they are now.
  const [keywordParams, setKeywordParams] = useState(null);
  // A keyword search with words reads the archive newest first for a
  // limited time per request (backend/routes/search.py): its answer says
  // how far back it looked (`searched_back_to`), whether it reached the
  // end (`exhausted`) and where to go on (`next_cursor`). Null for any
  // other answer (search by meaning, a search by dates only).
  const [scan, setScan] = useState(null);
  const [failed, setFailed] = useState(false);
  const [moreFailed, setMoreFailed] = useState(false);
  const inputRef = useRef(null);
  const debounceRef = useRef(null);
  // Every search gets a number; an answer to an older one is ignored.
  const generationRef = useRef(0);
  // The keyword request in flight, aborted by a newer search, a mode
  // switch or closing the modal.
  const abortRef = useRef(null);
  // "Search further" runs once at a time, also for two clicks in one tick.
  const continuingRef = useRef(false);
  const navigate = useNavigate();

  // Auto-focus input on mount
  useEffect(() => {
    if (inputRef.current) inputRef.current.focus();
  }, []);

  // Closing the modal stops the keyword request and drops its answer.
  useEffect(() => () => {
    generationRef.current += 1;
    if (abortRef.current) abortRef.current.abort();
  }, []);

  /** A new search number; aborts the keyword request in flight. */
  const nextGeneration = useCallback(() => {
    generationRef.current += 1;
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    continuingRef.current = false;
    return generationRef.current;
  }, []);

  /** Back to the state before any search. */
  const clearResults = useCallback(() => {
    setResults([]);
    setTotal(0);
    setHasSearched(false);
    setPage(1);
    setKeywordParams(null);
    setScan(null);
    setFailed(false);
    setMoreFailed(false);
    setLoading(false);
    setLoadingMore(false);
  }, []);

  // Search by meaning, 300 ms after the last change of the words or dates.
  const doSearch = useCallback(async (q, from, to) => {
    if (searchOff) return;
    const generation = nextGeneration();
    const trimmed = q.trim();
    if (!trimmed && !from && !to) {
      clearResults();
      return;
    }

    setLoading(true);
    setHasSearched(true);
    setPage(1);
    try {
      const params = {};
      if (trimmed) params.q = trimmed;
      if (from) params.from = from;
      if (to) params.to = to;
      params.per_page = 20;
      params.page = 1;
      if (externalOnly) params.scope = 'external';

      const res = await api.get('/search/semantic', { params });
      if (generation !== generationRef.current) return;
      setResults(res.data.results);
      setTotal(res.data.total);
    } catch (err) {
      if (generation !== generationRef.current) return;
      if (isAiUsageRefusedError(err)) {
        setRefused(true);
      } else if (oneProviderRefusal(err)) {
        setRefusedProvider(oneProviderRefusal(err));
      } else if (err.response?.status !== 400) {
        console.error('Search error:', err);
      }
      setResults([]);
      setTotal(0);
    } finally {
      if (generation === generationRef.current) setLoading(false);
    }
  }, [externalOnly, searchOff, nextGeneration, clearResults]);

  /** Take a keyword answer: a scan's (it has `exhausted`) or a page of a
   * search by dates only. */
  const takeKeywordAnswer = useCallback((data, append) => {
    const found = data.results || [];
    setResults((prev) => (append ? [...prev, ...found] : found));
    if (Object.prototype.hasOwnProperty.call(data, 'exhausted')) {
      setTotal(0);
      setScan((prev) => {
        const earlier = append ? prev : null;
        return {
          exhausted: !!data.exhausted,
          nextCursor: data.next_cursor || null,
          // An answer without a date keeps the one before it.
          searchedBackTo: data.searched_back_to
            || (earlier ? earlier.searchedBackTo : null),
          unreadable: (earlier ? earlier.unreadable : 0)
            + (data.unreadable || 0),
        };
      });
    } else {
      setScan(null);
      setTotal(data.total || 0);
    }
  }, []);

  // Keyword search starts on Enter only: each request reads entries for
  // up to 20 s on the server, so it never runs while typing.
  const startKeywordSearch = useCallback(async () => {
    if (searchOff) return;
    const generation = nextGeneration();
    if (debounceRef.current) clearTimeout(debounceRef.current);
    const trimmed = query.trim();
    if (!trimmed && !dateFrom && !dateTo) {
      clearResults();
      return;
    }
    const params = { per_page: 20 };
    if (trimmed) params.q = trimmed;
    if (dateFrom) params.from = dateFrom;
    if (dateTo) params.to = dateTo;
    if (externalOnly) params.scope = 'external';

    setResults([]);
    setTotal(0);
    setScan(null);
    setFailed(false);
    setMoreFailed(false);
    setLoadingMore(false);
    setKeywordParams(params);
    setPage(1);
    setHasSearched(true);
    setLoading(true);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await api.get('/search',
        { params: { ...params, page: 1 }, signal: controller.signal });
      if (generation !== generationRef.current) return;
      takeKeywordAnswer(res.data, false);
    } catch (err) {
      if (generation !== generationRef.current || controller.signal.aborted) {
        return;
      }
      if (isAiUsageRefusedError(err)) {
        setRefused(true);
      } else if (oneProviderRefusal(err)) {
        setRefusedProvider(oneProviderRefusal(err));
      } else {
        setFailed(true);
      }
      setResults([]);
    } finally {
      if (generation === generationRef.current) {
        setLoading(false);
        if (abortRef.current === controller) abortRef.current = null;
      }
    }
  }, [query, dateFrom, dateTo, externalOnly, searchOff, nextGeneration,
    clearResults, takeKeywordAnswer]);

  // "Search further" (a scan's next part) or "Show more" (the next page of
  // a search by dates only): only on a click, never by itself.
  const continueKeywordSearch = useCallback(async () => {
    if (!keywordParams || continuingRef.current) return;
    let params;
    if (scan) {
      if (scan.exhausted || !scan.nextCursor) return;
      params = { ...keywordParams, cursor: scan.nextCursor };
    } else {
      params = { ...keywordParams, page: page + 1 };
    }
    const generation = generationRef.current;
    continuingRef.current = true;
    const controller = new AbortController();
    abortRef.current = controller;
    setLoadingMore(true);
    setMoreFailed(false);
    try {
      const res = await api.get('/search', { params, signal: controller.signal });
      if (generation !== generationRef.current) return;
      takeKeywordAnswer(res.data, true);
      if (!scan) setPage((p) => p + 1);
    } catch (err) {
      if (generation !== generationRef.current || controller.signal.aborted) {
        return;
      }
      setMoreFailed(true);
    } finally {
      if (generation === generationRef.current) {
        continuingRef.current = false;
        setLoadingMore(false);
        if (abortRef.current === controller) abortRef.current = null;
      }
    }
  }, [keywordParams, scan, page, takeKeywordAnswer]);

  // Debounced search by meaning on query change (keyword search waits
  // for Enter).
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    if (mode !== 'semantic') return undefined;
    debounceRef.current = setTimeout(() => {
      doSearch(query, dateFrom, dateTo);
    }, 300);
    return () => clearTimeout(debounceRef.current);
  }, [query, dateFrom, dateTo, doSearch, mode]);

  const switchMode = () => {
    nextGeneration();
    clearResults();
    setMode(mode === 'keyword' ? 'semantic' : 'keyword');
  };

  const handleInputKeyDown = (e) => {
    if (e.key !== 'Enter' || mode !== 'keyword') return;
    if (e.nativeEvent && e.nativeEvent.isComposing) return;
    e.preventDefault();
    startKeywordSearch();
  };

  // Escape to close
  useEffect(() => {
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [onClose]);

  const handleResultClick = (id, e) => {
    if (e && (e.metaKey || e.ctrlKey)) {
      window.open(`/node/${id}`, '_blank');
    } else {
      onClose();
      if (onOpenNode) onOpenNode(id);
      else navigate(`/node/${id}`);
    }
  };

  // A reference opens its Loore page (as a References card does); the
  // page carries the "Open source" action.
  const handleReferenceClick = (id, e) => {
    if (e && (e.metaKey || e.ctrlKey)) {
      window.open(`/references/${id}`, '_blank');
    } else {
      onClose();
      navigate(`/references/${id}`);
    }
  };

  return (
    <div
      onClick={onClose}
      style={{
        position: 'fixed',
        top: 0, left: 0, right: 0, bottom: 0,
        backgroundColor: 'rgba(5, 4, 3, 0.75)',
        backdropFilter: 'blur(10px)',
        WebkitBackdropFilter: 'blur(10px)',
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'center',
        paddingTop: '12vh',
        zIndex: 1100,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: 'var(--bg-card)',
          border: '1px solid var(--border)',
          borderRadius: '12px',
          width: '640px',
          maxWidth: '90vw',
          maxHeight: '70vh',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: '0 24px 80px rgba(0,0,0,0.5)',
          overflow: 'hidden',
        }}
      >
        {searchOff && (refused || accountAiOff) ? (
          <SearchNeedsAi onAccount={() => { onClose(); navigate('/account#ai-usage'); }} />
        ) : searchOff ? (
          <SearchNeedsAi
            title={SEARCH_ONE_PROVIDER_TITLE}
            text={searchOneProviderText(keptToProvider)}
            onAccount={() => { onClose(); navigate('/account#background-tasks'); }}
          />
        ) : (<>
        {/* Search input row */}
        <div style={{
          display: 'flex',
          alignItems: 'center',
          padding: '16px 20px',
          borderBottom: '1px solid var(--border)',
          gap: '12px',
        }}>
          <span style={{ color: 'var(--text-muted)', fontSize: '18px', flexShrink: 0 }}>
            &#x2315;
          </span>
          <input
            ref={inputRef}
            type="text"
            placeholder={externalOnly ? 'Search your references...' : 'Search your entries...'}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleInputKeyDown}
            enterKeyHint="search"
            style={{
              flex: 1,
              // Allow the input to shrink below its placeholder width so the
              // toggle buttons stay on-screen on narrow (mobile) viewports
              // instead of being pushed off the right edge.
              minWidth: 0,
              background: 'transparent',
              border: 'none',
              outline: 'none',
              color: 'var(--text-primary)',
              fontSize: '16px',
              fontFamily: 'var(--sans)',
            }}
          />
          {isAdmin && !meaningOff && (
            <button
              onClick={switchMode}
              title={mode === 'semantic'
                ? 'Semantic: ranked by meaning. Click for exact keyword match.'
                : 'Keyword: exact match. Click for semantic (by meaning).'}
              style={{
                background: mode === 'semantic' ? 'var(--accent-subtle)' : 'transparent',
                border: '1px solid ' + (mode === 'semantic' ? 'var(--accent-dim)' : 'var(--border)'),
                borderRadius: '6px',
                padding: '4px 10px',
                fontSize: '12px',
                color: mode === 'semantic' ? 'var(--accent)' : 'var(--text-muted)',
                cursor: 'pointer',
                flexShrink: 0,
                fontFamily: 'var(--sans)',
              }}
            >
              {mode === 'semantic' ? 'Semantic' : 'Keyword'}
            </button>
          )}
          <button
            onClick={() => setShowDateFilter(!showDateFilter)}
            style={{
              background: showDateFilter ? 'var(--accent-subtle)' : 'transparent',
              border: '1px solid ' + (showDateFilter ? 'var(--accent-dim)' : 'var(--border)'),
              borderRadius: '6px',
              padding: '4px 10px',
              fontSize: '12px',
              color: showDateFilter ? 'var(--accent)' : 'var(--text-muted)',
              cursor: 'pointer',
              flexShrink: 0,
              fontFamily: 'var(--sans)',
            }}
          >
            Dates
          </button>
        </div>

        {/* Date filter row */}
        {showDateFilter && (
          <div style={{
            display: 'flex',
            alignItems: 'center',
            padding: '10px 20px',
            borderBottom: '1px solid var(--border)',
            gap: '10px',
            fontSize: '13px',
          }}>
            <span style={{ color: 'var(--text-muted)' }}>From</span>
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              style={{
                background: 'var(--bg-input)',
                border: '1px solid var(--border)',
                borderRadius: '4px',
                padding: '4px 8px',
                color: 'var(--text-primary)',
                fontSize: '13px',
                fontFamily: 'var(--sans)',
              }}
            />
            <span style={{ color: 'var(--text-muted)' }}>to</span>
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              style={{
                background: 'var(--bg-input)',
                border: '1px solid var(--border)',
                borderRadius: '4px',
                padding: '4px 8px',
                color: 'var(--text-primary)',
                fontSize: '13px',
                fontFamily: 'var(--sans)',
              }}
            />
            {(dateFrom || dateTo) && (
              <button
                onClick={() => { setDateFrom(''); setDateTo(''); }}
                style={{
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--text-muted)',
                  cursor: 'pointer',
                  fontSize: '13px',
                  padding: '2px 6px',
                }}
              >
                Clear
              </button>
            )}
          </div>
        )}

        {/* Results area */}
        <div style={{
          flex: 1,
          overflowY: 'auto',
          padding: '8px 0',
        }}>
          {loading && (
            <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
              Searching...
            </div>
          )}

          {!loading && failed && (
            <div role="alert" style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
              {SEARCH_FAILED_TEXT}
            </div>
          )}

          {/* A scan says "No results found" only once it has read
              everything (KeywordScanStatus); a search by meaning or by
              dates only knows its whole answer at once. */}
          {!loading && !failed && hasSearched && results.length === 0 && !scan && (
            <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
              No results found
            </div>
          )}

          {!loading && !hasSearched && (
            <div style={{ padding: '24px', textAlign: 'center', color: 'var(--text-muted)', fontSize: '14px' }}>
              {mode === 'keyword'
                ? (externalOnly ? 'Press Enter to search your references' : 'Press Enter to search your entries')
                : (externalOnly ? 'Type to search your references' : 'Type to search your entries')}
            </div>
          )}

          {!loading && results.map((r) => (
            <div
              key={`${r.kind || 'node'}-${r.id}`}
              onClick={(e) => (r.kind === 'external'
                ? handleReferenceClick(r.id, e)
                : handleResultClick(r.id, e))}
              style={{
                padding: '12px 20px',
                cursor: 'pointer',
                borderBottom: '1px solid var(--border)',
                transition: 'background-color 0.15s',
              }}
              onMouseEnter={(e) => e.currentTarget.style.backgroundColor = 'var(--bg-card-hover)'}
              onMouseLeave={(e) => e.currentTarget.style.backgroundColor = 'transparent'}
            >
              <div style={{
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                marginBottom: '4px',
              }}>
                <span style={{
                  fontSize: '11px',
                  color: 'var(--accent-dim)',
                  background: 'var(--accent-subtle)',
                  padding: '1px 6px',
                  borderRadius: '3px',
                  textTransform: 'uppercase',
                  letterSpacing: '0.5px',
                }}>
                  {r.kind === 'external' ? sourceLabel(r) : r.node_type}
                </span>
                {r.kind === 'external' && authorLabel(r) && (
                  <span style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                    {authorLabel(r)}
                  </span>
                )}
                <span style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                  {formatDate(r.created_at)}
                </span>
                {r.child_count > 0 && (
                  <span style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                    {r.child_count} {r.child_count === 1 ? 'reply' : 'replies'}
                  </span>
                )}
                {mode === 'semantic' && r.score != null && (
                  <span style={{
                    marginLeft: 'auto',
                    fontSize: '11px',
                    color: 'var(--accent)',
                    background: 'var(--accent-subtle)',
                    padding: '1px 6px',
                    borderRadius: '3px',
                  }} title="semantic relevance">
                    {Math.round(r.score * 100)}%
                  </span>
                )}
              </div>
              {r.kind === 'external' && r.title && (
                <div style={{
                  fontSize: '14px',
                  color: 'var(--text-primary)',
                  marginBottom: '2px',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}>
                  {r.title}
                </div>
              )}
              <div
                style={{
                  fontSize: '14px',
                  color: 'var(--text-secondary)',
                  lineHeight: '1.5',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  display: '-webkit-box',
                  WebkitLineClamp: 2,
                  WebkitBoxOrient: 'vertical',
                }}
              >
                {highlightRuns(r.snippet || r.preview).map((run, i) => (run.marked
                  ? <mark key={i}>{run.text}</mark>
                  : <React.Fragment key={i}>{run.text}</React.Fragment>))}
              </div>
            </div>
          ))}

          {!loading && !failed && scan && (
            <KeywordScanStatus
              scan={scan}
              found={results.length}
              externalOnly={externalOnly}
              continuing={loadingMore}
              continueFailed={moreFailed}
              onContinue={continueKeywordSearch}
            />
          )}

          {/* A search by dates only (no words) still counts its whole
              answer: its next page comes on a click. */}
          {!loading && !failed && !scan && mode === 'keyword' && hasSearched
            && total > results.length && (
            <div style={{ padding: '12px 20px', textAlign: 'center' }}>
              <button
                onClick={continueKeywordSearch}
                disabled={loadingMore}
                style={moreButtonStyle(loadingMore)}
              >
                {loadingMore ? 'Loading...' : `Show more (${results.length} of ${total})`}
              </button>
              {moreFailed && (
                <div role="alert" style={quietLineStyle}>{SEARCH_FAILED_TEXT}</div>
              )}
            </div>
          )}
        </div>
        </>)}
      </div>
    </div>
  );
}

export default SearchModal;
