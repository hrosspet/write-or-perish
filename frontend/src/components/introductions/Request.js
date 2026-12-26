import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  OWN, TEXT, cardFirst, introductionPath, nameOf, thinkPath,
} from '../../utils/introductions';
import { CardForm } from './Card';
import { Met, TheirSide, ThreadLink } from './Introduction';
import { Person, Texts } from './Match';
import { Contact } from './parts';
import useAct from './useAct';

/**
 * The introduction for the person who was asked: the same page, written
 * from their side. A yes or a no is one press; a no can become a yes
 * until the time is over, a yes stays.
 */
export default function Request({ request, card, actions }) {
  const {
    id, state, person, asked, in_thread: inThread,
  } = request;
  const { busy, error, act } = useAct();
  const [filling, setFilling] = useState(false);
  const [pressed, setPressed] = useState(null);
  const [metBefore] = useState(state === 'met');
  const noRef = useRef(null);
  useEffect(() => {
    if (pressed === 'no' && state === 'no' && noRef.current) noRef.current.focus();
  }, [pressed, state]);

  const name = nameOf(person);
  const answer = async (kind) => {
    if (await act(() => actions.answer(id, kind), OWN.answerFailed)) setPressed(kind);
  };
  const yes = () => {
    if (!cardFirst(card, inThread)) return answer('yes');
    return setFilling(true);
  };
  const met = state === 'met' && (
    <Met sentence={TEXT.bothYes} name={name} thread={request.thread} contact={request.contact} yours={asked.contact}
      focus={pressed === 'yes'} />
  );
  const acts = !filling && state !== 'met';
  return (
    <article className="intro-one" aria-labelledby={`intro-title-${id}`}>
      {metBefore && met}
      {state !== 'met' && <p className="intro-note intro-lead">{TEXT.requestLead}</p>}
      <Texts texts={request} name={name} titleId={`intro-title-${id}`} level="h1" />
      <Person person={person} intention={request.intention} />

      {!metBefore && met}
      {state === 'no' && !filling && (
        <p className="intro-text intro-asked" ref={noRef} tabIndex={-1} role="status">
          {TEXT.saidNo(name, asked.until)} {TEXT.changeMind(asked.until)}
        </p>
      )}
      {filling && state !== 'met' && (
        <CardForm id={`intro-yes-card-${id}`} card={card} needed={!inThread} lead={TEXT.cardYes} label={TEXT.yes}
          onCancel={() => setFilling(false)} onSave={async (next) => {
            await actions.saveCard(next);
            await actions.answer(id, 'yes');
            setPressed('yes');
            setFilling(false);
          }} />
      )}
      {!filling && (
        <div className="intro-acts">
          {acts && (
            <button type="button" className={state === 'no' ? 'intro-btn' : 'intro-btn intro-btn-main'} disabled={busy}
              onClick={yes}>
              {TEXT.yes}
            </button>
          )}
          <Link className="intro-btn" to={thinkPath(id)}>{TEXT.think}</Link>
          {acts && state === 'open' && (
            <button type="button" className="intro-btn" disabled={busy} onClick={() => answer('no')}>{TEXT.no}</button>
          )}
        </div>
      )}
      {error && <p className="intro-error" role="alert">{error}</p>}
      {acts && (
        <div className="intro-under">
          <p className="intro-note">
            {(inThread && TEXT.ifYesThread(name))
              || (card.contact ? TEXT.ifYes(card.contact) : TEXT.ifYesNoContact)}
          </p>
          {state === 'open' && <p className="intro-note">{TEXT.ifNo(asked.until)}</p>}
        </div>
      )}
      {acts && inThread && request.their_side && (
        <TheirSide introduction={request} card={card} name={name} onSaveCard={actions.saveCard}
          label={TEXT.theyHaveRead(name)} />
      )}
    </article>
  );
}

/** What others asked, on the page of Introductions: each leads to its own page. */
export function Requests({ requests }) {
  const groups = [
    [TEXT.requests, requests.filter((r) => r.state === 'open')],
    [TEXT.requestsMet, requests.filter((r) => r.state === 'met')],
  ].filter(([, all]) => all.length);
  return groups.map(([title, all]) => (
    <section key={title} className="intro-section intro-requests" aria-label={title}>
      <h2 className="intro-name">{title}</h2>
      <ul>
        {all.map((r) => (
          <li key={r.id}>
            <Link className="intro-aside-title intro-request" to={introductionPath(r.id)}>{r.title}</Link>
            {r.state === 'met' && r.thread && <div><ThreadLink thread={r.thread} /></div>}
            {r.state === 'met' && !r.thread && (
              <>
                <p>{TEXT.reach(nameOf(r.person))}</p>
                <Contact contact={r.contact} />
              </>
            )}
            {r.state !== 'met' && <p className="intro-note">{TEXT.answerBy(r.asked.until)}</p>}
          </li>
        ))}
      </ul>
    </section>
  ));
}
