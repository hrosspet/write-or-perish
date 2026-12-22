import React, {
  useCallback, useEffect, useRef, useState,
} from 'react';
import {
  MAX_NOTE_CHARS, OWN, OWN_POST_CHARS, TEXT, failText, nameOf, xUrl,
} from '../../utils/introductions';
import { AskFirst, GrowingText, Passage, Posts } from './parts';

/** Blank lines in what somebody wrote are paragraphs; the rest stays as typed. */
function Paragraphs({ text }) {
  return String(text || '').split(/\n\s*\n/).filter((p) => p.trim())
    .map((p, i) => <p key={i}>{p.trim()}</p>);
}

function Answer({ onAnswer }) {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const answer = async (kind) => {
    setBusy(true);
    setError('');
    try {
      await onAnswer(kind, note.trim());
    } catch (err) {
      setError(failText(err, OWN.answerFailed));
      setBusy(false);
    }
  };
  return (
    <div className="intro-answer">
      <label className="intro-label" htmlFor="intro-say-back">{TEXT.sayBack}</label>
      <GrowingText id="intro-say-back" className="intro-field-words" rows={3} value={note} disabled={busy}
        maxLength={MAX_NOTE_CHARS} onChange={(e) => setNote(e.target.value)} />
      <div className="intro-row">
        <button type="button" className="intro-btn" disabled={busy} onClick={() => answer('yes')}>{TEXT.letterYes}</button>
        <button type="button" className="intro-btn" disabled={busy} onClick={() => answer('no')}>{TEXT.letterNo}</button>
      </div>
      {error && <p className="intro-error" role="alert">{error}</p>}
    </div>
  );
}

function LeaveOut({ onAnswer }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const leave = async () => {
    setBusy(true);
    setError('');
    try {
      await onAnswer('leave_out', '');
    } catch (err) {
      setError(failText(err, OWN.leaveFailed));
      setBusy(false);
    }
  };
  return (
    <div className="intro-leave">
      <AskFirst label={TEXT.leaveMeOut} question={TEXT.leaveQuestion} yes={TEXT.leaveYes}
        no={TEXT.cancel} busy={busy} onYes={leave} />
      {error && <p className="intro-error" role="alert">{error}</p>}
    </div>
  );
}

/** One sentence in place of the letter: it is gone, or everything about them is. */
export function LetterSentence({ children, role }) {
  return <p className="intro-letter-sentence" role={role}>{children}</p>;
}

/**
 * The page of the person written to, as a letter: the message, what could
 * happen, their own posts, the answer, and how it came about. For the
 * person who made it (`letter.own`: at the link, and in the preview) one
 * line stands in place of everything that answers.
 *
 * *letter*: GET /introductions/page/<token>. *onAnswer(kind, note)*
 * resolves once the server has the answer; `letter.answered` then says it.
 */
export default function Letter({
  letter, onAnswer, titleId,
}) {
  const sender = nameOf(letter.sender);
  const { handle, username } = letter.sender || {};
  const { own } = letter;
  const thanksRef = useRef(null);
  const [justNow, setJustNow] = useState(false);
  const answer = useCallback(async (kind, note) => {
    await onAnswer(kind, note);
    setJustNow(true);
  }, [onAnswer]);
  // The buttons are gone once pressed: the thanks takes the focus.
  useEffect(() => {
    if (justNow && letter.answered && thanksRef.current) thanksRef.current.focus();
  }, [justNow, letter.answered]);

  return (
    <article className="intro-letter" aria-labelledby={titleId}>
      <h1 id={titleId} className="intro-statement">{TEXT.wrote(sender)}</h1>
      <div className="intro-letter-message">
        <Paragraphs text={letter.message} />
        <p className="intro-letter-from">
          {sender}
          {handle && (
            <>
              {' '}
              <a className="intro-link" href={xUrl(handle)} target="_blank" rel="noopener noreferrer">@{handle}</a>
            </>
          )}
          {/* The name is the sender's to choose, so the account's stands
              with it: nobody can pose as somebody else. */}
          {username && username !== sender && (
            <span className="intro-letter-account">{TEXT.onLoore(username)}</span>
          )}
        </p>
      </div>
      {letter.for_them && letter.for_them.trim() && (
        <Passage title={TEXT.event}><div className="intro-text"><Paragraphs text={letter.for_them} /></div></Passage>
      )}
      <Passage title={TEXT.restsOn}>
        <Posts posts={letter.posts || []} most={OWN_POST_CHARS} />
        <p className="intro-text">{TEXT.restsOnText}</p>
      </Passage>
      {own && <p className="intro-letter-own">{TEXT.ownPage}</p>}
      {!own && letter.answered && (
        <p className="intro-letter-sentence" ref={thanksRef} tabIndex={-1} role="status">
          {letter.answered === 'yes' ? TEXT.afterYes(sender) : TEXT.afterNo(sender)}
        </p>
      )}
      {!own && !letter.answered && <Answer onAnswer={answer} />}
      <footer className="intro-letter-foot">
        <h2>{TEXT.how}</h2>
        <p>{TEXT.howText(sender)}</p>
        <p>
          <a className="intro-link" href="/vision" {...(own && { target: '_blank', rel: 'noopener noreferrer' })}>
            {TEXT.whatLooreIs}
          </a>
        </p>
        {!own && <LeaveOut onAnswer={answer} />}
      </footer>
    </article>
  );
}
