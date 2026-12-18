import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import api from '../api';
import Bubble from '../components/Bubble';
import ReferenceFooter from '../components/ReferenceFooter';
import DeleteConfirmDialog from '../components/DeleteConfirmDialog';
import RecordsHeader, { WHAT_IS_A_REFERENCE } from '../components/RecordsHeader';
import { linkFromShare, SHARE_PARAMS } from '../components/SaveLinkField';
import SaveReferenceModal from '../components/SaveReferenceModal';
import NewTokenDialog from '../components/NewTokenDialog';
import { useToast } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';
import useReferenceSources from '../hooks/useReferenceSources';
import { asCardNode, sourceLabel } from '../utils/references';
import { searchShortcut } from '../utils/searchShortcut';

// The anchors of "Add from other sources" (in the Save a reference dialog
// since 2026-12-16, a section of the page before): a link to one of them
// opens the dialog with the part unfolded, at the X card, the clipper
// card, or the part's top. X's connect comes back with `?x_connect=…`
// and is taken as #x-bookmarks.
export const SOURCE_ANCHORS = ['sources', 'x-bookmarks', 'clipper'];

// The anchor of the dialog's PDF part (the PDF card's anchor until
// 2026-12-11; the Import page links it for a PDF someone else wrote).
// Since 2026-12-16 the PDF part is inside "Add from other sources".
export const PDF_ANCHOR = 'pdf';

const X_CONNECT = 'x_connect';

/**
 * Does this address ask for the Save a reference dialog? A link shared
 * into the page (`?save=…`, the manifest's share target) opens it with the
 * field filled; `#pdf` opens it with "Add from other sources" unfolded, on
 * the PDF part; a source's anchor or X's return opens it unfolded at that
 * card. Else null.
 */
export function addRequest(location) {
  const link = linkFromShare(location.search);
  if (link) return { link, focus: 'link' };
  const anchor = (location.hash || '').slice(1);
  if (anchor === PDF_ANCHOR) return { link: '', focus: 'pdf', sourcesOpen: true };
  const card = new URLSearchParams(location.search).has(X_CONNECT) ? 'x-bookmarks' : anchor;
  if (SOURCE_ANCHORS.includes(card)) {
    return {
      link: '', focus: 'sources', sourcesOpen: true, scrollTo: card === 'sources' ? null : card,
    };
  }
  return null;
}

// Each opening of the dialog has its own number, so a save that answers
// after its dialog was closed (or closed and opened again) closes and
// moves nothing.
let openings = 0;
const opening = (request) => request && { ...request, id: ++openings };

// The empty page's line.
const emptyLineStyle = {
  color: 'var(--text-muted)',
  fontFamily: 'var(--sans)',
  fontWeight: 300,
  fontSize: '0.95rem',
  lineHeight: 1.6,
  margin: '0 0 1.5rem 0',
};

/**
 * The References log (#232): everything the user saved that someone else
 * wrote (clipped pages, tweets, archive tweets, PDFs), newest saved first,
 * shown with the Log's cards. Mirrors Log so the two read as one family
 * (one header names both, RecordsHeader); cards open the reference page
 * the way Log cards open a thread. The header's plus opens Save a
 * reference (SaveReferenceModal; Peter, 2026-12-11): a link, and under it
 * "Add from other sources", folded, with a PDF someone else wrote and the
 * connections (ExternalImport: Community Archive, X Bookmarks, Chrome
 * clipper). The connections stood on the Import page until 2026-12-10 and
 * in a section of this page until 2026-12-16 (Peter: "Pls move this menu
 * into the dialog that opens after clicking the plus icon"). Their state
 * is held here (useReferenceSources), so a fetch or sync goes on when the
 * dialog closes. What a reference is, the paragraph at the top until
 * 2026-12-16, is behind the "?" beside the title (RecordsHeader's help).
 */
function ReferencesPage({ onSearchClick }) {
  const { user } = useUser();
  // The clipper's Chrome Web Store page, "" while it is not in the store.
  const clipperStoreUrl = (user && user.clipper_web_store_url) || '';
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState('');
  const [hasMore, setHasMore] = useState(false);
  const [page, setPage] = useState(1);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const { addToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const shortcut = searchShortcut();
  // The Save a reference dialog: null while closed, else what it opens
  // with ({ link, focus, sourcesOpen, scrollTo }). A link shared into the
  // page (the manifest's share target) opens it with the field filled,
  // and the person presses Save; #pdf, a source's anchor and X's return
  // open it with "Add from other sources" unfolded. The parameters and the
  // anchor then leave the address, so a reload does not open it again.
  const [adding, setAdding] = useState(() => opening(addRequest(location)));
  const openId = useRef(null);
  openId.current = adding ? adding.id : null;
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const shared = SHARE_PARAMS.some((name) => params.has(name));
    const anchor = (location.hash || '').slice(1);
    const asked = anchor === PDF_ANCHOR || SOURCE_ANCHORS.includes(anchor);
    if (!shared && !asked && !params.has(X_CONNECT)) return;
    const request = addRequest(location);
    if (request) setAdding(opening(request));
    SHARE_PARAMS.forEach((name) => params.delete(name));
    params.delete(X_CONNECT);
    const rest = params.toString();
    const hash = asked ? '' : location.hash;
    navigate(`${location.pathname}${rest ? `?${rest}` : ''}${hash}`, { replace: true });
  }, [location, navigate]);
  // The plus: "Add from other sources" folded, every time (Peter,
  // 2026-12-16: "The dialog should open with the menu collapsed").
  const openAdding = useCallback(() => setAdding(opening({ link: '', focus: 'link' })), []);
  // The empty page's line: unfolded, as the page showed the sources open
  // while it had no references.
  const openAddingAll = useCallback((focus) => setAdding(opening({
    link: '', focus, sourcesOpen: true,
  })), []);
  // While a new clipper token is on screen (shown once), Escape does not
  // close the dialog under it.
  const tokenShown = useRef(false);
  const closeAdding = useCallback(() => {
    if (!tokenShown.current) setAdding(null);
  }, []);
  // A save's answer closes its own dialog only: true when that dialog is
  // the one open.
  const closeIfOpen = useCallback((id) => {
    if (openId.current !== id) return false;
    openId.current = null;
    setAdding(null);
    return true;
  }, []);

  const handleSaved = useCallback((item) => {
    if (!item) return;
    setItems((prev) => [item, ...prev.filter((i) => i.id !== item.id)]);
  }, []);

  // Already saved: its card, when the list holds it, is shown (with the
  // text a fuller read may have just filled in); otherwise it is opened.
  const handleAlreadySaved = useCallback((item, data) => {
    const id = (item && item.id) || (data && data.id);
    if (!id) return;
    const card = document.getElementById(`reference-${id}`);
    if (!items.some((i) => i.id === id) || !card) {
      navigate(`/references/${id}`);
      return;
    }
    if (item) setItems((prev) => prev.map((i) => (i.id === id ? item : i)));
    if (card.scrollIntoView) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [items, navigate]);

  const fetchPage = useCallback((pageNum) => {
    const isFirst = pageNum === 1;
    if (isFirst) setLoading(true);
    else setLoadingMore(true);
    api.get('/external/items', { params: { sort: 'saved', page: pageNum, per_page: 20 } })
      .then((response) => {
        const { items: rows, has_more } = response.data;
        setItems((prev) => {
          // A reference saved while the first page loaded stays on top.
          if (isFirst) {
            const listed = new Set(rows.map((r) => r.id));
            return [...prev.filter((i) => !listed.has(i.id)), ...rows];
          }
          // A link saved at the top since (handleSaved) shifts the pages
          // by one; leave out what the list already shows.
          const shown = new Set(prev.map((i) => i.id));
          return [...prev, ...rows.filter((r) => !shown.has(r.id))];
        });
        setHasMore(!!has_more);
        setPage(pageNum);
      })
      .catch((err) => {
        console.error(err);
        setError('Error loading references.');
      })
      .finally(() => {
        setLoading(false);
        setLoadingMore(false);
      });
  }, []);

  useEffect(() => { fetchPage(1); }, [fetchPage]);

  // New references from a source (an archive fetch, an X sync, a
  // bookmarks file, a PDF): the list starts again at the newest page, with
  // "Load more" for the rest, as on the iPhone. A fetch can add hundreds,
  // so putting one page above the old list would hide the others and mix
  // the order. No loading state, which would hide the list.
  const refreshNewest = useCallback(() => {
    api.get('/external/items', { params: { sort: 'saved', page: 1, per_page: 20 } })
      .then((response) => {
        setItems(response.data.items || []);
        setHasMore(!!response.data.has_more);
        setPage(1);
      })
      .catch(() => { /* the list stays as it is */ });
  }, []);

  // The cards of "Add from other sources" keep their state here, not in
  // the dialog: a fetch or sync goes on when the dialog closes, its new
  // references reach the list, and its result is a toast while the cards
  // are not shown.
  const sources = useReferenceSources({ onItemsChanged: refreshNewest });
  tokenShown.current = !!sources.newToken;

  useEffect(() => {
    document.title = 'References — Loore';
    return () => { document.title = 'Loore'; };
  }, []);

  // Auto-load on scroll near bottom, as the Log does.
  useEffect(() => {
    if (!hasMore || loading || loadingMore) return undefined;
    const handleScroll = () => {
      const scrollBottom = window.innerHeight + window.scrollY;
      const docHeight = document.documentElement.scrollHeight;
      if (docHeight - scrollBottom < 300) fetchPage(page + 1);
    };
    window.addEventListener('scroll', handleScroll, { passive: true });
    handleScroll();
    return () => window.removeEventListener('scroll', handleScroll);
  }, [hasMore, loading, loadingMore, page, fetchPage]);

  const handleCardClick = (id, e) => {
    if (e && (e.metaKey || e.ctrlKey)) window.open(`/references/${id}`, '_blank');
    else navigate(`/references/${id}`);
  };

  const handleConfirmDelete = () => {
    if (!deleteTarget) return;
    const id = deleteTarget.id;
    api.delete(`/external/items/${id}`)
      .then(() => {
        addToast('Reference deleted', 3000);
        setItems((prev) => prev.filter((i) => i.id !== id));
      })
      .catch((err) => {
        console.error(err);
        addToast((err.response && err.response.data && err.response.data.error)
          || 'Error deleting reference.', 4000);
      })
      .finally(() => setDeleteTarget(null));
  };

  // What a reference is, and where the person's own writing goes (Peter,
  // 2026-12-10), behind the "?" beside the title since 2026-12-16 (Peter:
  // "move this text into a popup … Do it as it's done usually"). On a
  // touch device without a keyboard the search icon is named instead of a
  // shortcut.
  const help = {
    label: WHAT_IS_A_REFERENCE,
    content: (
      <p data-testid="references-intro" style={{ margin: 0 }}>
        A reference is something written by someone else that you save
        here, such as a web page, a tweet or a PDF. You can read and search
        it next to your own writing ({shortcut || 'the search icon above'}),
        and it stays out of your profile. For your own writing, use the{' '}
        <Link to="/import" style={{ color: 'var(--accent)' }}>Import page</Link>.
      </p>
    ),
  };
  // The header stays while the cards load or fail, so moving between
  // the Log and References keeps the names in their places; its plus
  // works in every state, and so does the dialog it opens.
  const header = (
    <RecordsHeader current="references" onSearchClick={onSearchClick} onAdd={openAdding} help={help} />
  );
  const pageStyle = { padding: '3rem 2rem 4rem', maxWidth: '720px', margin: '0 auto' };

  // A save that answers closes its dialog: a new link's card is then on
  // top of the list, a new PDF's comes with the newest page, and one saved
  // before is scrolled to or opened (handleAlreadySaved), with the toast
  // saying so. A refusal stays in the dialog. An answer that arrives after
  // its dialog was closed still puts a new card on the list and the toast
  // on screen, but closes no dialog opened since and opens no page; a
  // late refusal is a toast (SaveLinkField, PdfReferenceUpload).
  const dialogId = adding && adding.id;
  const dialog = adding && (
    <SaveReferenceModal
      initialUrl={adding.link}
      focus={adding.focus}
      sourcesOpen={!!adding.sourcesOpen}
      scrollTo={adding.scrollTo || null}
      sources={sources}
      onClose={closeAdding}
      onLinkSaved={(item) => { closeIfOpen(dialogId); handleSaved(item); }}
      onLinkAlreadySaved={(item, data) => {
        if (closeIfOpen(dialogId)) handleAlreadySaved(item, data);
        else if (item) setItems((prev) => prev.map((i) => (i.id === item.id ? item : i)));
      }}
      onPdfSaved={() => { closeIfOpen(dialogId); refreshNewest(); }}
      onPdfAlreadySaved={(id) => {
        if (closeIfOpen(dialogId)) handleAlreadySaved(null, { id });
      }}
    />
  );

  // One frame for every state: the header and the dialog keep their
  // places, so a dialog opened while the list loads (a shared link) stays
  // as it is, with what was typed, when the list arrives. A clipper token
  // just created is shown above the dialog, and stays if the dialog was
  // closed while it was created: it is shown only this once.
  const frame = (body) => (
    <div style={pageStyle}>
      {header}
      {body}
      {dialog}
      <NewTokenDialog
        token={sources.newToken ? sources.newToken.token : null}
        onClose={sources.closeToken}
      />
    </div>
  );

  if (loading) {
    return frame(<div style={{ color: 'var(--text-muted)' }}>Loading references...</div>);
  }
  if (error) {
    return frame(<div style={{ color: 'var(--accent)' }}>{error}</div>);
  }

  return frame(
    <>
      {/* No references yet: the ways to save one, both in the plus's
          dialog. "the sources below" until 2026-12-16, when the sources
          moved into the dialog; it opens with them unfolded here, as the
          page showed them open while it had no references. */}
      {items.length === 0 && (
        <p data-testid="references-empty" style={{ ...emptyLineStyle, color: 'var(--text-secondary)' }}>
          Nothing saved yet.{' '}
          <button type="button" className="loore-text-button" onClick={() => openAddingAll('link')}>
            Save a link or a PDF
          </button>
          , or{' '}
          <button type="button" className="loore-text-button" onClick={() => openAddingAll('sources')}>
            add references from other sources
          </button>
          .
          {clipperStoreUrl && (
            <>
              {' '}In Chrome, the{' '}
              <a href={clipperStoreUrl} target="_blank" rel="noopener noreferrer"
                data-testid="references-empty-clipper"
                style={{ color: 'var(--accent)' }}>
                Loore Clipper
              </a>
              {' '}saves the page you are reading with one key press.
            </>
          )}
        </p>
      )}
      {items.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          {items.map((item) => (
            // The id lets a link saved again scroll to its card.
            <div key={item.id} id={`reference-${item.id}`}>
              <Bubble
                node={asCardNode(item)}
                onClick={handleCardClick}
                footer={<ReferenceFooter item={item} />}
                tag={item.read_at ? `Read · ${sourceLabel(item)}` : sourceLabel(item)}
                actions={[
                  ...(item.url ? [{
                    label: 'Open source',
                    action: () => window.open(item.url, '_blank', 'noopener,noreferrer'),
                    color: 'var(--text-primary)',
                  }] : []),
                  {
                    label: 'Delete',
                    action: () => setDeleteTarget(item),
                    color: 'var(--accent)',
                  },
                ]}
              />
            </div>
          ))}
        </div>
      )}
      {loadingMore && <div style={{ padding: '20px', textAlign: 'center', color: 'var(--text-muted)' }}>Loading more...</div>}
      {hasMore && !loadingMore && (
        <div
          style={{ padding: '20px', textAlign: 'center', cursor: 'pointer', color: 'var(--text-muted)' }}
          onClick={() => fetchPage(page + 1)}
        >
          Load more...
        </div>
      )}
      <DeleteConfirmDialog
        open={deleteTarget !== null}
        mode="reference"
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleConfirmDelete}
      />
    </>,
  );
}

export default ReferencesPage;
