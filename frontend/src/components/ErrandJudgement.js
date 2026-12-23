import React, { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import api from '../api';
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

/** "That's what I needed", or what is missing, which goes into a new note
 * that is read before it is sent, like the first. */
export function ErrandJudgement({ errand, onChange }) {
  const navigate = useNavigate();
  const { busy, problem, press } = usePress();
  const [open, setOpen] = useState(false);
  const [missing, setMissing] = useState('');
  const field = useRef(null);
  const id = errand.id;

  const write = () => press(async () => {
    const { data } = await api.post(`/errands/${id}/again`, { missing });
    navigate(`/errands/${data.id}`);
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
        <textarea id="errand-missing" ref={field} value={missing} maxLength={2000} onChange={(e) => setMissing(e.target.value)} />
        <div className="errand-buttons">
          <button type="button" className="errand-button" disabled={busy} onClick={write}>Add it to the note</button>
          <button type="button" className="errand-link" disabled={busy} onClick={() => setOpen(false)}>Cancel</button>
        </div>
        {problem && <p className="errand-problem" role="alert">{problem}</p>}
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
        <button type="button" className={back ? 'errand-link' : 'errand-button'} disabled={busy} onClick={() => setOpen(true)}>
          {back ? 'Something is missing' : 'Send it again'}
        </button>
      </div>
      {problem && <p className="errand-problem" role="alert">{problem}</p>}
    </div>
  );
}

/** The same under the entry in the session. Nothing when the errand is
 * gone or errands are off. */
export default function ErrandUnderResult({ errandId }) {
  const [errand, setErrand] = useState(null);
  useEffect(() => {
    let current = true;
    setErrand(null);
    api.get(`/errands/${errandId}`)
      .then((res) => { if (current) setErrand(res.data); })
      .catch(() => { /* deleted, or errands are off */ });
    return () => { current = false; };
  }, [errandId]);
  if (!errand || errand.state !== 'back') return null;
  return (
    <div className="errand-under">
      <ErrandJudgement errand={errand} onChange={setErrand} />
      <div className="errand-links">
        <CopyDraft draft={errand.result && errand.result.draft} />
        <Link className="errand-link" to={`/errands/${errandId}`}>The note, and what it looked at</Link>
      </div>
    </div>
  );
}
