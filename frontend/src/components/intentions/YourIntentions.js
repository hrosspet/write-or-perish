import React, {
  useCallback, useEffect, useId, useLayoutEffect, useRef, useState,
} from 'react';
import { Link } from 'react-router-dom';
import api from '../../api';
import { IntentionEntry, SectionTitle } from '../IntentionsView';
import MarkdownBody from '../MarkdownBody';
import PublishDialog from './PublishDialog';
import { useToast } from '../../contexts/ToastContext';
import { useUser } from '../../contexts/UserContext';
import { isContentChanged } from '../../utils/markdown';
import { quotesNotPublicError } from '../../utils/sharedThread';
import {
  WORDS, itemsOf, sectionsWithOwn, traceOf,
} from '../../utils/intentionsPage';
import './intentions.css';

const TOAST_MS = 7000;

/** Which intention a button is for, told to those who don't see where it stands. */
const Named = ({ name }) => <>{' '}<span className="sr-only">“{name}”</span></>;

/**
 * A published intention: where it is, and "Take back", which asks once more
 * in place. When others read something else than what stands above, `said`
 * tells so, and the words they read are opened in the place of the link.
 */
function Published({ piece, busy, onTakeBack, said = null, children }) {
  const [asking, setAsking] = useState(false);
  const [theirs, setTheirs] = useState(false);
  const theirsId = useId();
  const yes = useRef(null);
  useEffect(() => { if (asking && yes.current) yes.current.focus(); }, [asking]);
  if (asking) {
    return (
      <div role="group" aria-label={WORDS.takeBackQuestion}
        onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); setAsking(false); } }}>
        <p className="own-said">{WORDS.takeBackQuestion}</p>
        <div className="own-acts">
          <button type="button" ref={yes} className="own-act own-act-main" disabled={busy} onClick={onTakeBack}>
            {WORDS.takeBack}
          </button>
          <button type="button" className="own-act" disabled={busy} onClick={() => setAsking(false)}>
            {WORDS.keepPublished}
          </button>
        </div>
      </div>
    );
  }
  const where = piece.url && (
    <Link className="own-act own-act-link" to={piece.url}>{WORDS.published(piece.published_at)}</Link>
  );
  return (
    <>
      {!piece.url && <p className="own-said">{WORDS.notReadable}</p>}
      {where && said && <p className="own-said">{said}</p>}
      <div className="own-theirs" id={theirsId}>
        {where && said && theirs && (
          <>
            <blockquote>{piece.text}</blockquote>
            {where}
          </>
        )}
      </div>
      <div className="own-acts">
        {where && (said ? (
          <button type="button" className="own-act" aria-expanded={theirs} aria-controls={theirsId}
            onClick={() => setTheirs(!theirs)}>
            {theirs ? WORDS.hideTheirs : WORDS.showTheirs}
          </button>
        ) : where)}
        {children}
        <button type="button" className="own-act" disabled={busy} onClick={() => setAsking(true)}>
          {WORDS.takeBack}
        </button>
      </div>
    </>
  );
}

/**
 * The Intentions page's list for an account that has Introductions: every
 * intention as IntentionsView shows it, with its buttons at its end
 * (docs/INTRODUCTIONS.md, "Inferred intentions" and "Published
 * intentions").
 *
 * The buttons' state comes from GET /intentions, which every change answers
 * anew, with the list itself: `onArtifact` puts that on the page. A button
 * names its entry by the server's key of its exact text, so one pressed on
 * an older page changes nothing: the list is then loaded again.
 */
export default function YourIntentions({ content, onArtifact }) {
  const { user } = useUser() || {};
  const { addToast } = useToast();
  const [own, setOwn] = useState(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errorAt, setErrorAt] = useState(null);
  const [traces, setTraces] = useState([]);
  const [dialog, setDialog] = useState(null);   // {key, entry, publishing, update}
  const root = useRef(null);
  const settle = useRef(null);                  // {key, top}: see below
  const shown = useRef(content);
  shown.current = content;

  const take = useCallback((state) => {
    setOwn(state);
    setFailed(false);
    if (state.artifact && state.artifact.content !== shown.current) onArtifact(state.artifact);
  }, [onArtifact]);

  const load = useCallback(async () => {
    try {
      take((await api.get('/intentions')).data);
    } catch (err) {
      setFailed(true);
    }
  }, [take]);

  // At first, and when the list changed by another way than a button here
  // (its edit form).
  const known = own && own.artifact ? own.artifact.content : null;
  useEffect(() => { if (known !== content) load(); }, [known, content, load]);

  // A press moves an entry or takes it away, also above the place it was
  // pressed at. What stands there now keeps its place on the screen, and
  // has the focus the button had.
  useLayoutEffect(() => {
    if (!settle.current || !root.current) return;
    const { key, top } = settle.current;
    settle.current = null;
    const el = [...root.current.querySelectorAll('[data-item]')].find((x) => x.dataset.item === key);
    if (!el) return;
    const moved = el.getBoundingClientRect().top - top;
    if (moved) window.scrollBy(0, moved);
    el.focus({ preventScroll: true });
  });
  const keepPlace = (key) => {
    const el = [...root.current.querySelectorAll('[data-item]')].find((x) => x.dataset.item === key);
    return el ? { key, top: el.getBoundingClientRect().top } : null;
  };

  /** Sends one change. Resolves to the new state, or to null: not done. */
  const send = async (key, request) => {
    setBusy(true);
    setErrorAt(null);
    try {
      return (await request()).data;
    } catch (err) {
      if (isContentChanged(err)) {
        addToast(WORDS.changedElsewhere, TOAST_MS);
        await load();
      } else {
        setErrorAt(key);
      }
      return null;
    } finally {
      setBusy(false);
    }
  };

  const press = async (what, section, items, entry) => {
    const { key, name } = entry.own;
    const state = await send(key, () => api.post(`/intentions/entries/${key}/${what}`));
    if (!state) return;
    settle.current = keepPlace(key);
    setTraces((prev) => [
      ...prev.filter((t) => t.key !== key),
      traceOf(items, section.title, key, {
        text: what === 'delete' ? WORDS.deleted(name) : WORDS.moved(name),
        deletedId: state.deleted ? state.deleted.id : null,
      })]);
    take(state);
  };
  const undo = async (trace) => {
    const state = await send(trace.key, () => api.post(`/intentions/deleted/${trace.deletedId}/restore`));
    settle.current = keepPlace(trace.key);
    setTraces((prev) => prev.filter((t) => t.key !== trace.key));
    if (state) take(state);
  };
  const takeBack = async (key, piece) => {
    const state = await send(key, () => api.delete(`/intentions/published/${piece.id}`));
    if (!state) return;
    settle.current = keepPlace(key);
    take(state);
  };
  // Only records it, and only for the text that is public now: this page
  // may be older than a change in another tab.
  const keepAsItIs = async (key, piece) => {
    const state = await send(key, () => api.post(`/intentions/entries/${key}/keep`, { text: piece.text }));
    if (!state) return;
    settle.current = keepPlace(key);
    take(state);
  };
  const publish = async (key, text) => {
    try {
      const { data } = await api.post(`/intentions/entries/${key}/publish`, { text });
      settle.current = keepPlace(key);
      setDialog(null);
      take(data);
      return null;
    } catch (err) {
      const quoted = quotesNotPublicError(err);
      if (quoted) return { text: quoted.message, quoted: quoted.quoted };
      if (isContentChanged(err)) {
        load();
        return { text: WORDS.changedWhileWriting, over: true };
      }
      const data = err.response && err.response.data;
      return { text: (data && data.code && data.error) || WORDS.failed };
    }
  };
  const closeDialog = () => {
    settle.current = keepPlace(dialog.key);
    setDialog(null);
  };

  const sections = sectionsWithOwn(content, known === content ? own.entries : null);
  if (!sections.some((s) => s.entries.length) && !traces.length) {
    // A text that is no list stays readable as it is written; one of
    // section titles only says so.
    return /[^\s]/.test((content || '').replace(/^#.*$/gm, ''))
      ? <MarkdownBody>{content}</MarkdownBody>
      : <p className="own-said">{WORDS.empty}</p>;
  }
  // A line of a section that is gone from the list keeps a place.
  const missing = [...new Set(traces.map((t) => t.section))]
    .filter((title) => !sections.some((s) => s.title === title))
    .map((title) => ({ title, entries: [] }));

  const buttons = (section, items, entry) => {
    const { key, kind, published } = entry.own;
    const open = (update = false) => { setErrorAt(null); setDialog({ key, entry: entry.own, publishing: own.publishing, update }); };
    if (kind === 'inferred') {
      return (
        <div className="own-acts">
          <button type="button" className="own-act own-act-main" disabled={busy}
            onClick={() => press('endorse', section, items, entry)}>
            {WORDS.mine}<Named name={entry.name} />
          </button>
          <button type="button" className="own-act" disabled={busy}
            onClick={() => press('delete', section, items, entry)}>
            {WORDS.delete}<Named name={entry.name} />
          </button>
        </div>
      );
    }
    if (kind !== 'endorsed') return null;
    if (published) {
      const asks = published.changed && own.publishing && !own.publishing.refusal;
      const read = published.others_read;
      const words = read === 'other' && published.changed ? WORDS.changedSince : WORDS[read];
      return (
        <Published key={`${published.id}-${published.published_at}`} piece={published} busy={busy}
          said={read && read !== 'all' ? words(published.published_at) : null}
          onTakeBack={() => takeBack(key, published)}>
          {asks && (
            <>
              <button type="button" className="own-act own-act-main" disabled={busy} onClick={() => open(true)}>
                {WORDS.update}
              </button>
              <button type="button" className="own-act" disabled={busy} onClick={() => keepAsItIs(key, published)}>
                {WORDS.keep}
              </button>
            </>
          )}
          {!asks && own.publishing && !own.publishing.refusal && (
            <button type="button" className="own-act" disabled={busy} onClick={() => open()}>{WORDS.change}</button>
          )}
        </Published>
      );
    }
    if (!own.publishing) return null;
    return (
      <div className="own-acts">
        <button type="button" className="own-act" disabled={busy} onClick={() => open()}>
          {WORDS.publish}<Named name={entry.name} />
        </button>
      </div>
    );
  };

  return (
    <div className="own" ref={root}>
      {failed && (
        <p className="own-said" role="alert">
          {WORDS.loadFailed}{' '}
          <button type="button" className="own-act own-act-main" onClick={load}>{WORDS.tryAgain}</button>
        </p>
      )}
      {[...sections, ...missing].map((section, i) => {
        const items = itemsOf(section, traces);
        if (!items.length) return null;
        return (
          <div key={i} className="own-section">
            {section.title && <SectionTitle section={section} />}
            {items.map(({ key, entry, trace }) => (trace ? (
              <div key={key} className="own-trace" data-item={key} tabIndex={-1}>
                <p>{trace.text}</p>
                {trace.deletedId !== null && (
                  <button type="button" className="own-act own-act-main" disabled={busy} onClick={() => undo(trace)}>
                    {WORDS.undo}
                  </button>
                )}
                {errorAt === key && <p className="own-error" role="alert">{WORDS.failed}</p>}
              </div>
            ) : (
              <div key={key} className="own-entry" data-item={key} tabIndex={-1}>
                <IntentionEntry entry={entry}>
                  {/* Until the server has said which buttons there are,
                      their place is kept. */}
                  {entry.own ? buttons(section, items, entry) : (known !== content && !failed && <div className="own-acts" />)}
                  {errorAt === key && <p className="own-error" role="alert">{WORDS.failed}</p>}
                </IntentionEntry>
              </div>
            )))}
          </div>
        );
      })}
      {own && own.published_apart.length > 0 && (
        <div className="own-section own-apart">
          <h2>{WORDS.apart}</h2>
          {own.published_apart.map((piece) => (
            <div key={piece.id} className="own-entry" data-item={`apart-${piece.id}`} tabIndex={-1}>
              <blockquote>{piece.text}</blockquote>
              <Published piece={piece} busy={busy} onTakeBack={() => takeBack(`apart-${piece.id}`, piece)} />
              {errorAt === `apart-${piece.id}` && <p className="own-error" role="alert">{WORDS.failed}</p>}
            </div>
          ))}
        </div>
      )}
      {dialog && (
        <PublishDialog
          start={dialog.entry.published && !dialog.update ? dialog.entry.published.text : dialog.entry.text}
          now={dialog.entry.published ? dialog.entry.published.text : null}
          username={user ? user.username : ''}
          maxChars={dialog.publishing.max_chars}
          refusal={dialog.publishing.refusal}
          onPublish={(text) => publish(dialog.key, text)}
          onClose={closeDialog}
        />
      )}
    </div>
  );
}
