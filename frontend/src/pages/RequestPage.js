import React, { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import api from '../api';
import { useUser } from '../contexts/UserContext';
import { accountAiOff } from '../utils/aiUsage';
import { browserFits, ownSize } from '../utils/bringToCopy';
import {
  BEING_ERASED, COMPANY, NOTHING_PRIVATE, OWN_NEEDS, OWN_NOT_YET, cantReach, erasedBecause, errorText,
  formatEnd, whatComesAlong, whereItStands,
} from '../utils/fixRequests';
import { formatDate } from '../utils/date';
import AnswerPanel from '../components/fixRequests/AnswerPanel';
import { Forget, leftToForget } from './TryCopyPage';
import '../components/fixRequests/requests.css';

// The copy's page is opened and left by loading it (window.location): its
// policy on frames holds for one document (TryCopyPage).
export const openTryPage = (id) => window.location.assign(`/requests/${id}/try`);

const upper = (s) => s.charAt(0).toUpperCase() + s.slice(1);

const protection = (outside) => 'This version passed a second check, but Peter, who makes Loore, '
  + 'has not approved it yet. Whatever it does, it can do only inside the copy: '
  + `the copy has no connection to anything ${outside}, `
  + 'and it is erased with everything in it.';

/** The three starts of a copy, the one that suits the fix first. */
// `noOwn`: why one's own entries can't be chosen, or ''.
function Starts({ version, seed, setSeed, size, outside, noOwn }) {
  const starts = [
    {
      key: 'sample',
      name: 'A sample person',
      text: 'Loore as somebody has it whom we made up: a year of entries, a todo list, '
        + 'intentions and their earlier versions.',
    },
    {
      key: 'own',
      name: 'Your own entries',
      text: 'Loore with a copy of what you wrote, as it is at this moment. Your browser '
        + 'hands it to the copy directly. Nothing you do in the copy changes your real '
        + "Loore. What you change in Loore afterwards doesn't reach the copy: an entry you "
        + 'delete or set to AI usage None stays in it as it was, until the copy is erased.',
    },
    { key: 'empty', name: 'An empty Loore', text: 'As on the first day, with nothing in it.' },
  ];
  starts.sort((a, b) => (b.key === version.suggested_seed) - (a.key === version.suggested_seed));
  return (
    <fieldset className="asked-starts">
      <legend>What should your copy of Loore start with?</legend>
      {starts.map(({ key, name, text }) => (
        <label className={`asked-start${key === 'own' && noOwn ? ' is-out' : ''}`} key={key}>
          <input
            type="radio"
            name="start"
            value={key}
            checked={seed === key}
            disabled={key === 'own' && !!noOwn}
            onChange={() => setSeed(key)}
          />
          <span className="asked-start-name">{name}</span>
          <div className="asked-start-more">
            <p>{(key === 'own' && noOwn) || text}</p>
            {key === 'own' && !noOwn && <p>{protection(outside)}</p>}
            {key === version.suggested_seed && version.suggested_why
              && !(key === 'own' && noOwn === OWN_NOT_YET) && (
              <p>Suits this one: {version.suggested_why}</p>
            )}
            {key === 'own' && seed === 'own' && (
              <>
                {size === 'failed' ? (
                  <p role="alert">
                    What would go into the copy couldn&apos;t be counted. Load the page again.
                  </p>
                ) : size && (
                  <ul aria-label="What goes into the copy">
                    {whatComesAlong(size).map((line) => <li key={line}>{line}</li>)}
                  </ul>
                )}
              </>
            )}
          </div>
        </label>
      ))}
    </fieldset>
  );
}

// `offered`: this version can be tried now. After "not yet" it can't, and a
// copy made before is still here to open or to erase. `shown` changes when
// the browser's Back brings the page back as it was left.
function TryIt({ request, version, offered, shown, onSaid }) {
  const { id } = request;
  const { user } = useUser() || {};
  const [copies, setCopies] = useState(null);
  const fits = browserFits();
  const [seed, setSeed] = useState(
    version.suggested_seed === 'own' && !fits ? 'sample' : version.suggested_seed);
  const [size, setSize] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [forget, setForget] = useState('');
  useEffect(() => { setForget((now) => now || leftToForget()); }, []);
  // Somebody who has tried it finds the answer here; another copy is there
  // to open.
  const [wanted, setWanted] = useState(false);
  const again = wanted || !version.tried;
  const [verdict, setVerdict] = useState('');
  const [recording, setRecording] = useState(false);
  const [texts, setTexts] = useState({ works: '', not_yet: '' });
  const [recorded] = useState({ works: [], not_yet: [] });

  const load = useCallback(() => (
    api.get(`/fix-requests/${id}/copy`)
      .then((res) => {
        if (!res.data.own_entries) setSeed((s) => (s === 'own' ? 'sample' : s));
        setCopies(res.data);
      })
      .catch(() => setCopies({ copy: null, possible: false, unknown: true }))
  ), [id]);
  useEffect(() => { setBusy(''); load(); }, [load, shown]);
  useEffect(() => {
    if (copies && seed === 'own' && size === null) {
      ownSize().then(setSize).catch(() => setSize('failed'));
    }
  }, [copies, seed, size]);

  const make = () => {
    setBusy('make');
    setError('');
    api.post(`/fix-requests/${id}/copy`, { version_id: version.id, seed })
      .then(() => openTryPage(id))
      .catch((err) => {
        setBusy('');
        const free = formatEnd(err.response && err.response.data && err.response.data.free_at);
        setError(errorText(err, "The copy couldn't be made. Try again.")
          + (free ? ` One is free on ${free}, or earlier.` : ''));
      });
  };
  const erase = () => {
    setBusy('erase');
    setError('');
    api.delete(`/fix-requests/${id}/copy`)
      .then((res) => {
        if (res.data.erased) setForget(copies.copy.address || '');
        return load();
      })
      .catch((err) => setError(errorText(err, "The copy couldn't be erased. Try again.")))
      .finally(() => setBusy(''));
  };

  if (!copies) return null;
  const outside = accountAiOff(user) || !COMPANY[copies.provider] ? 'outside it'
    : `but ${COMPANY[copies.provider]}, whose model answers you`;
  const noOwn = !copies.own_entries ? OWN_NOT_YET : fits ? '' : OWN_NEEDS;
  const { copy } = copies;
  const erasing = !!copy && copy.state === 'erasing';
  const mine = !!copy && ['making', 'ready'].includes(copy.state);
  // It lives, or is to be erased, and the service of the copies is silent.
  const lost = (mine || erasing) && !copy.reached;
  const same = mine && copy.version_id === version.id;
  const eraseButton = (
    <button type="button" className="btn-plain" onClick={erase} disabled={!!busy || recording}>
      {busy === 'erase' ? 'Erasing…' : 'Erase it now'}
    </button>
  );
  if (mine && !lost && (same || !offered)) {
    return (
      <section className="asked-part">
        <h2>Your copy</h2>
        <p>
          It is open until {formatEnd(copy.until)}, then it is erased.
        </p>
        <div className="asked-row">
          <button type="button" className="btn-main" onClick={() => openTryPage(id)}>
            Open my copy
          </button>
          {eraseButton}
        </div>
        {error && <p className="asked-error" role="alert">{error}</p>}
      </section>
    );
  }
  const silent = lost && (
    <section className="asked-part">
      <h2>Your copy</h2>
      <p role="status">{cantReach(copy)}</p>
      {mine && <div className="asked-row">{eraseButton}</div>}
      {error && <p className="asked-error" role="alert">{error}</p>}
    </section>
  );
  // What became of the copy, as far as the page knows it.
  const erased = lost ? '' : erasedBecause(copies.erased_because, erasing)
    || (erasing && `Your copy is being erased. ${BEING_ERASED}`)
    || (copies.unknown && "Loore couldn't look whether a copy of yours is open. Load the page again.")
    || '';
  if (!offered) {
    return (
      <>
        <Forget address={forget} />
        {silent}
        {erased && <p className="asked-part" role="status">{erased}</p>}
      </>
    );
  }
  if (!again) {
    return (
      <>
        {silent}
        <section className="asked-part">
          <Forget address={forget} />
          {request.state === 'ready' && <h2>You tried this version</h2>}
          <p role="status">
            {erased || (!lost && request.state === 'ready' && 'Your copy is gone.')}{' '}
            {request.state === 'ready' ? 'You can still say whether it works.'
              : 'If you find something wrong after all, say so here.'}
          </p>
          <div className="asked-row">
            {['not_yet', 'works'].filter((v) => v === 'not_yet' || request.state === 'ready').map((v) => (
              <button key={v} type="button" className="btn-plain" aria-expanded={verdict === v} disabled={recording} onClick={() => setVerdict(verdict === v ? '' : v)}>
                {v === 'works' ? 'It works' : 'Not yet'}
              </button>
            ))}
            {!lost && (
              <button type="button" className="btn-link" disabled={recording} onClick={() => setWanted(true)}>Try it again</button>
            )}
          </div>
          {verdict && (
            <div className="try-side asked-answer">
              <AnswerPanel
                key={verdict}
                request={request}
                version={version}
                verdict={verdict}
                text={texts[verdict]}
                setText={(t) => setTexts((all) => ({ ...all, [verdict]: t }))}
                onSent={(next) => { setVerdict(''); onSaid(next); }}
                onClose={() => setVerdict('')}
                recording={recording}
                setRecording={setRecording}
                recorded={recorded}
              />
            </div>
          )}
        </section>
      </>
    );
  }
  if (lost) return silent;
  if (!copies.possible) {
    return (
      <section className="asked-part">
        <h2>Try it</h2>
        <p>
          {erased || 'Copies can\'t be made at the moment. This page keeps the version for you; come back later.'}
        </p>
      </section>
    );
  }
  const waitsForSize = seed === 'own' && (!size || size === 'failed');
  return (
    <section className="asked-part">
      <Forget address={forget} />
      <h2>Try it</h2>
      {erased && <p className="asked-text" role="status">{erased}</p>}
      <p>
        You get a private copy of Loore with this change in it, for two days.{' '}
        {fits ? 'You can do anything there.' : NOTHING_PRIVATE}
      </p>
      {mine && (
        <p>
          The copy you made of the earlier version is erased when you make this one. Until
          then you can{' '}
          <button type="button" className="btn-link" onClick={() => openTryPage(id)}>open it</button>.
        </p>
      )}
      {copies.other && (
        <p>
          You can have one copy at a time. The one you made for{' '}
          <Link to={`/requests/${copies.other.request_id}`}>{copies.other.title}</Link>{' '}
          is erased when you make this one.
        </p>
      )}
      <Starts {...{ version, seed, setSeed, size, outside, noOwn }} />
      <p className="asked-small">
        No other user can open the copy. It is erased after two days, or when you press
        Erase it now. This version was checked a second time and is not released yet.
        {version.needs_microphone && ' It can hear you while you try it: this change '
          + 'needs the microphone.'}
      </p>
      <div className="asked-row">
        <button
          type="button"
          className="btn-main"
          onClick={make}
          disabled={!!busy || waitsForSize}
        >
          {seed === 'own' ? 'Make my copy with my entries' : 'Make my copy'}
        </button>
        {busy === 'make' && (
          <span role="status">
            {mine || copies.other ? 'The earlier copy is being erased…' : 'One moment…'}
          </span>
        )}
      </div>
      {error && <p className="asked-error" role="alert">{error}</p>}
    </section>
  );
}

const SAID = { works: 'You said it works.', not_yet: 'You said: not yet.' };

// The version offered now is described above the thread already.
function Thread({ request, offered }) {
  return (
    <section className="asked-part">
      <h2>What happened so far</h2>
      <ol className="asked-thread">
        <li className="is-mine">
          <div className="asked-when">You asked, {formatDate(request.asked_at)}</div>
          {request.words ? (
            <>
              <p className="asked-text">{request.words.text}</p>
              <p className="asked-quiet">
                No other user sees these words here. <Link to={`/node/${request.words.node_id}`}>Open the session</Link>
              </p>
            </>
          ) : <p>{request.title}</p>}
        </li>
        {request.versions.map((v, i) => (
          <React.Fragment key={v.id}>
            <li>
              <div className="asked-when">
                {i === 0 ? 'The first version' : 'A new version'}, {formatDate(v.offered_at)}
              </div>
              {!(offered && v.current) && <p>{v.changed}</p>}
            </li>
            {v.answers.map((a) => (
              <li key={a.created_at + a.answer} className="is-mine">
                <div className="asked-when">{SAID[a.answer]} {upper(formatDate(a.created_at))}.</div>
                {a.text && <p className="asked-text">{a.text}</p>}
              </li>
            ))}
          </React.Fragment>
        ))}
      </ol>
    </section>
  );
}

/** One request: where it stands, the version to try, and what happened. */
export default function RequestPage() {
  const { id } = useParams();
  const [request, setRequest] = useState(null);
  const [error, setError] = useState('');
  // How often the browser's Back brought this page back as it was left
  // (openTryPage loads another one): what it shows is from before then.
  const [shown, setShown] = useState(0);
  useEffect(() => {
    const back = (e) => { if (e.persisted) setShown((n) => n + 1); };
    window.addEventListener('pageshow', back);
    return () => window.removeEventListener('pageshow', back);
  }, []);

  useEffect(() => {
    document.title = 'What you asked for — Loore';
    setRequest((r) => (r && String(r.id) === id ? r : null));
    setError('');
    api.get(`/fix-requests/${id}`)
      .then((res) => setRequest(res.data.request))
      .catch((err) => setError(err.response && err.response.status === 404
        ? 'There is nothing here that you asked for.'
        : "This couldn't be loaded. Load the page again."));
    return () => { document.title = 'Loore'; };
  }, [id, shown]);

  const version = request && (request.versions.find((v) => v.current)
    || request.versions[request.versions.length - 1]);
  const offered = !!version && version.current
    && ['ready', 'accepted'].includes(request.state);
  return (
    <main className="asked">
      <Link className="asked-back" to="/requests">What you asked for</Link>
      {error && <p className="asked-error" role="alert">{error}</p>}
      {request && (
        <>
          <h1>{request.title}</h1>
          <p className={`asked-now${request.state === 'ready' ? ' is-ready' : ''}`} role="status">
            {whereItStands(request)}
          </p>
          {offered && (
            <>
              <section className="asked-part">
                <h2>What was changed</h2>
                <p className="asked-text">{version.changed}</p>
              </section>
              <section className="asked-part">
                <h2>What to look at</h2>
                <p className="asked-text">{version.look_at}</p>
              </section>
            </>
          )}
          {version && (
            <TryIt
              key={version.id}
              request={request}
              version={version}
              offered={offered}
              shown={shown}
              onSaid={(next) => { setRequest(next); window.scrollTo(0, 0); }}
            />
          )}
          <Thread request={request} offered={offered} />
        </>
      )}
    </main>
  );
}
