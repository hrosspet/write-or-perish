import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { GrowingText } from '../introductions/parts';
import useSubmitShortcut from '../../hooks/useSubmitShortcut';
import { WORDS } from '../../utils/intentionsPage';

/**
 * The text others will read of one intention, to be edited and published.
 *
 * `start` is what the field opens with, `now` what others read at present
 * (null when nothing is published). `refusal` ({code, text}): this account
 * can't publish; the dialog then says why instead of offering the field.
 * `onPublish(text)` resolves to null, or to {text, quoted, over} when it
 * was not published; with `over` this dialog can't publish any more.
 */
export default function PublishDialog({
  start, now, username, maxChars, refusal, onPublish, onClose,
}) {
  const [text, setText] = useState(start);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const card = useRef(null);
  const title = useRef(null);
  const field = useRef(null);

  // The title takes the focus, not the field: on a phone that would open
  // the keyboard over the text.
  useEffect(() => { if (title.current) title.current.focus({ preventScroll: true }); }, []);

  const over = text.trim().length - maxChars;
  const ready = !busy && !(error && error.over) && !!text.trim() && over <= 0;
  const publish = async () => {
    setBusy(true);
    setError(null);
    const failed = await onPublish(text);
    if (failed) {
      setError(failed);
      setBusy(false);
    }
  };
  useSubmitShortcut(field, publish, ready);

  const onKeyDown = (e) => {
    if (e.key === 'Escape' && !busy) {
      e.preventDefault();
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key !== 'Tab' || !card.current) return;
    const stops = card.current.querySelectorAll('a[href], button:not(:disabled), textarea');
    const [first, last] = [stops[0], stops[stops.length - 1]];
    const at = document.activeElement;
    if (e.shiftKey && (at === first || at === title.current)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && at === last) {
      e.preventDefault();
      first.focus();
    }
  };
  // A press beside the dialog closes it only while nothing is written.
  const onBeside = (e) => {
    if (e.target === e.currentTarget && !busy && text === start) onClose();
  };

  return (
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <div className="own-overlay" onMouseDown={onBeside} onKeyDown={onKeyDown}>
      <div className="own-dialog" ref={card} role="dialog" aria-modal="true" aria-labelledby="own-dialog-title">
        <h2 id="own-dialog-title" ref={title} tabIndex={-1}>
          {now === null ? WORDS.publishTitle : WORDS.changeTitle}
        </h2>
        {refusal ? (
          <>
            <p>{refusal.text}</p>
            <div className="own-dialog-acts">
              <button type="button" className="own-btn" onClick={onClose}>{WORDS.close}</button>
              {refusal.code === 'public_sharing_off' && (
                <Link className="own-btn own-btn-main" to="/account">{WORDS.settings}</Link>
              )}
            </div>
          </>
        ) : (
          <>
            <p>{WORDS.whoReads(username)}</p>
            <GrowingText ref={field} className="own-field" value={text} rows={4} aria-label={WORDS.field}
              onChange={(e) => setText(e.target.value)} disabled={busy} />
            {now !== null && now !== start && (
              <div className="own-now">
                <h3>{WORDS.readsNow}</h3>
                <blockquote>{now}</blockquote>
              </div>
            )}
            {now !== null && text.trim() !== now && <p className="own-note">{WORDS.replaces}</p>}
            {over > 0 && <p className="own-error" role="alert">{WORDS.tooLong(over)}</p>}
            {error && (
              <div className="own-error" role="alert">
                <p>{error.text}</p>
                {(error.quoted || []).map((q) => (
                  <p key={q.id}><Link className="own-link" to={`/node/${q.id}`}>{q.preview || `Entry #${q.id}`}</Link></p>
                ))}
              </div>
            )}
            <div className="own-dialog-acts">
              <button type="button" className="own-btn" onClick={onClose} disabled={busy}>
                {error && error.over ? WORDS.close : WORDS.cancel}
              </button>
              <button type="button" className="own-btn own-btn-main" onClick={publish} disabled={!ready}>
                {WORDS.publish}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
