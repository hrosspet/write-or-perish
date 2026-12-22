import React, {
  useCallback, useEffect, useRef, useState,
} from 'react';
import useAutosave from '../../hooks/useAutosave';
import {
  MAX_MESSAGE_CHARS, MAX_NAME_CHARS, OWN, TEXT, failText,
} from '../../utils/introductions';
import {
  CopyTextButton, GrowingText, SameWidth, SaveState,
} from './parts';
import LetterPreview from './LetterPreview';

/**
 * Writing to somebody: the message, which the person sends themselves, and
 * the page they can make for it. What is typed saves by itself. The draft
 * is offered only while the field is empty, so it never replaces words.
 */
export default function WriteToThem({
  introduction, sender, actions, onWritten, takeFocus = false,
}) {
  const { id, message: saved, page, person, posts } = introduction;
  const [message, setMessage] = useState(saved.message || '');
  const [forThem, setForThem] = useState(saved.for_them || '');
  // A username tells a stranger nothing, so the name is theirs to change;
  // it is kept with the page.
  const [name, setName] = useState((page && page.name) || (sender && sender.name) || '');
  const [preview, setPreview] = useState(false);
  const [updated, setUpdated] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const headingRef = useRef(null);
  const previewRef = useRef(null);
  const drafting = saved.state === 'drafting';

  useEffect(() => {
    if (takeFocus && headingRef.current) headingRef.current.focus();
  }, [takeFocus]);

  // A draft that just came: its words go into the fields.
  const wasDrafting = useRef(drafting);
  useEffect(() => {
    if (wasDrafting.current && saved.state === 'ready') {
      setMessage(saved.message || '');
      setForThem(saved.for_them || '');
    }
    wasDrafting.current = drafting;
  }, [drafting, saved]);

  useEffect(() => {
    if (!updated) return undefined;
    const timer = setTimeout(() => setUpdated(false), 2000);
    return () => clearTimeout(timer);
  }, [updated]);

  const saving = useAutosave(useCallback(
    ({ m, f }) => actions.saveMessage(id, m, f), [actions, id]));

  const act = async (work, fallback) => {
    setBusy(true);
    setError('');
    try {
      await work();
      return true;
    } catch (err) {
      setError(failText(err, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const draft = () => {
    saving.forget();
    act(() => actions.draftMessage(id), TEXT.messageFailed);
  };
  const makePage = async () => {
    const had = !!page;
    // The page's request carries both texts.
    saving.forget();
    if (await act(() => actions.makePage(id, message, forThem, name.trim()), OWN.pageFailed)) setUpdated(had);
    else saving.changed({ m: message, f: forThem });
  };
  const empty = !message.trim();
  const nameless = !name.trim();
  const username = sender && sender.username;

  return (
    <div className="intro-writing intro-spread">
      <div>
        <h3 id={`intro-message-${id}`} ref={headingRef} tabIndex={-1}>{TEXT.message}</h3>
        <GrowingText className="intro-field-words" rows={7} value={message} disabled={drafting}
          maxLength={MAX_MESSAGE_CHARS}
          aria-labelledby={`intro-message-${id}`}
          placeholder={TEXT.messagePlaceholder}
          onChange={(e) => { setMessage(e.target.value); saving.changed({ m: e.target.value, f: forThem }); }}
          onBlur={saving.flush} />
        {drafting && <p className="intro-note" role="status">{TEXT.draftingMessage}</p>}
        {saved.state === 'failed' && empty && !error
          && <p className="intro-error" role="alert">{TEXT.messageFailed}</p>}
        {empty && !drafting && (
          <button type="button" className="intro-btn" onClick={draft} disabled={busy}>{TEXT.draft}</button>
        )}
        <p className="intro-note">{TEXT.sendsNothing}</p>
        {!drafting && !empty && (
          <div className="intro-row">
            <CopyTextButton text={message} label={TEXT.copy} />
            <a className="intro-btn" href={person.url} target="_blank" rel="noopener noreferrer">{TEXT.openX}</a>
          </div>
        )}
        {onWritten && !drafting && !empty && (
          <button type="button" className="intro-quiet" onClick={onWritten}>{TEXT.haveWritten}</button>
        )}
        <SaveState state={saving.state} onRetry={saving.flush} />
      </div>
      <div>
        <h3>{TEXT.page}</h3>
        <p className="intro-text">{TEXT.pageText}</p>
        <label className="intro-label" htmlFor={`intro-name-${id}`}>{TEXT.yourName}</label>
        <input id={`intro-name-${id}`} type="text" className="intro-field intro-field-short" value={name}
          maxLength={MAX_NAME_CHARS} autoComplete="name" onChange={(e) => setName(e.target.value)}
          aria-describedby={username ? `intro-name-hint-${id}` : undefined} />
        {username && <p id={`intro-name-hint-${id}`} className="intro-note">{TEXT.yourNameHint(username)}</p>}
        <label className="intro-label" htmlFor={`intro-for-them-${id}`}>{TEXT.forThem}</label>
        <GrowingText id={`intro-for-them-${id}`} rows={4} value={forThem} disabled={drafting}
          maxLength={MAX_MESSAGE_CHARS}
          onChange={(e) => { setForThem(e.target.value); saving.changed({ m: message, f: e.target.value }); }}
          onBlur={saving.flush} />
        {page && (
          <div className="intro-page-made">
            <a className="intro-link intro-page-url" href={page.url} target="_blank" rel="noopener noreferrer">
              {page.url.replace(/^https?:\/\//, '')}
            </a>
            <p className="intro-note">{TEXT.notTold}</p>
          </div>
        )}
        <div className="intro-row">
          {page && <CopyTextButton text={page.url} label={TEXT.copyLink} />}
          <button type="button" className="intro-btn" onClick={makePage}
            disabled={busy || drafting || empty || nameless}>
            {page ? (
              <SameWidth shown={updated ? OWN.updated : TEXT.updatePage} widest={[TEXT.updatePage, OWN.updated]} />
            ) : TEXT.makePage}
          </button>
          <button type="button" ref={previewRef} className="intro-quiet" onClick={() => setPreview(true)}
            disabled={drafting || empty || nameless}>
            {TEXT.preview}
          </button>
          {page && (
            <button type="button" className="intro-quiet" disabled={busy}
              onClick={() => act(() => actions.takeDown(id), OWN.takeDownFailed)}>
              {TEXT.takeDown}
            </button>
          )}
        </div>
        <span className="sr-only" role="status">{updated ? OWN.updated : ''}</span>
        {error && <p className="intro-error" role="alert">{error}</p>}
      </div>
      {preview && (
        <LetterPreview
          letter={{ sender: { ...sender, name: name.trim() }, message, for_them: forThem, posts, answered: null }}
          onClose={() => { setPreview(false); if (previewRef.current) previewRef.current.focus(); }} />
      )}
    </div>
  );
}
