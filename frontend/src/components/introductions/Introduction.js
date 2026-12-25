import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  MAX_NOTE_CHARS, OWN, TEXT, cardFirst, nameOf, named, thinkPath,
} from '../../utils/introductions';
import { Contact, GrowingText } from './parts';
import { CardForm } from './Card';
import { Person, Texts } from './Match';
import useAct from './useAct';
import WriteToThem from './WriteToThem';

/** What was off with one that is set aside already: optional, and kept with it. */
function WhatsOff({ id, onKeep }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState(null);
  const [note, setNote] = useState('');
  const [kept, setKept] = useState(false);
  const { busy, error, act } = useAct();
  const first = useRef(null);
  useEffect(() => { if (open && first.current) first.current.focus(); }, [open]);
  if (kept) return <p role="status">{TEXT.reasonKept}</p>;
  if (!open) {
    return <button type="button" className="intro-quiet" onClick={() => setOpen(true)}>{TEXT.whatsOff}</button>;
  }
  const keep = async (e) => {
    e.preventDefault();
    if (await act(() => onKeep(reason, note.trim()), OWN.stateFailed)) setKept(true);
  };
  return (
    <form className="intro-off" onSubmit={keep}>
      <fieldset>
        <legend className="sr-only">{TEXT.whatsOff}</legend>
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
      <button type="submit" className="intro-btn" disabled={busy || !(reason || note.trim())}>{TEXT.keepReason}</button>
      {error && <p className="intro-error" role="alert">{error}</p>}
    </form>
  );
}

/** In the place of an introduction that is not for the person, with its way back. */
function SetAside({ introduction, actions, justNow }) {
  const { id, title, person } = introduction;
  const { busy, error, act } = useAct();
  const undoRef = useRef(null);
  // The button that set it aside is gone: Undo takes the focus.
  useEffect(() => { if (justNow && undoRef.current) undoRef.current.focus(); }, [justNow]);
  // Of somebody who was asked once it isn't said that they don't know.
  const plain = introduction.taken_back || (!!person && person.kind === 'archive');
  return (
    <div className="intro-one intro-one-aside">
      <p className="intro-aside-title">{title}</p>
      <p>
        <span role="status">{plain ? TEXT.isSetAsideArchive : TEXT.isSetAside}</span>{' '}
        <button type="button" ref={undoRef} className="intro-quiet" disabled={busy}
          onClick={() => act(() => actions.mark(id, 'new'), OWN.stateFailed)}>
          {TEXT.undo}
        </button>
      </p>
      <WhatsOff id={id} onKeep={(reason, note) => actions.mark(id, 'set_aside', reason, note)} />
      {error && <p className="intro-error" role="alert">{error}</p>}
    </div>
  );
}

/** No, or no answer: the same words. Nothing of the other person is here any more. */
function Over({ introduction }) {
  const { asked, own } = introduction;
  return (
    <div className="intro-one intro-one-aside intro-over">
      <p className="intro-aside-title">{TEXT.over}</p>
      <p>{TEXT.overFor(asked.at)}</p>
      {/* Which one it was; the whole text is further down the page. */}
      {own && <blockquote className="intro-words"><p>{own.text.trim().split('\n')[0]}</p></blockquote>}
    </div>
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

/** The way into the thread of the two, while it is open to the person. */
export function ThreadLink({ thread, main = false }) {
  if (thread.id == null) return <p className="intro-note">{TEXT.threadGone}</p>;
  return <Link className={main ? 'intro-btn intro-btn-main' : 'intro-link'} to={`/node/${thread.id}`}>{TEXT.openThread}</Link>;
}

/**
 * Both said yes: their thread, or how each reaches the other.
 * `focus`: it stands where the button was just pressed.
 */
export function Met({ sentence, name, thread = null, contact, yours, focus = false }) {
  const ref = useRef(null);
  useEffect(() => { if (focus && ref.current) ref.current.focus(); }, [focus]);
  return (
    <div className="intro-met" role="status">
      <p className="intro-met-yes" ref={ref} tabIndex={-1}>{sentence}</p>
      {thread ? (
        <>
          {thread.id != null && <p>{TEXT.thread}</p>}
          <div className="intro-met-thread"><ThreadLink thread={thread} main /></div>
        </>
      ) : (
        <>
          <p className="intro-label">{TEXT.reach(name)}</p>
          <Contact contact={contact} />
          <p className="intro-note">{TEXT.haveYours(yours)}</p>
        </>
      )}
    </div>
  );
}

/**
 * Word for word what the other person reads if they are asked, or has
 * read (`label`): the same introduction from their side, and the reader's
 * own card and intention. While a form with the card is open, it says what
 * stands in the form: `typed` comes from one elsewhere on the page.
 */
export function TheirSide({ introduction, card: saved, typed, name, onSaveCard, label = TEXT.theyRead(name) }) {
  const {
    id, their_side: theirs, own, asked, in_thread: inThread,
  } = introduction;
  const [open, setOpen] = useState(false);
  const [changing, setChanging] = useState(false);
  const [typedHere, setTypedHere] = useState(null);
  const card = { ...saved, ...(changing ? typedHere : typed) };
  const ownName = card.name || card.username;
  const texts = named(theirs, ownName);
  const at = `intro-their-side-${id}`;
  const contact = !inThread && (asked ? asked.contact : card.contact);
  return (
    <div className="intro-their-side">
      <button type="button" className="intro-quiet" aria-expanded={open} aria-controls={at} onClick={() => setOpen(!open)}>
        {label}
      </button>
      {open && (
        <div id={at} className="intro-other-page">
          <Texts texts={texts} name={ownName} level="h3" nested />
          <Person nested intention={own} person={{
            kind: 'loore', name: ownName, username: card.username,
            about: card.about, url: `/@${card.username}`,
          }} />
          {contact && <p className="intro-note">{TEXT.theyReadContact(contact)}</p>}
          {changing ? (
            <CardForm id={`${at}-card`} card={saved} onEdit={setTypedHere} onCancel={() => setChanging(false)}
              onSave={async (next) => { await onSaveCard(next); setChanging(false); }} />
          ) : !typed && (
            <button type="button" className="intro-quiet" onClick={() => setChanging(true)}>{TEXT.cardChange}</button>
          )}
        </div>
      )}
    </div>
  );
}

// Whether there is something in the writing part to come back to.
function begun({ message, page }) {
  return !!message && !!(page || message.message || message.for_them
    || message.state === 'drafting' || message.state === 'failed');
}

/**
 * One introduction for the person who searched, read in the order that
 * matters: what the two could do, and then who the other one is.
 *
 * With somebody on Loore the person asks Loore to introduce them, and
 * waits; to somebody of the Community Archive they write themselves.
 *
 * `lightRef` is given the small light beside the title, which the light
 * that leaves the field flies to; `waiting` hides it until then.
 */
export default function Introduction({
  introduction, card, sender, account, actions, waiting = false, lightRef, level = 'h2',
}) {
  const { id, state, person, answer } = introduction;
  const written = state === 'written';
  const { busy, error, act } = useAct();
  const [writing, setWriting] = useState(() => !written && begun(introduction));
  const [focusWriting, setFocusWriting] = useState(false);
  const [filling, setFilling] = useState(false); // the card, before Loore asks
  const [typed, setTyped] = useState(null); // what stands in it
  // What was pressed here, for the focus: its button is gone afterwards.
  const [pressed, setPressed] = useState(null);
  // A yes read on arriving is the news and stands at the top.
  const [metBefore] = useState(state === 'met');
  const askedRef = useRef(null);
  useEffect(() => {
    if (pressed === 'asked' && state === 'asked' && askedRef.current) askedRef.current.focus();
  }, [pressed, state]);

  const mark = async (next) => {
    if (!(await act(() => actions.mark(id, next), OWN.stateFailed))) return;
    if (next === 'written') setWriting(false);
    setPressed(next);
  };
  const introduce = async () => {
    if (cardFirst(card, introduction.in_thread)) {
      setFilling(true);
      return;
    }
    if (await act(() => actions.ask(id), OWN.notAsked)) setPressed('asked');
  };
  const takeBack = () => act(() => actions.withdraw(id), OWN.stateFailed);
  const write = () => {
    setWriting(true);
    setFocusWriting(true);
  };

  if (state === 'set_aside') {
    return <SetAside introduction={introduction} actions={actions} justNow={pressed === 'set_aside'} />;
  }
  if (state === 'over') return <Over introduction={introduction} />;
  if (!person) {
    // Asked, and an intention it was written from is not public any more.
    return (
      <div className="intro-one intro-one-aside">
        <p>{introduction.asked ? TEXT.asked(introduction.asked.at) : OWN.gone}</p>
        {introduction.asked && (
          <p>{introduction.asked.ended_by_you ? TEXT.endedByYou : TEXT.waitingUnknown}</p>
        )}
        {introduction.asked && (
          <button type="button" className="intro-quiet" disabled={busy} onClick={takeBack}>{TEXT.takeBack}</button>
        )}
        {error && <p className="intro-error" role="alert">{error}</p>}
      </div>
    );
  }

  const name = nameOf(person);
  const archive = person.kind === 'archive';
  const light = <span className="intro-light" ref={lightRef} data-waiting={waiting} aria-hidden="true" />;
  const met = state === 'met' && (
    <Met sentence={TEXT.saidYes(name)} name={name} thread={introduction.thread} contact={introduction.contact}
      yours={introduction.asked.contact} />
  );
  const think = <Link className="intro-btn" to={thinkPath(id)}>{TEXT.think}</Link>;
  return (
    <article className="intro-one" aria-labelledby={`intro-title-${id}`}>
      {metBefore && met}
      <Texts texts={introduction} name={name} titleId={`intro-title-${id}`} light={light} level={level} />
      {answer && <AnswerOf answer={answer} />}
      <Person person={person} intention={introduction.intention} guess={introduction.guess} posts={introduction.posts} />

      {!metBefore && met}
      {state === 'asked' && (
        <p className="intro-text intro-asked" ref={askedRef} tabIndex={-1} role="status">
          {TEXT.asked(introduction.asked.at)}{' '}
          {introduction.asked.ended_by_you ? TEXT.endedByYou : TEXT.waiting(name, introduction.in_thread)}
        </p>
      )}
      {/* Writing opens where its button was; the other two stay below it. */}
      {writing && (
        <WriteToThem introduction={introduction} sender={sender} account={account} actions={actions}
          takeFocus={focusWriting} onWritten={written ? null : () => mark('written')} />
      )}
      {filling && state === 'new' && (
        <CardForm id={`intro-ask-card-${id}`} card={card} needed={!introduction.in_thread} lead={TEXT.cardAsk} label={TEXT.introduce}
          onEdit={setTyped} onCancel={() => setFilling(false)} onSave={async (next) => {
            await actions.saveCard(next);
            await actions.ask(id);
            setPressed('asked');
            setFilling(false);
          }} />
      )}
      {!filling && (
        <div className="intro-acts">
          {written && (
            <p className="intro-wrote">
              {TEXT.youWrote}{' '}
              <button type="button" className="intro-quiet" disabled={busy} onClick={() => mark('new')}>
                {TEXT.notYet}
              </button>
            </p>
          )}
          {archive && !writing && (written ? begun(introduction) && (
            <button type="button" className="intro-quiet" onClick={write}>{TEXT.message}</button>
          ) : (
            <button type="button" className="intro-btn intro-btn-main" onClick={write}>{TEXT.write}</button>
          ))}
          {!archive && state === 'new' && (
            <button type="button" className="intro-btn intro-btn-main" disabled={busy} onClick={introduce}>
              {TEXT.introduce}
            </button>
          )}
          {think}
          {state === 'new' && (
            <button type="button" className="intro-btn" disabled={busy} onClick={() => mark('set_aside')}>
              {TEXT.notForMe}
            </button>
          )}
          {state === 'asked' && (
            <button type="button" className="intro-quiet" disabled={busy} onClick={takeBack}>{TEXT.takeBack}</button>
          )}
        </div>
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
      {state === 'new' && !filling && (archive ? (
        <p className="intro-note intro-under">{TEXT.writeYourself(name)}</p>
      ) : (
        <div className="intro-under">
          <p className="intro-note">{introduction.taken_back ? TEXT.takenBack(name) : TEXT.unaware(name)}</p>
          <p className="intro-note">{TEXT.oneAtATime(name)}</p>
          {introduction.in_thread && <p className="intro-note">{TEXT.threadIfYes(name)}</p>}
        </div>
      ))}
      {!archive && introduction.their_side && ['new', 'asked'].includes(state) && (
        <TheirSide introduction={introduction} card={card} typed={filling ? typed : null} name={name} onSaveCard={actions.saveCard} />
      )}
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
  const { error, act } = useAct();
  if (!introductions.length) return null;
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
              {i.person && <span className="intro-note">{nameOf(i.person)}</span>}
              <button type="button" className="intro-quiet"
                onClick={() => act(() => actions.mark(i.id, 'new'), OWN.stateFailed)}>
                {TEXT.undo}
              </button>
            </li>
          ))}
        </ul>
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
    </section>
  );
}
