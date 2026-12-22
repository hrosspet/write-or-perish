import React, { useEffect, useId, useRef, useState } from 'react';
import useEscapeKey from '../hooks/useEscapeKey';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import { refusalText } from './alchemy';

/**
 * Something Loore keeps for the meetings, shown whole and changed where it
 * stands: its note for next time, or what the person told it about
 * themselves. An empty field empties it. Without `onSave` it is only read.
 */
export default function KeptText({ title, value, empty, onSave, className = '' }) {
  const text = (value || '').trim();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const fieldRef = useRef(null);
  const openRef = useRef(null);
  const closed = useRef(false);
  const titleId = useId();

  // Into the field when it opens, back to the button when it closes.
  useEffect(() => {
    if (editing && fieldRef.current) {
      fieldRef.current.focus();
      fieldRef.current.setSelectionRange(fieldRef.current.value.length, fieldRef.current.value.length);
    } else if (closed.current && openRef.current) {
      closed.current = false;
      openRef.current.focus({ preventScroll: true });
    }
  }, [editing]);

  const close = () => {
    closed.current = true;
    setEditing(false);
    setError('');
  };
  const changed = draft.trim() !== text;
  const save = async () => {
    if (!changed || busy) return;
    setBusy(true);
    setError('');
    try {
      await onSave(draft.trim());
      close();
    } catch (err) {
      setError(refusalText(err, 'This was not saved. Your words are still here: try again.'));
    }
    setBusy(false);
  };
  useSubmitShortcut(fieldRef, save, editing && changed && !busy);
  useEscapeKey(close, editing && !busy);

  return (
    <section className={`alchemy-kept ${className}`} aria-labelledby={titleId}>
      <h3 id={titleId}>{title}</h3>
      {editing ? (
        <>
          <textarea
            ref={fieldRef} className="alchemy-field" rows={4} value={draft}
            onChange={(e) => setDraft(e.target.value)} aria-labelledby={titleId} readOnly={busy}
          />
          {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
          <div className="alchemy-buttons">
            <button type="button" className="alchemy-button" onClick={save} disabled={!changed || busy}>
              {busy ? 'Saving…' : 'Save'}
            </button>
            <button type="button" className="alchemy-quiet" onClick={close} disabled={busy}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          <p className="alchemy-text">{text || empty}</p>
          {onSave && <button
            ref={openRef} type="button" className="alchemy-quiet" aria-describedby={titleId}
            onClick={() => { setDraft(text); setEditing(true); }}
          >
            {text ? 'Change' : 'Write something'}
          </button>}
        </>
      )}
    </section>
  );
}
