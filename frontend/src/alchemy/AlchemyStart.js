import React, { useId, useRef, useState } from 'react';
import MarkdownBody from '../components/MarkdownBody';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import { ACCOUNT_AI_OFF_TEXT, accountAiOff } from '../utils/aiUsage';
import { useUser } from '../contexts/UserContext';
import { refusalText } from './alchemy';

/** The book's name, who wrote it, and where it lives. */
export function BookTitle({ source, small = false }) {
  return (
    <header className={small ? 'alchemy-book-title alchemy-book-title-small' : 'alchemy-book-title'}>
      <h1>{source.title}</h1>
      {(source.author || source.url) && (
        <p>
          {source.author && <span>by {source.author}</span>}
          {source.url && (
            <a href={source.url} target="_blank" rel="noopener noreferrer" className="alchemy-link">
              The author's site
              <span className="sr-only"> (opens in a new tab)</span>
            </a>
          )}
        </p>
      )}
    </header>
  );
}

/** With several books: which one, before anything else. */
export function ChooseSource({ sources, onChoose, headingRef }) {
  return (
    <div className="alchemy-narrow">
      <h1 ref={headingRef} tabIndex={-1} className="alchemy-heading">Which book would you like to walk through?</h1>
      <ul className="alchemy-books">
        {sources.map((source) => (
          <li key={source.id}>
            <button type="button" className="alchemy-book-choice" onClick={() => onChoose(source)}>
              <span className="alchemy-book-choice-title">{source.title}</span>
              {source.author && <span className="alchemy-book-choice-author">by {source.author}</span>}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The author's warnings, as information: nothing to confirm. */
export function Warnings({ source }) {
  if (!source.warnings) return null;
  return (
    <section className="alchemy-warnings" aria-labelledby="alchemy-warnings-heading">
      <h2 id="alchemy-warnings-heading">What the author warns of</h2>
      <div className="alchemy-warnings-text">
        <MarkdownBody>{source.warnings}</MarkdownBody>
      </div>
      {source.warnings_url && (
        <p>
          <a href={source.warnings_url} target="_blank" rel="noopener noreferrer" className="alchemy-link">
            The warnings in the author's own words
            <span className="sr-only"> (opens in a new tab)</span>
          </a>
        </p>
      )}
    </section>
  );
}

/**
 * One question that may stay empty, and the button that begins the walk.
 * `onBegun` gets the server's answer.
 */
export function BeginForm({ onSubmit, onBegun, onCancel }) {
  const { user } = useUser() || {};
  const [aboutMe, setAboutMe] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const fieldRef = useRef(null);
  const fieldId = useId();
  const hintId = useId();
  const aiOff = accountAiOff(user);

  const submit = async (e) => {
    if (e) e.preventDefault();
    if (busy || aiOff) return;
    setBusy(true);
    setError('');
    try {
      await onBegun(await onSubmit(aboutMe.trim()));
    } catch (err) {
      setError(refusalText(err, 'The walk did not begin. What you wrote is still here: try again.'));
      setBusy(false);
    }
  };
  useSubmitShortcut(fieldRef, submit, !busy && !aiOff);

  return (
    <form className="alchemy-begin" onSubmit={submit}>
      <label htmlFor={fieldId}>Is there anything Loore should know before you begin?</label>
      <textarea
        id={fieldId} ref={fieldRef} className="alchemy-field" rows={4} value={aboutMe}
        onChange={(e) => setAboutMe(e.target.value)} aria-describedby={hintId} readOnly={busy}
      />
      <p id={hintId} className="alchemy-small">
        You can leave this empty. Loore uses it in these sessions only, and you can change it at
        any time.
      </p>
      {aiOff && <p className="alchemy-text">{ACCOUNT_AI_OFF_TEXT}</p>}
      {error && <p role="alert" className="alchemy-text alchemy-problem">{error}</p>}
      <div className="alchemy-buttons">
        <button type="submit" className="alchemy-button" disabled={busy || aiOff}>
          {busy ? 'One moment…' : 'Begin'}
        </button>
        {onCancel && (
          <button type="button" className="alchemy-quiet" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

/** What will happen, in plain sentences, under the book's name. */
export function WhatHappens({ own }) {
  return (
    <div className="alchemy-what">
      <p>
        Loore walks through {own ? 'it' : 'this book'} with you over months, one passage at a
        time. You say how you are, and Loore opens a passage that fits, shows it in the
        author's words and explains it in plain ones. What becomes clear to you goes, in your
        own words, into a document of yours, My instructions, until you no longer need the
        book, or Loore.
      </p>
      <p>This is not therapy, and Loore is not a teacher.</p>
    </div>
  );
}
