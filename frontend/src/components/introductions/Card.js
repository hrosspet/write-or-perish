import React, { useEffect, useRef, useState } from 'react';
import {
  MAX_ABOUT_CHARS, MAX_CONTACT_CHARS, MAX_NAME_CHARS, OWN, TEXT, failText,
} from '../../utils/introductions';

/**
 * What others read about the person in an introduction, and how they can be
 * reached once both said yes. Two people who both have Circles meet in a
 * thread and need no contact: then the field is there only for one given
 * earlier. `needed`: the contact must be there (Loore asks for nobody who
 * can't be reached). `onSave(card)` rejects when it was
 * not saved, or when what follows it did not work. `onEdit` is told what
 * stands in the fields, for a text beside them that names the person.
 */
export function CardForm({ id, card, lead, label = TEXT.cardSave, needed = false, onSave, onEdit, onCancel }) {
  const [name, setName] = useState(card.name || card.username);
  const [about, setAbout] = useState(card.about);
  const [contact, setContact] = useState(
    card.contact || (needed || card.contact_used ? card.suggested_contact : '') || '',
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const form = useRef(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    if (form.current) form.current.focus({ preventScroll: true });
    return () => { alive.current = false; };
  }, []);

  useEffect(() => {
    if (onEdit) onEdit({ name: name.trim(), about: about.trim(), contact: contact.trim() });
  }, [onEdit, name, about, contact]);

  const used = needed || card.contact_used;

  const save = async (e) => {
    e.preventDefault();
    if (needed && !contact.trim()) {
      setError(OWN.contactNeeded);
      form.current.querySelector(`#${id}-contact`).focus();
      return;
    }
    setBusy(true);
    setError('');
    try {
      // The username is what others read without a name: it is not one.
      await onSave({
        name: name.trim() === card.username ? '' : name.trim(), about: about.trim(), contact: contact.trim(),
      });
    } catch (err) {
      if (alive.current) setError(failText(err, OWN.cardFailed));
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const field = (key, value, set, most, text, hint, rest = {}) => (
    <div>
      <label className="intro-label" htmlFor={`${id}-${key}`}>{text}</label>
      <input id={`${id}-${key}`} type="text" className="intro-field" value={value} maxLength={most}
        placeholder={hint} onChange={(e) => set(e.target.value)} {...rest} />
    </div>
  );
  return (
    <form className="intro-card" ref={form} tabIndex={-1} aria-label={TEXT.card} onSubmit={save}>
      {lead && <p className="intro-text">{lead}</p>}
      {field('name', name, setName, MAX_NAME_CHARS, TEXT.cardName, undefined, { autoComplete: 'name' })}
      {field('about', about, setAbout, MAX_ABOUT_CHARS, TEXT.cardAbout, TEXT.cardAboutHint)}
      {(used || !!card.contact) && field('contact', contact, setContact, MAX_CONTACT_CHARS,
        used ? TEXT.cardContact : TEXT.cardContactEarlier, TEXT.cardContactHint)}
      {!used && !!card.contact && <p className="intro-note">{TEXT.cardContactEarlierText}</p>}
      {used && !!card.contact && !needed && !contact.trim() && (
        <p className="intro-text" role="status">{TEXT.cardContactEmptied}</p>
      )}
      <p className="intro-note">{used ? TEXT.cardText : TEXT.cardTextThread}</p>
      {error && <p className="intro-error" role="alert">{error}</p>}
      <div className="intro-row">
        <button type="submit" className={label === TEXT.cardSave ? 'intro-btn' : 'intro-btn intro-btn-main'} disabled={busy}>
          {label}
        </button>
        <button type="button" className="intro-quiet" onClick={onCancel}>{TEXT.cancel}</button>
      </div>
    </form>
  );
}

/** How the person can be reached, as far as Loore still has a use for it. */
function ContactLine({ card }) {
  if (card.contact_used) {
    return <p className="intro-text">{card.contact ? TEXT.contactIs(card.contact) : TEXT.noContact}</p>;
  }
  return card.contact ? <p className="intro-text">{TEXT.contactWas(card.contact)}</p> : null;
}

/** The card on the page of Introductions, to read and to change. */
export default function Card({ card, onSave }) {
  const [open, setOpen] = useState(false);
  const change = useRef(null);
  const back = useRef(false);
  useEffect(() => {
    if (!open && back.current && change.current) change.current.focus();
    back.current = open;
  }, [open]);
  return (
    <section className="intro-section" aria-labelledby="intro-card">
      <h2 id="intro-card" className="intro-name">{TEXT.card}</h2>
      {open ? (
        <CardForm id="intro-own-card" card={card} onCancel={() => setOpen(false)}
          onSave={async (next) => { await onSave(next); setOpen(false); }} />
      ) : (
        <>
          <p className="intro-card-name">{card.name || card.username}</p>
          <p className="intro-text">{card.about || TEXT.noAbout}</p>
          <ContactLine card={card} />
          <button type="button" ref={change} className="intro-quiet" onClick={() => setOpen(true)}>{TEXT.cardChange}</button>
        </>
      )}
    </section>
  );
}
