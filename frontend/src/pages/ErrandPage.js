import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import api from '../api';
import { CopyDraft, ErrandJudgement, ErrandMeaning } from '../components/ErrandJudgement';
import MarkdownBody from '../components/MarkdownBody';
import usePress from '../hooks/usePress';
import useSubmitShortcut from '../hooks/useSubmitShortcut';
import '../errand.css';

/**
 * One errand (ERRANDS_V1, A.240; docs/ERRANDS.md): Loore's questions, the
 * note, the way, and how it ended. The sheet is what goes out, word for
 * word; everything beside it stays here. Only "Send it" sends.
 */
const POLL_MS = 3000;
const SAVE_MS = 900;
const LEAVE_MS = 420;
const STEPS = {
  writing_up: 'Writing down what it found',
  rereading: 'Reading its answer again against the pages',
  checking: 'Opening the pages again, to see whether every quoted sentence stands there',
  meaning: 'Loore is writing what it means for you',
};

const Pulse = () => <span className="errand-pulse" aria-hidden="true" />;

function Session({ errand, children }) {
  return <Link className="errand-link" to={`/node/${errand.result_node_id || errand.node_id}`}>{children}</Link>;
}

/** The sentence that says where the text goes. */
const provider = (errand) => (errand.provider
  ? `${errand.provider}, the provider of your model,` : 'the provider of your model');

function Writing({ errand, act, busy, onGone }) {
  return (
    <>
      <h1>The note</h1>
      <p className="errand-lead" role="status">Loore is writing it. <Pulse /></p>
      <p>It reads your session for this, as for any answer. Nothing goes out: you read the note first.</p>
      <div className="errand-foot">
        <button type="button" className="errand-link" disabled={busy} onClick={() => act('stop', null, onGone)}>Don't write it</button>
      </div>
    </>
  );
}

function Questions({ errand, act, busy, onDrop }) {
  const [answers, setAnswers] = useState(errand.questions.map(() => ''));
  const set = (i, value) => setAnswers((all) => all.map((a, j) => (j === i ? value : a)));
  const one = errand.questions.length === 1;
  return (
    <form onSubmit={(e) => { e.preventDefault(); act('answers', { answers }); }}>
      <h1>{one ? 'One question first' : 'Two questions first'}</h1>
      <p className="errand-lead">
        {one ? 'With your answer the errand looks for the right thing.' : 'With your answers the errand looks for the right thing.'}
        {' '}If you leave {one ? 'it' : 'one'} empty, it looks up every case.
      </p>
      {errand.questions.map((question, i) => (
        <div className="errand-question" key={question.q}>
          <label htmlFor={`errand-q${i}`}>{question.q}</label>
          <input id={`errand-q${i}`} type="text" value={answers[i]} maxLength={1000} autoFocus={i === 0} onChange={(e) => set(i, e.target.value)} />
        </div>
      ))}
      <div className="errand-buttons">
        <button type="submit" className="errand-button" disabled={busy}>Write the note</button>
      </div>
      <div className="errand-foot">
        <Session errand={errand}>Back to the session</Session>
        <button type="button" className="errand-link" disabled={busy} onClick={onDrop}>Don't write it</button>
      </div>
    </form>
  );
}

function LeftOut({ items }) {
  if (!items.length) return null;
  return (
    <aside className="errand-out" aria-labelledby="errand-out">
      <h2 id="errand-out">What Loore left out</h2>
      <ul>{items.map((item) => <li key={item}>{item}</li>)}</ul>
      <p>No other user sees this list. If the errand should know something from it, write it into the note.</p>
    </aside>
  );
}

/** What stays with the person: outside the sheet, and theirs to strike. */
function Hers({ words, onStrike }) {
  const [struck, setStruck] = useState('');
  const shown = words || struck;
  if (!shown) return null;
  const strike = () => { setStruck(words ? shown : ''); onStrike(words ? '' : shown); };
  return (
    <p className="errand-hers">
      What stays yours: {words ? <span>{words}</span> : <s>{shown}</s>}
      <button type="button" className="errand-link" onClick={strike}>{words ? 'Strike it' : 'Put it back'}</button>
    </p>
  );
}

function Note({ errand, act, busy, onSaved, onDelete }) {
  const [text, setText] = useState(errand.text);
  const [saved, setSaved] = useState('');
  const [leaving, setLeaving] = useState(false);
  const field = useRef(null);
  const timer = useRef(null);
  const last = useRef(errand.text);

  const save = useCallback(async (body) => {
    try {
      const { data } = await api.put(`/errands/${errand.id}`, body);
      onSaved(data);
      if (body.text !== undefined) setSaved('Saved.');
    } catch (err) {
      setSaved('Your changes are not saved yet.');
    }
  }, [errand.id, onSaved]);

  const change = (value) => {
    setText(value);
    last.current = value;
    setSaved('');
    clearTimeout(timer.current);
    timer.current = setTimeout(() => { timer.current = null; save({ text: value }); }, SAVE_MS);
  };
  // What was typed in the last second is saved when the page is left.
  useEffect(() => () => {
    if (timer.current) {
      clearTimeout(timer.current);
      api.put(`/errands/${errand.id}`, { text: last.current }).catch(() => {});
    }
  }, [errand.id]);

  // The sheet is as long as its text: nothing that goes out is out of sight.
  const fit = useCallback(() => {
    const el = field.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, []);
  useLayoutEffect(fit, [fit, text]);
  useEffect(() => {
    window.addEventListener('resize', fit);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(fit);
    return () => window.removeEventListener('resize', fit);
  }, [fit]);

  const send = () => {
    clearTimeout(timer.current);
    timer.current = null;
    act('send', { text }, async () => {
      setLeaving(true);
      const still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      await new Promise((done) => { setTimeout(done, still ? 0 : LEAVE_MS); });
    });
  };
  const ready = !!text.trim() && !busy;
  useSubmitShortcut(field, send, ready);

  return (
    <>
      <h1>The note</h1>
      {errand.intention && <p className="errand-for">For your intention “{errand.intention}”</p>}
      <p className="errand-lead">
        Whoever goes has only this sheet and knows nothing else about you. Change it as you like.
      </p>
      <div className="errand-desk">
        <div className={`errand-sheet${leaving ? ' errand-sheet-leaving' : ''}`}>
          <textarea ref={field} aria-label="The note" value={text} maxLength={8000} rows={6} onChange={(e) => change(e.target.value)} />
        </div>
        <LeftOut items={errand.left_out} />
        <div>
          <Hers words={errand.hers} onStrike={(hers) => save({ hers })} />
          <div className="errand-send">
            <button type="button" className="errand-button errand-button-send" disabled={!ready} onClick={send}>Send it</button>
            <p>
              The text on the sheet is all that goes out. It goes to {provider(errand)} which searches the web with
              words from it and passes them to a search company.
            </p>
          </div>
        </div>
      </div>
      <div className="errand-foot">
        <Session errand={errand}>Back to the session</Session>
        <button type="button" className="errand-link" disabled={busy} onClick={onDelete}>Delete the note</button>
        <span className="errand-saved" role="status">{saved}</span>
      </div>
    </>
  );
}

/** What it did at once stands under the one line it said before. */
const together = (steps) => steps.reduce((groups, step) => {
  if (step.line || !groups.length) groups.push({ line: step.line, steps: [] });
  if (step.url || step.words) groups[groups.length - 1].steps.push(step);
  return groups;
}, []);

/** What it said it was looking for, with the words or the pages. */
function Trail({ steps, now }) {
  if (!steps.length && !now) return null;
  /* eslint-disable react/no-array-index-key */
  return (
    <ol className="errand-trail">
      {together(steps).map((group, i) => (
        <li key={i}>
          {group.line && <span className="errand-said">{group.line}</span>}
          {group.steps.map((step, j) => (step.url
            ? <a key={j} href={step.url} target="_blank" rel="noopener noreferrer">{step.host}</a>
            : <span key={j} className="errand-words">searched for “{step.words}”</span>))}
        </li>
      ))}
      {now && <li className="errand-now" role="status"><span>{now}</span> <Pulse /></li>}
    </ol>
  );
}

function Sent({ errand, open = false }) {
  if (!errand.sent) return null;
  return (
    <details className="errand-sent" open={open}>
      <summary>The note that went out</summary>
      <div className="errand-sheet"><p>{errand.sent}</p></div>
      {errand.hers && <p className="errand-hers">What stays yours: <span>{errand.hers}</span></p>}
    </details>
  );
}

function Away({ errand, act, busy }) {
  const again = errand.step === 'rereading';
  const stops = again || ['searching', 'writing_up'].includes(errand.step);
  // The line for the second reading stands last while it runs.
  const trail = again ? errand.trail.filter((step) => step.kind !== 'reread') : errand.trail;
  const now = errand.waiting ? 'Waiting for its turn'
    : STEPS[errand.step] || (errand.trail.length ? 'Looking further' : 'Looking for a start');
  return (
    <>
      <h1>On its way</h1>
      <p className="errand-lead">
        It takes some minutes, up to half an hour. You can close this page. What comes back will stand in your session.
      </p>
      {/* Above the trail, which grows: here it stays where it is. Once there is
          nothing left to stop, its room stays, so that the trail doesn't jump. */}
      <div className="errand-buttons" style={stops ? undefined : { visibility: 'hidden' }}>
        <button type="button" className="errand-button" disabled={busy || !stops} onClick={() => act('stop')}>Stop</button>
      </div>
      <Trail steps={trail} now={now} />
      <Sent errand={errand} />
    </>
  );
}

function Ended({ errand, act, busy, onChange, onDelete }) {
  const { state, result } = errand;
  const neverSent = !errand.sent_at;
  let title = 'It came back without a result';
  if (state === 'back') title = 'It is back';
  if (state === 'stopped') title = 'Stopped';
  if (neverSent) title = 'The note was not written';
  let said = errand.message;
  if (state === 'back') said = result ? result.answer : 'You deleted what came back.';
  if (state === 'stopped' && !said) said = 'You stopped it. What it had looked at until then stands here.';
  return (
    <>
      <h1>{title}</h1>
      <p className="errand-lead">{said}</p>
      {state === 'back' && result && (result.remarks || []).map((remark) => (
        <p key={remark} className="errand-remark">{remark}</p>
      ))}
      {errand.meaning && <ErrandMeaning><MarkdownBody>{errand.meaning}</MarkdownBody></ErrandMeaning>}
      {state === 'back' && result && (
        <div className="errand-links">
          <Session errand={errand}>Read all of it in your session</Session>
          <CopyDraft draft={result.draft} />
        </div>
      )}
      {neverSent ? (
        <div className="errand-buttons">
          <button type="button" className="errand-button" disabled={busy} onClick={() => act('retry')}>Try again</button>
        </div>
      ) : <ErrandJudgement errand={errand} onChange={onChange} />}
      {errand.trail.length > 0 && (
        <section className="errand-looked">
          <h2>What it looked for</h2>
          <Trail steps={errand.trail} />
        </section>
      )}
      <Sent errand={errand} open={state !== 'back'} />
      <div className="errand-foot">
        {state !== 'back' && <Session errand={errand}>Back to the session</Session>}
        <button type="button" className="errand-link" disabled={busy} onClick={onDelete}>Delete this errand</button>
      </div>
    </>
  );
}

export default function ErrandPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [errand, setErrand] = useState(null);
  const [gone, setGone] = useState(false);
  const [asks, setAsks] = useState(false);
  const { busy, problem, press } = usePress();
  const latest = useRef(id);
  latest.current = id;

  const load = useCallback(async () => {
    try {
      const { data } = await api.get(`/errands/${id}`);
      if (latest.current === id) setErrand(data);
    } catch (err) {
      if (latest.current === id && err.response && err.response.status === 404) setGone(true);
    }
  }, [id]);

  useEffect(() => { setErrand(null); setGone(false); setAsks(false); load(); }, [load]);
  const works = !!errand && (errand.state === 'writing' || errand.state === 'away');
  useEffect(() => {
    if (!works || gone) return undefined;
    const timer = setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
    const seen = () => { if (!document.hidden) load(); };
    document.addEventListener('visibilitychange', seen);
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', seen); };
  }, [works, gone, load]);

  if (gone) {
    return (
      <main className="errand-page">
        <h1>This errand is not there</h1>
        <p className="errand-lead">It was deleted, or the entry it belonged to was.</p>
        <Link className="errand-link" to="/">Home</Link>
      </main>
    );
  }
  if (!errand) return <main className="errand-page" aria-busy="true" />;

  const session = `/node/${errand.node_id}`;
  // *then* runs between the answer and the page it brings.
  const act = (what, body, then) => press(async () => {
    const { data } = await api.post(`/errands/${errand.id}/${what}`, body || {});
    if (then) await then(data);
    if (data.id) setErrand(data);
  });
  const remove = () => press(async () => {
    await api.delete(`/errands/${errand.id}`);
    navigate(session);
  });
  const shared = { errand, act, busy };
  const onDelete = () => setAsks(true);
  // An answer to a change that comes after "Send it" is an old one.
  const saved = (data) => setErrand((now) => (now && now.state === 'note' ? data : now));
  return (
    <main className="errand-page">
      {errand.state === 'writing' && <Writing {...shared} onGone={() => navigate(session)} />}
      {errand.state === 'questions' && <Questions key={errand.id} {...shared} onDrop={remove} />}
      {errand.state === 'note' && <Note key={errand.id} {...shared} onSaved={saved} onDelete={onDelete} />}
      {errand.state === 'away' && <Away {...shared} />}
      {['back', 'stopped', 'failed'].includes(errand.state) && (
        <Ended {...shared} onChange={setErrand} onDelete={onDelete} />
      )}
      {problem && <p className="errand-problem" role="alert">{problem}</p>}
      {asks && (
        <div className="errand-sure" role="alertdialog" aria-labelledby="errand-sure">
          <p id="errand-sure">
            {errand.state === 'back'
              ? 'Delete the note and what it looked at? What came back stays in your session until you delete it there.'
              : 'Delete the note and everything that belongs to it?'}
          </p>
          <div className="errand-buttons">
            <button type="button" className="errand-button" disabled={busy} onClick={remove}>Delete</button>
            <button type="button" className="errand-link" onClick={() => setAsks(false)}>Keep it</button>
          </div>
        </div>
      )}
    </main>
  );
}
