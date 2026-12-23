import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import CircleAudiencePicker from './CircleAudiencePicker';
import {
  READERS_CHANGED_MESSAGE, joinNames, sameNames, shareButtonLabel, splitNames,
} from '../utils/circles';
import {
  CHAT_ONLY, TAKE_BACK_LATER, UNKNOWN_READERS, errorOf, whoCanReadIt,
} from '../utils/shareSuggestions';
import './shareSuggestions.css';

export const isOut = (share) => ['published', 'circles'].includes(share?.status);

/**
 * The second step of giving a text: who gets it. A draft is only its
 * owner's; people they choose (Circles) or everybody read it after a
 * press that names them. For a text that is out it says who has it, and
 * takes it back. What the page shows goes along with the press, and the
 * server gives nothing else; ``settle`` saves what is not saved yet and
 * answers with the text as shown.
 *
 * Who can read the text is what the server says, never what the page
 * remembers: an answer can get lost after the server did what was asked.
 * After any press that failed the server is asked first. When it can't be
 * asked, the page says that it doesn't know (``share.unknown``).
 */
export default function WhoGetsIt({ share, canPeople, canPublish, onChanged, settle }) {
  const { user } = useUser();
  const [choice, setChoice] = useState(null);       // 'people' | 'everybody'
  const [audience, setAudience] = useState({ circleIds: [], namesText: '' });
  const [who, setWho] = useState({ readers: [], error: '', pending: false, circles: [] });
  const [lookUpNames, setLookUpNames] = useState(0);
  const [takingBack, setTakingBack] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const lookAgain = async () => {
    const { data } = await api.get('/share');
    const now = data.shares.find((s) => s.id === share.id);
    return now ? { ...now, unknown: false } : null;     // null: it was deleted
  };
  const failed = async (message, wanted) => {
    let now = { ...share, unknown: true };
    try {
      now = await lookAgain();
    } catch (err) { /* said on the page */ }
    // It worked, and only the answer got lost: then there is no error.
    const done = now?.status === wanted;
    if (done) {
      setChoice(null);
      setTakingBack(false);
    }
    setError(done || now?.unknown ? '' : message);
    setBusy(false);
    onChanged(now);
  };
  const send = async (step, body) => {
    setBusy(true);
    setError('');
    try {
      const text = step === 'revoke' ? undefined
        : settle ? (await settle()).text : share.content || '';
      const { data } = await api.post(`/share/${share.id}/${step}`, { ...body, text });
      setChoice(null);
      setTakingBack(false);
      setBusy(false);
      onChanged({ ...data, unknown: false });
    } catch (err) {
      await failed(errorOf(err), { revoke: 'revoked', publish: 'published', give: 'circles' }[step]);
    }
  };
  const give = async () => {
    const chosen = { circle_ids: audience.circleIds, usernames: splitNames(audience.namesText) };
    setBusy(true);
    setError('');
    try {
      // A name typed and not looked up yet: nobody gets it whom the
      // sentence over the button does not name.
      const { data } = await api.post('/circles/audience-preview', chosen);
      if (!sameNames(who.readers, data.readers)) {
        setLookUpNames((n) => n + 1);
        setError(READERS_CHANGED_MESSAGE);
        setBusy(false);
        return;
      }
    } catch (err) {
      await failed(errorOf(err));
      return;
    }
    await send('give', chosen);
  };
  const refused = error && <p className="share-note share-warn" role="alert">{error}</p>;

  if (share.unknown) {
    const askAgain = async () => {
      setBusy(true);
      await failed('');
    };
    return (
      <div className="share-who">
        <p className="share-who-now" role="alert">{UNKNOWN_READERS}</p>
        <button type="button" className="share-quiet" onClick={askAgain} disabled={busy}>Ask again</button>
      </div>
    );
  }

  if (isOut(share)) {
    return (
      <div className="share-who">
        <p className="share-who-now">
          {whoCanReadIt(share, joinNames)}
          {share.read_by !== 'gone' && (
            <>{' '}<Link to={share.permalink || `/node/${share.public_node_id}`}>Open it</Link></>
          )}
        </p>
        {share.chat_only && <p className="share-note">{CHAT_ONLY}</p>}
        {takingBack ? (
          <>
            <p className="share-note">
              Nobody else can read it here after this. Whoever has read it has read it, and may have
              copied it. The text stays yours, and you can give it again.
            </p>
            <div className="share-row">
              <button type="button" className="share-do" onClick={() => send('revoke')} disabled={busy}>
                Take it back
              </button>
              <button type="button" className="share-quiet" onClick={() => setTakingBack(false)}>Cancel</button>
            </div>
          </>
        ) : (
          <button type="button" className="share-quiet" onClick={() => setTakingBack(true)}>Take it back</button>
        )}
        {refused}
      </div>
    );
  }

  const ready = !busy && !who.pending && !who.error && who.readers.length > 0;
  const option = (key, label) => (
    <button
      type="button" role="radio" aria-checked={choice === key}
      className="share-choice" onClick={() => { setChoice(key); setError(''); }}
    >
      {label}
    </button>
  );

  return (
    <div className="share-who">
      <p className="share-note">
        {share.status === 'revoked'
          ? 'You took it back. Nobody else can read it here.' : 'Kept as a draft. Nobody else sees it.'}
      </p>
      {(canPeople || canPublish) && (
        <div className="share-row" role="radiogroup" aria-label="Who gets it?">
          {canPeople && option('people', 'People I choose')}
          {canPublish && option('everybody', 'Everybody')}
        </div>
      )}
      {choice === 'people' && (
        <>
          <CircleAudiencePicker
            circleIds={audience.circleIds} namesText={audience.namesText}
            onChange={setAudience} onResolved={setWho} disabled={busy} commitSignal={lookUpNames}
          />
          <p className="share-note">{TAKE_BACK_LATER}</p>
          <button type="button" className="share-do" onClick={give} disabled={!ready}>
            {shareButtonLabel({
              circles: who.circles, circleIds: audience.circleIds,
              names: splitNames(audience.namesText), readers: who.readers,
            })}
          </button>
        </>
      )}
      {choice === 'everybody' && (
        <>
          <p className="share-note">
            It appears in the Commons and on{' '}
            <Link to={`/@${user?.username}`}>your public page</Link>. Anybody can read it there, also
            without an account. {TAKE_BACK_LATER}
          </p>
          <button type="button" className="share-do" onClick={() => send('publish')} disabled={busy}>
            Publish to Loore
          </button>
        </>
      )}
      {!canPublish && (
        <p className="share-note">
          Sharing with everybody is off for your account. You can turn it on in{' '}
          <Link to="/account">your account settings</Link>.
        </p>
      )}
      {refused}
    </div>
  );
}
