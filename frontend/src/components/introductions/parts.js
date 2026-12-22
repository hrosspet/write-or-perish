import React, {
  forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState,
} from 'react';
import { OWN, TEXT, contactUrl, postDay, shortPost } from '../../utils/introductions';

// Small pieces shared by the pages of Introductions. Their look is in
// introductions.css.

/** A text field as tall as its text. */
export const GrowingText = forwardRef(function GrowingText({ value, className = '', rows = 1, ...rest }, ref) {
  const own = useRef(null);
  useImperativeHandle(ref, () => own.current, []);
  const fit = useCallback(() => {
    const el = own.current;
    if (!el) return;
    el.style.height = 'auto';
    if (el.scrollHeight) el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`;
  }, []);
  useLayoutEffect(fit, [value, fit]);
  useEffect(() => {
    window.addEventListener('resize', fit);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(fit);
    return () => window.removeEventListener('resize', fit);
  }, [fit]);
  return <textarea ref={own} rows={rows} value={value} className={`intro-field ${className}`} {...rest} />;
});

/** Copies *text*; says "Copied" on the button, or below it that it failed. */
export function CopyTextButton({ text, label, className = 'intro-btn', disabled }) {
  const [state, setState] = useState(null);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = async () => {
    clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(text);
      setState('copied');
      timer.current = setTimeout(() => setState(null), 2000);
    } catch (err) {
      setState('failed');
    }
  };
  return (
    <>
      <button type="button" className={className} onClick={copy} disabled={disabled}>
        <SameWidth shown={state === 'copied' ? TEXT.copied : label} widest={[label, TEXT.copied]} />
      </button>
      <span className="sr-only" role="status">{state === 'copied' ? TEXT.copied : ''}</span>
      {state === 'failed' && <p className="intro-error" role="alert">{OWN.copyFailed}</p>}
    </>
  );
}

/** A label that changes without the button changing its width. */
export function SameWidth({ shown, widest }) {
  return (
    <span className="intro-same-width">
      {widest.map((t) => <span key={t} aria-hidden="true">{t}</span>)}
      <span>{shown}</span>
    </span>
  );
}

/**
 * A quiet action that asks once more in place: the question takes the
 * button's place, with the two answers. Escape is the second answer.
 */
export function AskFirst({ label, question, yes, no, onYes, busy = false, className = 'intro-quiet' }) {
  const [asking, setAsking] = useState(false);
  const yesRef = useRef(null);
  const openRef = useRef(null);
  const back = useRef(false);
  useEffect(() => {
    if (asking && yesRef.current) yesRef.current.focus();
    if (!asking && back.current && openRef.current) openRef.current.focus();
    back.current = asking;
  }, [asking]);
  if (!asking) {
    return (
      <button type="button" ref={openRef} className={className} onClick={() => setAsking(true)}>
        {label}
      </button>
    );
  }
  return (
    <div className="intro-ask" role="group" aria-label={question}
      onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); setAsking(false); } }}>
      <p>{question}</p>
      <div className="intro-row">
        <button type="button" ref={yesRef} className="intro-btn" disabled={busy} onClick={onYes}>{yes}</button>
        <button type="button" className="intro-btn" disabled={busy} onClick={() => setAsking(false)}>{no}</button>
      </div>
    </div>
  );
}

/** Somebody's posts, word for word up to *most* characters, each with its day as the link to it. */
export function Posts({ posts, most }) {
  return (
    <ul className="intro-posts">
      {posts.map((post) => (
        <li key={post.url}>
          <blockquote cite={post.url}>
            {shortPost(post.text, most).map((paragraph, i) => <p key={i}>{paragraph}</p>)}
          </blockquote>
          <a className="intro-link" href={post.url} target="_blank" rel="noopener noreferrer">
            <time dateTime={post.date}>{postDay(post.date)}</time>
          </a>
        </li>
      ))}
    </ul>
  );
}

/** A heading and the text under it. */
export function Passage({ title, children, className = '', level: Level = 'h3' }) {
  return (
    <div className={`intro-passage ${className}`}>
      <Level className="intro-head">{title}</Level>
      {children}
    </div>
  );
}

/** How to reach somebody, in their own words; a link where it is certain where that leads. */
export function Contact({ contact }) {
  const url = contactUrl(contact);
  return (
    <div className="intro-row intro-contact">
      {url ? (
        <a className="intro-link" href={url} target="_blank" rel="noopener noreferrer">{contact}</a>
      ) : <span>{contact}</span>}
      <CopyTextButton text={contact} label={TEXT.copy} />
    </div>
  );
}

/** What went wrong while something saved itself, and the way to send it again. */
export function SaveState({ state, onRetry }) {
  if (state === 'failed') {
    return (
      <p className="intro-error" role="alert">
        {OWN.saveFailed}{' '}
        <button type="button" className="intro-quiet" onClick={onRetry}>{TEXT.tryAgain}</button>
      </p>
    );
  }
  return (
    <p className="intro-saved" role="status">
      {state === 'saving' ? OWN.saving : state === 'saved' ? OWN.saved : ''}
    </p>
  );
}
