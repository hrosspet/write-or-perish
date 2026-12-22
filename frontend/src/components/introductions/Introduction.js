import React, { useEffect, useRef, useState } from 'react';
import {
  MAX_NOTE_CHARS, OWN, POST_CHARS, TEXT, failText,
} from '../../utils/introductions';
import { GrowingText, Passage, Posts } from './parts';
import WriteToThem from './WriteToThem';

function NotThisOne({ id, busy, onSetAside }) {
  const [reason, setReason] = useState(null);
  const [note, setNote] = useState('');
  const first = useRef(null);
  useEffect(() => { if (first.current) first.current.focus(); }, []);
  return (
    <form className="intro-off" id={`intro-off-${id}`}
      onSubmit={(e) => { e.preventDefault(); onSetAside(reason, note.trim()); }}>
      <fieldset>
        <legend>{TEXT.whatsOff}</legend>
        {TEXT.reasons.map(([value, label], i) => (
          <label key={value}>
            <input type="radio" name={`intro-off-${id}`} value={value} checked={reason === value}
              ref={i === 0 ? first : undefined} onChange={() => setReason(value)} />
            {label}
          </label>
        ))}
      </fieldset>
      <label className="intro-label" htmlFor={`intro-off-note-${id}`}>{TEXT.anythingElse}</label>
      <GrowingText id={`intro-off-note-${id}`} rows={2} value={note} maxLength={MAX_NOTE_CHARS}
        onChange={(e) => setNote(e.target.value)} />
      <button type="submit" className="intro-btn" disabled={busy}>{TEXT.setAside}</button>
    </form>
  );
}

function AnswerOf({ answer }) {
  return (
    <div className="intro-their-answer">
      <p>{answer.kind === 'yes' ? TEXT.answeredYes : TEXT.answeredNo}</p>
      {answer.note && <blockquote>{answer.note}</blockquote>}
    </div>
  );
}

// Whether there is something in the writing part to come back to.
function begun({ message, page }) {
  return !!(page || message.message || message.for_them || message.state === 'drafting' || message.state === 'failed');
}

/**
 * One introduction, read like a page of a book. The left column is always
 * the reader, the right one always the other person; what the two have
 * together goes across both.
 *
 * `lightRef` is given the small light beside the title, which the light
 * that leaves the field flies to; `waiting` hides it until then. Set aside
 * just now, the introduction leaves a line in its place with Undo.
 */
export default function Introduction({
  introduction, sender, account, actions, waiting = false, lightRef,
}) {
  const { id, state, person, posts, answer, line } = introduction;
  const written = state === 'written';
  const [writing, setWriting] = useState(() => !written && begun(introduction));
  const [focusWriting, setFocusWriting] = useState(false);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const undoRef = useRef(null);
  // The button that set it aside is gone: Undo takes the focus.
  const [justSetAside, setJustSetAside] = useState(false);
  useEffect(() => {
    if (justSetAside && state === 'set_aside' && undoRef.current) undoRef.current.focus();
  }, [justSetAside, state]);

  const mark = async (next, reason, note) => {
    setBusy(true);
    setError('');
    try {
      await actions.mark(id, next, reason, note);
      setAsking(false);
      if (next === 'written') setWriting(false);
      setJustSetAside(next === 'set_aside');
    } catch (err) {
      setError(failText(err, OWN.stateFailed));
    } finally {
      setBusy(false);
    }
  };

  const write = () => {
    setWriting(true);
    setFocusWriting(true);
    setAsking(false);
  };

  const light = <span className="intro-light" ref={lightRef} data-waiting={waiting} aria-hidden="true" />;

  if (state === 'set_aside') {
    return (
      <div className="intro-one intro-one-aside" role="status">
        <p className="intro-aside-title">{introduction.title}</p>
        <p>
          {TEXT.isSetAside}{' '}
          <button type="button" ref={undoRef} className="intro-quiet" disabled={busy} onClick={() => mark('new')}>
            {TEXT.undo}
          </button>
        </p>
        {error && <p className="intro-error" role="alert">{error}</p>}
      </div>
    );
  }

  return (
    <article className="intro-one" aria-labelledby={`intro-title-${id}`}>
      <h2 id={`intro-title-${id}`}>{light}{introduction.title}</h2>
      {answer && <AnswerOf answer={answer} />}

      <div className="intro-spread intro-two">
        <div>
          <h3>{TEXT.you}</h3>
          <p className="intro-text">{introduction.yours}</p>
          {line && line.from && <p className="intro-note">{TEXT.from(line.from)}</p>}
        </div>
        <div>
          <h3>{TEXT.they}</h3>
          <p className="intro-text">{introduction.theirs}</p>
          <p className="intro-person">
            {person.name && `${person.name} `}
            <a className="intro-link" href={person.url} target="_blank" rel="noopener noreferrer">@{person.handle}</a>
          </p>
          <h3>{TEXT.ownWords}</h3>
          <Posts posts={posts} most={POST_CHARS} />
        </div>
      </div>

      <Passage title={TEXT.event} className="intro-event"><p>{introduction.event}</p></Passage>
      <Passage title={TEXT.first}><p>{introduction.first}</p></Passage>
      <div className="intro-spread">
        <Passage title={TEXT.givesYou}><p>{introduction.gives_you}</p></Passage>
        <Passage title={TEXT.givesThem}><p>{introduction.gives_them}</p></Passage>
      </div>
      <Passage title={TEXT.weak}><p>{introduction.weak}</p></Passage>

      {/* Writing opens where its button was; setting aside stays below it. */}
      {writing && (
        <WriteToThem introduction={introduction} sender={sender} account={account} actions={actions}
          takeFocus={focusWriting} onWritten={written ? null : () => mark('written')} />
      )}

      <div className="intro-acts">
        {written && (
          <p className="intro-wrote">
            {TEXT.youWrote}{' '}
            <button type="button" className="intro-quiet" disabled={busy} onClick={() => mark('new')}>
              {TEXT.notYet}
            </button>
          </p>
        )}
        {!writing && (written ? begun(introduction) && (
          <button type="button" className="intro-quiet" onClick={write}>{TEXT.message}</button>
        ) : (
          <button type="button" className="intro-btn intro-btn-main" onClick={write}>{TEXT.write}</button>
        ))}
        {!written && (
          <button type="button" className={writing ? 'intro-quiet' : 'intro-btn'} aria-expanded={asking}
            aria-controls={`intro-off-${id}`} onClick={() => setAsking(!asking)}>
            {TEXT.notThisOne}
          </button>
        )}
      </div>
      {asking && !written && (
        <NotThisOne id={id} busy={busy} onSetAside={(reason, note) => mark('set_aside', reason, note)} />
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
    </article>
  );
}

/** In the place of an introduction whose person asked to be left out: nothing of them is left. */
export function TheyLeft() {
  return <p className="intro-one intro-one-aside intro-note">{TEXT.theyLeft}</p>;
}

/** The introductions set aside earlier, folded, each with its way back. */
export function SetAsideList({ introductions, actions }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  if (!introductions.length) return null;
  const undo = async (id) => {
    setError('');
    try {
      await actions.mark(id, 'new');
    } catch (err) {
      setError(failText(err, OWN.stateFailed));
    }
  };
  return (
    <section className="intro-aside">
      <button type="button" className="intro-quiet" aria-expanded={open} aria-controls="intro-aside-list"
        onClick={() => setOpen(!open)}>
        {TEXT.setAsideList(introductions.length)}
      </button>
      {open && (
        <ul id="intro-aside-list">
          {introductions.map((i) => (
            <li key={i.id}>
              <span className="intro-aside-title">{i.title}</span>
              <span className="intro-person">
                {i.person.name && `${i.person.name} `}
                <a className="intro-link" href={i.person.url} target="_blank" rel="noopener noreferrer">@{i.person.handle}</a>
              </span>
              <button type="button" className="intro-quiet" onClick={() => undo(i.id)}>{TEXT.undo}</button>
            </li>
          ))}
        </ul>
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
    </section>
  );
}
