import React, { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import api from '../api';
import MarkdownBody from './MarkdownBody';
import usePress from '../hooks/usePress';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import '../errand.css';

/** The letter or message it brought, for wherever it is to be sent from. */
export function CopyDraft({ draft }) {
  const [said, setSaid] = useState('');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(draft);
      setSaid('Copied.');
    } catch (err) {
      setSaid('This browser did not allow copying.');
    }
  };
  if (!draft) return null;
  return (
    <span>
      <button type="button" className="errand-link" onClick={copy}>Copy the draft</button>
      <span className="errand-copied" role="status">{said}</span>
    </span>
  );
}

/** "That's what I needed", or "Send it again" with what is missing: most
 * people want their own town or their own paper looked at next. It goes into
 * a new note that is read before it is sent, like the first. */
export function ErrandJudgement({ errand, onChange }) {
  const navigate = useNavigate();
  const { busy, problem, press } = usePress();
  const [open, setOpen] = useState(false);
  const [missing, setMissing] = useState('');
  const [waiting, setWaiting] = useState(null);
  const field = useRef(null);
  const id = errand.id;

  const write = () => press(async () => {
    try {
      const { data } = await api.post(`/errands/${id}/again`, { missing });
      navigate(`/errands/${data.id}`);
    } catch (err) {
      // A new note is there already, changed in another tab: not written over.
      const there = err.response && err.response.data;
      setWaiting((there && there.code === 'newer' && there.errand_id) || null);
      throw err;
    }
  });
  useSubmitShortcut(field, write, open && !busy);
  useEffect(() => { if (open && field.current) field.current.focus(); }, [open]);

  if (errand.next_id) {
    return <Link className="errand-link" to={`/errands/${errand.next_id}`}>You sent it again: open that errand</Link>;
  }
  if (open) {
    return (
      <div className="errand-missing">
        <label htmlFor="errand-missing">What is missing?</label>
        <p id="errand-missing-how">
          Your own town, a sentence from a paper you have, a date. It is added to the note, and you read the note before it goes.
        </p>
        <textarea id="errand-missing" aria-describedby="errand-missing-how" ref={field} value={missing} maxLength={2000} onChange={(e) => setMissing(e.target.value)} />
        <div className="errand-buttons">
          <button type="button" className="errand-button" disabled={busy} onClick={write}>Add it to the note</button>
          <button type="button" className="errand-link" disabled={busy} onClick={() => setOpen(false)}>Cancel</button>
        </div>
        {problem && <p className="errand-problem" role="alert">{problem}</p>}
        {problem && waiting && <Link className="errand-link" to={`/errands/${waiting}`}>Open the new note</Link>}
      </div>
    );
  }
  const back = errand.state === 'back';
  return (
    <div>
      <div className="errand-buttons">
        {back && (errand.fine
          ? <p className="errand-fine">This is what you needed.</p>
          : (
            <button
              type="button" className="errand-button" disabled={busy}
              onClick={() => press(async () => onChange((await api.post(`/errands/${id}/fine`)).data))}
            >
              That's what I needed
            </button>
          ))}
        <button type="button" className="errand-button" disabled={busy} onClick={() => setOpen(true)}>
          {back ? 'Send it again with what is missing' : 'Send it again'}
        </button>
      </div>
      {problem && <p className="errand-problem" role="alert">{problem}</p>}
    </div>
  );
}

/** Loore's own words, directly under the answer: read alone, an answer
 * that doesn't know the person misleads more often than not. */
export function ErrandMeaning({ children }) {
  return (
    <section className="errand-meaning">
      <h2>What this means for you</h2>
      {children}
    </section>
  );
}

const POLL_MS = 3000;

/** What stands under the answer in the session: Loore's words, the rest of
 * the entry (*sections*, from errandResultParts), the person's word on it.
 * When the errand is gone or errands are off, only the rest. */
export default function ErrandUnderResult({ errandId, sections = [] }) {
  const [errand, setErrand] = useState(null);
  useEffect(() => {
    let current = true;
    let timer = null;
    setErrand(null);
    const load = () => api.get(`/errands/${errandId}`)
      .then((res) => {
        if (!current) return;
        setErrand(res.data);
        if (res.data.state === 'away') timer = setTimeout(load, POLL_MS);
      })
      .catch(() => { /* deleted, or errands are off */ });
    load();
    return () => { current = false; clearTimeout(timer); };
  }, [errandId]);
  const back = !!errand && errand.state === 'back';
  return (
    <>
      {sections.length > 0 && errand && (back
        ? errand.meaning && <ErrandMeaning><MarkdownBody>{errand.meaning}</MarkdownBody></ErrandMeaning>
        : <ErrandMeaning><p role="status">Loore is writing it.</p></ErrandMeaning>)}
      {sections.map(({ title, text }) => (title ? (
        <details className="errand-section" key={title}>
          <summary>{title}</summary>
          <MarkdownBody>{text}</MarkdownBody>
        </details>
      ) : <MarkdownBody key={text}>{text}</MarkdownBody>))}
      {back && <UnderResult errand={errand} onChange={setErrand} />}
    </>
  );
}

function UnderResult({ errand, onChange }) {
  return (
    <div className="errand-under">
      <ErrandJudgement errand={errand} onChange={onChange} />
      <div className="errand-links">
        <CopyDraft draft={errand.result && errand.result.draft} />
        <Link className="errand-link" to={`/errands/${errand.id}`}>The note, and what it looked at</Link>
      </div>
    </div>
  );
}
