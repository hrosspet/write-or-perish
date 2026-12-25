import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../api';
import {
  LOOK_LABEL, errorOf, forWhom, isLooking, progressSentence, resultSentences, scopeSentence,
} from '../utils/shareSuggestions';
import './shareSuggestions.css';

const POLL_MS = 3000;

function Found({ suggestion, children }) {
  return (
    <li className="share-found">
      <Link to={`/share/suggestions/${suggestion.id}`} className="share-found-title">
        {suggestion.title}
      </Link>
      {suggestion.for_whom && <p className="share-found-who">{forWhom(suggestion.for_whom)}</p>}
      {children}
    </li>
  );
}

/**
 * On the Share page: "Look through my writing for something to give".
 * Nothing is read before the button is pressed. While Loore looks the
 * section says what it does; what it found waits here, without a notice.
 */
export default function ShareLook() {
  const [page, setPage] = useState(null);
  const [look, setLook] = useState(null);
  const [everything, setEverything] = useState(false);
  const [putAway, setPutAway] = useState(null);     // null: closed
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const load = useCallback(async () => {
    try {
      const { data } = await api.get('/share-suggestions');
      if (!alive.current) return;
      setPage(data);
      setLook(data.look);
    } catch (err) {
      if (alive.current) setError(errorOf(err, 'This part could not be loaded.'));
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const looking = isLooking(look);
  const lookId = look?.id;
  useEffect(() => {
    if (!looking) return undefined;
    const timer = setInterval(async () => {
      try {
        const { data } = await api.get(`/share-suggestions/looks/${lookId}`);
        if (!alive.current) return;
        if (isLooking(data)) setLook(data); else load();
      } catch (err) { /* the next one tells */ }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [looking, lookId, load]);

  const act = async (work) => {
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (err) {
      if (alive.current) setError(errorOf(err));
    }
    if (alive.current) setBusy(false);
  };
  const start = () => act(async () => {
    const { data } = await api.post('/share-suggestions/looks', { everything });
    setLook(data);
  });
  const stop = () => act(async () => {
    await api.post(`/share-suggestions/looks/${lookId}/stop`);
    await load();
  });
  const openPutAway = () => act(async () => {
    if (putAway) { setPutAway(null); return; }
    const { data } = await api.get('/share-suggestions/put-away');
    setPutAway(data.suggestions);
  });
  const bringBack = (id) => act(async () => {
    await api.post(`/share-suggestions/${id}/bring-back`);
    setPutAway((list) => list.filter((s) => s.id !== id));
    await load();
  });

  if (!page) return error ? <p className="share-note" role="alert">{error}</p> : null;
  const { suggestions } = page;
  const scope = everything ? page.all : page.recent;
  const nothingToRead = page.all.entries === 0;

  return (
    <section className="share-look" aria-label="Something to give">
      {looking ? (
        <div>
          <p className="share-look-now" role="status">{progressSentence(look)}</p>
          <p className="share-note">
            {look.node_id && <><Link to={`/node/${look.node_id}`}>Open the entry</Link>{'. '}</>}
            It takes a few minutes. You can leave this page: what Loore finds waits here.
          </p>
          <button type="button" className="share-quiet" onClick={stop} disabled={busy}>Stop</button>
        </div>
      ) : page.refused ? (
        <p className="share-note">{page.refused.message}</p>
      ) : nothingToRead ? (
        <p className="share-note">
          Loore can look through your writing for something to give. There is no private entry of
          yours here yet that AI may read.
        </p>
      ) : (
        <div>
          <button
            type="button" className="share-ask" onClick={start}
            disabled={busy || scope.entries === 0}
          >
            {LOOK_LABEL}
          </button>
          <p className="share-note">
            {scopeSentence(scope, everything)}
            {(everything || page.all.entries > page.recent.entries) && (
              <>
                {' '}
                <button type="button" className="share-quiet" onClick={() => setEverything(!everything)}>
                  {everything ? 'Only the last twelve months' : `Read all ${page.all.entries}`}
                </button>
              </>
            )}
          </p>
          <p className="share-note">
            It shows you at most three things, and what of your writing would stay with you. No
            other user sees them.
          </p>
        </div>
      )}

      {!looking && look?.state === 'failed' && <p className="share-note" role="status">{look.error}</p>}
      {!looking && look?.state === 'stopped' && (
        <p className="share-note" role="status">You stopped it. Loore read nothing more after that.</p>
      )}
      {error && <p className="share-note share-warn" role="alert">{error}</p>}

      {suggestions.length > 0 && (
        <ul className="share-found-list">
          {suggestions.map((s) => <Found key={s.id} suggestion={s} />)}
        </ul>
      )}
      {!looking && look?.state === 'done' && (
        <div className="share-result" role="status">
          {resultSentences(look, suggestions.length).map((text) => <p key={text} className="share-note">{text}</p>)}
        </div>
      )}

      {(page.has_put_away || putAway) && (
        <div className="share-put-away">
          <button type="button" className="share-quiet" onClick={openPutAway} aria-expanded={!!putAway}>
            What you put away
          </button>
          {putAway && (
            <ul className="share-found-list">
              {putAway.map((s) => (
                <Found key={s.id} suggestion={s}>
                  <button type="button" className="share-quiet" onClick={() => bringBack(s.id)} disabled={busy}>
                    Bring it back
                  </button>
                </Found>
              ))}
              {putAway.length === 0 && <li className="share-note">Nothing.</li>}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
