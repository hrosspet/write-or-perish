import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import api from '../api';
import usePress from '../hooks/usePress';
import { errandOffer, splitErrandOffer } from '../utils/errands';
import '../errand.css';

/**
 * The offer at the end of a reply (A.240): its sentence, "Write the note"
 * and "Not now". Nothing goes out from here. *stay*: a voice session goes
 * on, so the note is a link instead of the next page.
 */
export default function ErrandOffer({ nodeId, content, toolCallsMeta, stay = false }) {
  const navigate = useNavigate();
  const { busy, problem, press } = usePress();
  const [pressed, setPressed] = useState({});
  const offer = errandOffer(toolCallsMeta);
  const { line } = splitErrandOffer(content);
  if (!offer || !line) return null;
  // A press here counts until another reply takes this one's place.
  const mine = pressed.nodeId === nodeId ? pressed : {};
  const errandId = mine.errandId || offer.errand_id;
  const waiting = !errandId && !mine.aside && offer.apply_status === 'pending_approval';

  const write = () => press(async () => {
    const { data } = await api.post('/errands', { node_id: nodeId });
    setPressed({ nodeId, errandId: data.id });
    if (!stay) navigate(`/errands/${data.id}`);
  });
  const setAside = () => press(async () => {
    await api.post('/errands/aside', { node_id: nodeId });
    setPressed({ nodeId, aside: true });
  });

  return (
    <div className={`errand-offer${waiting ? ' errand-offer-waiting' : ''}`}>
      <p>{line}</p>
      {waiting && (
        <div className="errand-buttons">
          <button type="button" className="errand-button" disabled={busy} onClick={write}>Write the note</button>
          <button type="button" className="errand-link" disabled={busy} onClick={setAside}>Not now</button>
        </div>
      )}
      {errandId && <Link className="errand-link" to={`/errands/${errandId}`}>Open the errand</Link>}
      {problem && <p className="errand-problem" role="alert">{problem}</p>}
    </div>
  );
}
