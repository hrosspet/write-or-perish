import React, {
  useCallback, useEffect, useRef, useState,
} from 'react';
import useAutosave from '../../hooks/useAutosave';
import {
  MAX_MESSAGE_CHARS, MAX_NAME_CHARS, OWN, TEXT, failText,
} from '../../utils/introductions';
import {
  AskFirst, CopyTextButton, GrowingText, SameWidth, SaveState,
} from './parts';
import LetterPreview from './LetterPreview';

/**
 * Writing to somebody: the message, which the person sends themselves, and
 * the page they can make for it. What is typed saves by itself. The draft
 * writes both texts, so it is offered only while both are empty.
 */
export default function WriteToThem({
  introduction, sender, account, actions, onWritten, takeFocus = false,
}) {
  const { id, message: saved, page, person, posts } = introduction;
  // The request for the page, while it is on its way: it carries both
  // texts too, so a newer one is sent after it.
  const making = useRef(null);
  const saving = useAutosave(useCallback(({ m, f }) => {
    const put = () => actions.saveMessage(id, m, f);
    return making.current ? making.current.then(put) : put();
  }, [actions, id]), `${account} message ${id}`);
  const [message, setMessage] = useState(saving.kept ? saving.kept.m : saved.message || '');
  const [forThem, setForThem] = useState(saving.kept ? saving.kept.f : saved.for_them || '');
  // A username tells a stranger nothing, so the name is theirs to change;
  // it is kept with the page.
  const [name, setName] = useState((page && page.name) || (sender && sender.name) || '');
  const [preview, setPreview] = useState(false);
  const [updated, setUpdated] = useState(false);
  // What the page was made with, if that was here: the server says only
  // the name it shows.
  const [made, setMade] = useState(null);
  const [asked, setAsked] = useState(false); // for a draft
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [left, setLeft] = useState(0);
  const [tookDown, setTookDown] = useState(false);
  const headingRef = useRef(null);
  const messageRef = useRef(null);
  const forThemRef = useRef(null);
  const makeRef = useRef(null);
  const previewRef = useRef(null);
  const drafting = saved.state === 'drafting';

  useEffect(() => {
    if (takeFocus && headingRef.current) headingRef.current.focus();
  }, [takeFocus]);

  // A draft that just came goes into the fields, and so does what was
  // changed in another tab or on another device: that not over something
  // typed here, nor into the field somebody is in.
  const { state: saveState, waiting } = saving;
  const texts = useRef(null);
  texts.current = { m: message, f: forThem };
  const wasDrafting = useRef(drafting);
  useEffect(() => {
    const drafted = wasDrafting.current && saved.state === 'ready';
    wasDrafting.current = drafting;
    if (drafting || waiting()) return;
    const now = { m: saved.message || '', f: saved.for_them || '' };
    const was = texts.current;
    if (now.m === was.m && now.f === was.f) return;
    const at = document.activeElement;
    if (drafted || at !== messageRef.current) setMessage(now.m);
    if (drafted || at !== forThemRef.current) setForThem(now.f);
    setMade(null); // the page may have been updated there too
  }, [drafting, saved.state, saved.message, saved.for_them, saveState, left, waiting]);

  // The same for the name on the page, unless it was changed here.
  const pageName = page && page.name;
  const wasNamed = useRef(name);
  useEffect(() => {
    if (!pageName || pageName === wasNamed.current) return;
    const before = wasNamed.current;
    wasNamed.current = pageName;
    setName((typed) => (typed === before ? pageName : typed));
  }, [pageName]);

  // The question about the page is gone with it: the button that makes
  // another one takes the focus, once it can.
  useEffect(() => {
    if (!tookDown || busy) return;
    makeRef.current.focus();
    setTookDown(false);
  }, [tookDown, busy]);

  useEffect(() => {
    if (!updated) return undefined;
    const timer = setTimeout(() => setUpdated(false), 2000);
    return () => clearTimeout(timer);
  }, [updated]);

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
  const draft = async () => {
    setAsked(true);
    await act(async () => {
      // A save that arrived after the request would end the draft.
      if (!(await saving.flush())) return;
      await actions.draftMessage(id);
      saving.forget();
    }, TEXT.messageFailed);
    setAsked(false);
  };
  // The texts save by themselves, whatever comes of the page.
  const makePage = async () => {
    const had = !!page;
    const ok = await act(() => {
      const request = actions.makePage(id, message, forThem, name.trim());
      making.current = request.catch(() => {});
      return request;
    }, OWN.pageFailed);
    making.current = null;
    if (!ok) return;
    setUpdated(had);
    setMade({ m: message, f: forThem, name: name.trim() });
    // A save that failed before may get through now, too.
    saving.flush();
  };
  const takeDown = async () => {
    if (await act(() => actions.takeDown(id), OWN.takeDownFailed)) setTookDown(true);
  };
  const leave = () => {
    saving.flush();
    setLeft((n) => n + 1);
  };
  const empty = !message.trim();
  const nameless = !name.trim();
  const closed = drafting || asked;
  const hint = TEXT.yourNameHint(name.trim(), sender);
  const behind = page && ((name.trim() !== page.name && !(made && made.name === name.trim()))
    || (made && (made.m.trim() !== message.trim() || made.f.trim() !== forThem.trim())));

  return (
    <div className="intro-writing intro-spread">
      <div>
        <h3 id={`intro-message-${id}`} ref={headingRef} tabIndex={-1}>{TEXT.message}</h3>
        <GrowingText ref={messageRef} className="intro-field-words" rows={7} value={message} disabled={closed}
          maxLength={MAX_MESSAGE_CHARS}
          aria-labelledby={`intro-message-${id}`}
          placeholder={TEXT.messagePlaceholder}
          onChange={(e) => { setMessage(e.target.value); saving.changed({ m: e.target.value, f: forThem }); }}
          onBlur={leave} />
        {drafting && <p className="intro-note" role="status">{TEXT.draftingMessage}</p>}
        {saved.state === 'failed' && empty && !error
          && <p className="intro-error" role="alert">{saved.error || TEXT.messageFailed}</p>}
        {empty && !forThem.trim() && !drafting && (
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
          aria-describedby={hint ? `intro-name-hint-${id}` : undefined} />
        {hint && <p id={`intro-name-hint-${id}`} className="intro-note">{hint}</p>}
        <label className="intro-label" htmlFor={`intro-for-them-${id}`}>{TEXT.forThem}</label>
        <GrowingText ref={forThemRef} id={`intro-for-them-${id}`} rows={4} value={forThem} disabled={closed}
          maxLength={MAX_MESSAGE_CHARS}
          onChange={(e) => { setForThem(e.target.value); saving.changed({ m: message, f: e.target.value }); }}
          onBlur={leave} />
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
          <button type="button" ref={makeRef} className="intro-btn" onClick={makePage}
            disabled={busy || closed || empty || nameless}>
            {page ? (
              <SameWidth shown={updated ? OWN.updated : TEXT.updatePage} widest={[TEXT.updatePage, OWN.updated]} />
            ) : TEXT.makePage}
          </button>
          <button type="button" ref={previewRef} className="intro-quiet" onClick={() => setPreview(true)}
            disabled={closed || empty || nameless}>
            {TEXT.preview}
          </button>
          {page && (
            <AskFirst label={TEXT.takeDown} question={TEXT.takeDownQuestion} yes={TEXT.takeDown} no={TEXT.cancel}
              busy={busy} onYes={takeDown} />
          )}
        </div>
        {page && <p className="intro-note" role="status">{behind ? TEXT.pageBehind : TEXT.pageChanges}</p>}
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
