import React, {
  useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import api from '../api';
import { useAudio } from '../contexts/AudioContext';
import { useToast } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';
import StreamingMicButton from '../components/StreamingMicButton';
import { createBridge } from './bridge';
import {
  clearStarting, clearStopped, markStarting, markStopped, stoppedBefore,
  wasStarting,
} from './marks';
import OwnHomeFrame from './OwnHomeFrame';
import { playRecording } from './play';
import {
  doesNotRunLine, failureLine, NOT_KEPT, QUESTION_NOT_PASSED, readsLine,
  REPAIRABLE, SLIP, stoppedLine, wouldLine,
} from './words';
import './ownHome.css';

const MAX_WISH = 6000;
const ASK_EVERY_MS = 2500;

// Views of Home, in the address (?home=...), so that Back works.
const CHANGE = 'change';
const NEW = 'new';
const EARLIER = 'earlier';

const messageOf = (error, fallback) => error?.response?.data?.message
  || (typeof error?.response?.data?.code === 'string'
    && error.response.data.error) || fallback;

// ── Small parts ─────────────────────────────────────────────────────────

const Quiet = ({ children, ...props }) => (
  <button type="button" className="own-home-quiet" {...props}>{children}</button>
);
const Main = ({ children, ...props }) => (
  <button type="button" className="own-home-main" {...props}>{children}</button>
);
const Other = ({ children, ...props }) => (
  <button type="button" className="own-home-other" {...props}>{children}</button>
);

// Loore's own row, above the frame and outside the page's reach.
function Row({ line, children }) {
  return (
    <div className="own-home-row">
      {line && <p className="own-home-line" role="status">{line}</p>}
      <div className="own-home-row-buttons">{children}</div>
    </div>
  );
}

// ── What a press on the page does ───────────────────────────────────────

function useDeeds() {
  const navigate = useNavigate();
  const { addToast } = useToast();
  const { loadAudio, loadAudioQueue } = useAudio();
  return useMemo(() => {
    // The thread that opens with the page's question, or a plain start.
    const under = async (question, mode) => {
      if (!question) return null;
      try {
        const { data } = await api.post('/own-home/question', { question, mode });
        return data.node_id;
      } catch (error) {
        addToast(error?.response?.data?.code === 'not_in_page'
          ? QUESTION_NOT_PASSED
          : "Loore couldn't put the question above it just now.", 8000);
        return null;
      }
    };
    return {
      record: async (question) => {
        const id = await under(question, 'voice');
        navigate(id ? `/voice?parent=${id}` : '/voice', {
          state: { record: true, question: id ? question : null },
        });
      },
      write: async (question) => {
        const id = await under(question, 'text');
        navigate(id ? `/node/${id}` : '/textmode');
      },
      open: async (id) => navigate(`/node/${id}`),
      play: async (id) => {
        const played = await playRecording(id, { loadAudio, loadAudioQueue });
        if (!played) addToast('This entry has no recording.', 5000);
      },
      go: async (place, path) => navigate(path),
    };
  }, [navigate, addToast, loadAudio, loadAudioQueue]);
}

// ── Home with the person's page ─────────────────────────────────────────

function LivePage({ own, onStopped, onMemory, onLine, onSlip }) {
  const deeds = useDeeds();
  const { page } = own;
  const failedRead = useRef(false);
  const memoryRef = useRef(own.memory);
  const answer = useMemo(() => createBridge({
    reads: page.reads.filter((r) => own.agreed_reads.includes(r)),
    memory: memoryRef.current,
    saveMemory: async (memory) => {
      await api.put('/own-home/memory', { memory });
      onMemory(memory);
    },
    deeds,
    onReadFailed: () => { failedRead.current = true; },
    onNotKept: () => onLine(NOT_KEPT),
  }), [page, own.agreed_reads, deeds, onMemory, onLine]);

  useEffect(() => {
    markStarting(page.id);
    window.addEventListener('pagehide', clearStarting);
    return () => {
      window.removeEventListener('pagehide', clearStarting);
      clearStarting();
    };
  }, [page.id]);

  return (
    <OwnHomeFrame
      title="Your page"
      page={page}
      answer={answer}
      onSeen={clearStarting}
      onSlip={onSlip}
      onStopped={(kind, line) => {
        clearStarting();
        onStopped(kind === 'error' && failedRead.current ? 'read' : kind, line);
      }}
    />
  );
}

// ── The wish ────────────────────────────────────────────────────────────

function Change({ own, onAsked, onBack }) {
  const { proposal, page, writer } = own;
  const [params] = useSearchParams();
  // After a page they have looked at: a change of that one. Otherwise a
  // change of the page they have, if any.
  const fromNew = params.get('of') === 'new' && !!proposal;
  const again = fromNew && !proposal.code;
  const base = fromNew && proposal.code ? 'proposal' : (page ? 'page' : 'nothing');
  const [wish, setWish] = useState(again ? proposal.wish : '');
  const [fresh, setFresh] = useState(false);
  const [recording, setRecording] = useState(false);
  const [error, setError] = useState(null);
  const [sending, setSending] = useState(false);
  const before = useRef('');
  const sessions = useRef([]);
  const from = fresh ? 'nothing' : base;

  // The field grows with a long wish, so that what was said can be read
  // whole before it is sent. It never shrinks under a hand that made it
  // larger.
  const field = useRef(null);
  useEffect(() => {
    const e = field.current;
    if (e && e.scrollHeight > e.clientHeight) {
      e.style.height = `${e.scrollHeight + e.offsetHeight - e.clientHeight}px`;
    }
  }, [wish]);

  // A finished recording's text begins with the title an entry would get
  // ("# <time> Voice note"). A wish has no title.
  const join = (said) => [
    before.current, (said || '').replace(/^# [^\n]* Voice note\s+/, ''),
  ].filter(Boolean).join('\n\n');
  // The recording served only to say the wish: it is not an entry, and no
  // unfinished draft of it may turn up in Voice or Text mode later.
  const forget = () => sessions.current.splice(0).forEach((id) => {
    api.delete(`/drafts/streaming/${id}/discard`).catch(() => {});
  });
  useEffect(() => forget, []);

  const send = async () => {
    setSending(true);
    setError(null);
    try {
      const { data } = await api.post('/own-home/proposals', {
        wish: wish.trim(), from,
      });
      forget();
      onAsked(data.proposal);
    } catch (e) {
      setSending(false);
      setError(messageOf(e, "Loore couldn't be reached. What you wrote is still here."));
    }
  };

  if (writer.ai_off) {
    return (
      <section className="own-home-ask">
        <h1>What would you rather meet here?</h1>
        <p>
          A model writes the page, and your account&apos;s AI usage is None, so
          no model can. You can change it on the{' '}
          <Link to="/account">Account page</Link>.
        </p>
        <div className="own-home-actions"><Other onClick={onBack}>Back to Home</Other></div>
      </section>
    );
  }
  return (
    <section className="own-home-ask">
      <h1>
        {from === 'nothing' ? 'What would you rather meet here?'
          : 'What should be different?'}
      </h1>
      {from === 'nothing' && (
        <p>
          A page can show your intentions, your entries and your to-do list,
          open a recording under a question of yours, and keep what you set
          on it.
        </p>
      )}
      <textarea
        ref={field}
        aria-label={from === 'nothing' ? 'What you would rather meet here'
          : 'What should be different'}
        value={wish}
        maxLength={MAX_WISH}
        rows={7}
        readOnly={recording}
        onChange={(e) => setWish(e.target.value)}
      />
      {/* 'chat': the server turns no recording set to None into text. The
          recording is no entry and is removed once the wish is sent. */}
      <StreamingMicButton
        aiUsage="chat"
        onRecordingStart={() => { before.current = wish.trim(); setRecording(true); }}
        onTranscriptUpdate={(said) => setWish(join(said).slice(0, MAX_WISH))}
        onComplete={(done) => {
          if (done.sessionId) sessions.current.push(done.sessionId);
          setRecording(false);
          setWish(join(done.content).slice(0, MAX_WISH));
        }}
        onError={() => setRecording(false)}
      />
      {base !== 'nothing' && (
        <label className="own-home-check">
          <input
            type="checkbox" checked={fresh}
            onChange={(e) => setFresh(e.target.checked)}
          />
          Start again with an empty page
        </label>
      )}
      <p className="own-home-small">
        {writer.model} reads what you write here
        {from === 'nothing' ? '' : ' and the code of the page'}, and writes the
        page. It gets none of your entries. A sentence you want on the page
        will stand there as you write it here.
      </p>
      {error && <p role="alert" className="own-home-error">{error}</p>}
      <div className="own-home-actions">
        <Main onClick={send} disabled={!wish.trim() || recording || sending}>
          Write the page
        </Main>
        <Other onClick={onBack}>Back to Home</Other>
      </div>
    </section>
  );
}

// ── Two pages beside each other ─────────────────────────────────────────

const WHOLE = 1040;

// The page they have now, small: laid out as wide as on a real screen, so
// that it is recognised at a glance and the new one has the room. To look
// at only: no press, no focus, no reader stops here. On a narrow screen
// the two pages take turns instead, each at its real size.
function Small({ children }) {
  const box = useRef(null);
  const [zoom, setZoom] = useState(1);
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return undefined;
    const measure = () => {
      // The last call can come after the two pages are gone.
      const width = box.current?.clientWidth;
      setZoom(window.innerWidth < 900 || !width ? 1 : Math.min(1, width / WHOLE));
    };
    const watch = new ResizeObserver(measure);
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  return (
    <div ref={box}>
      <div className="own-home-small-page" inert style={zoom < 1 ? { zoom, width: WHOLE } : undefined}>
        {children}
      </div>
    </div>
  );
}

function Beside({ own, page, LooreHome, newTitle, onStopped, memoryRef, children }) {
  const [tab, setTab] = useState('new');
  const [line, setLine] = useState(null);
  const say = useCallback((text) => setLine(text), []);
  const answer = useMemo(() => {
    const would = (name) => async (...args) => say(wouldLine(name,
      name === 'go' ? { place: args[0] } : { question: args[0] }));
    return createBridge({
      reads: page.reads.filter((r) => own.agreed_reads.includes(r)),
      memory: memoryRef.current,
      saveMemory: async (memory) => { memoryRef.current = memory; },
      deeds: {
        record: would('record'), write: would('write'), open: would('open'),
        play: would('play'), go: would('go'),
      },
      onNotKept: () => say(NOT_KEPT),
    });
  }, [page, own.agreed_reads, memoryRef, say]);
  // Only to look at. Its own copy of the memory, so that nothing it does
  // on its own is kept.
  const now = own.active && own.page;
  const nowAnswer = useMemo(() => (now ? createBridge({
    reads: now.reads.filter((r) => own.agreed_reads.includes(r)),
    memory: own.memory,
    saveMemory: async () => {},
    deeds: {},
  }) : null), [now, own.agreed_reads, own.memory]);
  const [nowStopped, setNowStopped] = useState(false);

  return (
    <>
      {children}
      <div className="own-home-tabs" role="tablist" aria-label="Which page is shown">
        {[['new', newTitle], ['now', 'What you have now']].map(([key, name]) => (
          <button
            key={key} type="button" role="tab" aria-selected={tab === key}
            onClick={() => setTab(key)}
          >
            {name}
          </button>
        ))}
      </div>
      <div className="own-home-beside" data-tab={tab}>
        <section className="own-home-now" aria-label="What you have now">
          <h2>What you have now</h2>
          <Small>
            {now && !nowStopped ? (
              <OwnHomeFrame
                key={now.id} title="Your page now" page={now}
                answer={nowAnswer} onStopped={() => setNowStopped(true)}
              />
            ) : <LooreHome still />}
          </Small>
        </section>
        <section className="own-home-new" aria-label={newTitle}>
          <h2>{newTitle}</h2>
          <p className="own-home-would" role="status">{line}</p>
          <OwnHomeFrame
            title={newTitle} page={page} answer={answer} onStopped={onStopped}
            onSlip={() => say(SLIP.replace('your page', 'the page'))}
          />
        </section>
      </div>
    </>
  );
}

// "Your page reads ...", before a page runs for the first time and when a
// later one wants to read more.
function Agree({ page, agreed, onAgreed, onLeave, leave }) {
  const more = page.reads.filter((r) => !agreed.includes(r));
  const before = page.reads.filter((r) => agreed.includes(r));
  const [error, setError] = useState(null);
  const agree = async () => {
    try {
      const { data } = await api.post('/own-home/agree', { reads: page.reads });
      onAgreed(data.agreed_reads);
    } catch (e) {
      setError(messageOf(e, "Loore couldn't be reached. Try it again."));
    }
  };
  return (
    <section className="own-home-ask">
      <h1>
        {before.length ? `This page also reads ${readsLine(more)}.`
          : `Your page reads ${readsLine(more)}.`}
      </h1>
      <p>
        It shows them to you and can&apos;t send anything out of Loore.
        {page.reads.includes('entries') && ' Entries with AI usage None can '
          + 'be among them. No model reads anything for the page.'}
      </p>
      {error && <p role="alert" className="own-home-error">{error}</p>}
      <div className="own-home-actions">
        <Main onClick={agree}>Show me the page</Main>
        <Other onClick={onLeave}>{leave}</Other>
      </div>
    </section>
  );
}

// ── The page that was asked for ─────────────────────────────────────────

function NewPage({ own, setOwn, LooreHome, onKept, onChange, onLeave }) {
  const { proposal, writer } = own;
  const [stopped, setStopped] = useState(null);
  const [error, setError] = useState(null);
  const memoryRef = useRef(own.memory);
  const id = proposal?.id;
  const writing = proposal?.status === 'writing';

  const setProposal = useCallback((next) => {
    setStopped(null);
    setOwn((prev) => ({ ...prev, proposal: next }));
  }, [setOwn]);

  useEffect(() => {
    if (!writing) return undefined;
    let here = true;
    const ask = async () => {
      try {
        const { data } = await api.get(`/own-home/proposals/${id}`);
        if (here && data.proposal.status !== 'writing') setProposal(data.proposal);
      } catch (e) {
        // Dropped in another window. Anything else is asked again.
        if (here && e?.response?.status === 404) setProposal(null);
      }
    };
    const timer = setInterval(ask, ASK_EVERY_MS);
    return () => { here = false; clearInterval(timer); };
  }, [writing, id, setProposal]);

  const repair = async (kind, line) => {
    try {
      const { data } = await api.post('/own-home/proposals', {
        from: 'proposal', repair: line ? `${kind}:${line}` : kind,
      });
      setProposal(data.proposal);
    } catch (e) {
      setStopped({ kind, line });
      setError(messageOf(e, "Loore couldn't be reached. Try it again."));
    }
  };
  const leave = async () => {
    try {
      if (id) await api.delete(`/own-home/proposals/${id}`);
    } catch (e) {
      if (e?.response?.status !== 404) {
        setError("Loore couldn't be reached. Try it again.");
        return;
      }
    }
    onLeave();
  };
  const keep = async () => {
    try {
      const { data } = await api.post(`/own-home/proposals/${id}/keep`, {
        memory: memoryRef.current,
      });
      onKept(data);
    } catch (e) {
      setError(messageOf(e, "Loore couldn't be reached. The page isn't kept yet."));
    }
  };

  const LEAVE = 'Leave it as it was';
  if (!proposal) {
    return (
      <section className="own-home-ask">
        <h1>There is no new page.</h1>
        <div className="own-home-actions"><Other onClick={onLeave}>Back to Home</Other></div>
      </section>
    );
  }
  if (writing) {
    return (
      <section className="own-home-ask" aria-busy="true">
        <h1>
          {proposal.repair ? `${writer.model} is repairing the page.`
            : `${writer.model} is writing your page.`}
        </h1>
        <p role="status">
          {proposal.repair && 'Something on it did not work. '}
          This takes about a minute. You don&apos;t have to wait here: the page
          will be on Home when you come back.
        </p>
        {proposal.wish && <blockquote className="own-home-wish">{proposal.wish}</blockquote>}
        {error && <p role="alert" className="own-home-error">{error}</p>}
        <div className="own-home-actions"><Other onClick={leave}>Stop</Other></div>
      </section>
    );
  }
  if (proposal.status === 'failed' || !proposal.code) {
    return (
      <section className="own-home-ask">
        <h1>{proposal.status === 'failed' ? 'There is no new page.' : 'Loore can\u2019t put this on a page.'}</h1>
        <p role="status">
          {proposal.status === 'failed'
            ? failureLine(proposal, writer.model) : proposal.says}
        </p>
        {error && <p role="alert" className="own-home-error">{error}</p>}
        <div className="own-home-actions">
          <Main onClick={onChange}>Change what I asked for</Main>
          <Other onClick={leave}>{LEAVE}</Other>
        </div>
      </section>
    );
  }
  const missing = proposal.reads.some((r) => !own.agreed_reads.includes(r));
  if (missing) {
    return (
      <Agree
        page={proposal} agreed={own.agreed_reads} onLeave={leave} leave={LEAVE}
        onAgreed={(reads) => setOwn((prev) => ({ ...prev, agreed_reads: reads }))}
      />
    );
  }
  if (stopped) {
    return (
      <section className="own-home-ask">
        <h1>{doesNotRunLine(stopped.kind)}</h1>
        <p>Your Home is as it was.</p>
        {error && <p role="alert" className="own-home-error">{error}</p>}
        <div className="own-home-actions">
          {REPAIRABLE.includes(stopped.kind) ? (
            <Main onClick={() => repair(stopped.kind, stopped.line)}>
              Ask {writer.model} to repair it
            </Main>
          ) : <Main onClick={() => setStopped(null)}>Try it again</Main>}
          <Other onClick={onChange}>Change what I asked for</Other>
          <Other onClick={leave}>{LEAVE}</Other>
        </div>
      </section>
    );
  }
  return (
    <Beside
      key={id} own={own} page={proposal} LooreHome={LooreHome}
      newTitle="The new page" memoryRef={memoryRef}
      onStopped={(kind, line) => {
        // Once, by itself: nobody should have to look at a page that does
        // not run. After that only when they ask.
        if (REPAIRABLE.includes(kind) && !proposal.repair) repair(kind, line);
        else setStopped({ kind, line });
      }}
    >
      <header className="own-home-says">
        <p>{proposal.says}</p>
        {error && <p role="alert" className="own-home-error">{error}</p>}
        <div className="own-home-actions">
          <Main onClick={keep}>Keep it</Main>
          <Other onClick={onChange}>Change something</Other>
          <Other onClick={leave}>{LEAVE}</Other>
        </div>
      </header>
    </Beside>
  );
}

// ── Earlier pages ───────────────────────────────────────────────────────

const day = (iso) => new Date(iso).toLocaleDateString(undefined, {
  day: 'numeric', month: 'long', year: 'numeric',
});
const time = (iso) => new Date(iso).toLocaleTimeString(undefined, {
  hour: '2-digit', minute: '2-digit',
});

function Earlier({ own, setOwn, LooreHome, onLook, onUsed, onLoores, onBack }) {
  const [params] = useSearchParams();
  const wanted = Number(params.get('v')) || null;
  const [versions, setVersions] = useState(null);
  const [looked, setLooked] = useState(null);
  const [stopped, setStopped] = useState(null);
  const [error, setError] = useState(null);
  const memoryRef = useRef(own.memory);
  const FAILED = "Loore couldn't be reached. Try it again.";

  useEffect(() => {
    let here = true;
    api.get('/own-home/versions').then(
      ({ data }) => here && setVersions(data.versions),
      (e) => here && setError(messageOf(e, FAILED)));
    return () => { here = false; };
  }, []);
  useEffect(() => {
    let here = true;
    setLooked(null);
    setStopped(null);
    if (wanted) {
      api.get(`/own-home/versions/${wanted}`).then(
        ({ data }) => here && setLooked(data.version),
        (e) => here && setError(messageOf(e, FAILED)));
    }
    return () => { here = false; };
  }, [wanted]);

  const use = async () => {
    try {
      const { data } = await api.post(`/own-home/versions/${wanted}/use`);
      onUsed(data);
    } catch (e) { setError(messageOf(e, FAILED)); }
  };

  if (wanted && looked) {
    if (looked.reads.some((r) => !own.agreed_reads.includes(r))) {
      return (
        <Agree
          page={looked} agreed={own.agreed_reads} onLeave={() => onLook(null)}
          leave="Back to the earlier pages"
          onAgreed={(reads) => setOwn((prev) => ({ ...prev, agreed_reads: reads }))}
        />
      );
    }
    const buttons = (
      <div className="own-home-actions">
        {!stopped && <Main onClick={use}>Use this page</Main>}
        <Other onClick={() => onLook(null)}>Back to the earlier pages</Other>
      </div>
    );
    if (stopped) {
      return (
        <section className="own-home-ask">
          <h1>{doesNotRunLine(stopped.kind)}</h1>
          {buttons}
        </section>
      );
    }
    return (
      <Beside
        key={looked.id} own={own} page={looked} LooreHome={LooreHome}
        newTitle={`Your page of ${day(looked.created_at)}`}
        memoryRef={memoryRef} onStopped={(kind) => setStopped({ kind })}
      >
        <header className="own-home-says">
          <p>
            {looked.wish ? `You asked for: ${looked.wish}` : `Your page of ${day(looked.created_at)}.`}
          </p>
          {error && <p role="alert" className="own-home-error">{error}</p>}
          {buttons}
        </header>
      </Beside>
    );
  }
  return (
    <section className="own-home-ask">
      <h1>Earlier pages</h1>
      <p>Look at one beside the page you have now. Nothing changes until you use it.</p>
      {error && <p role="alert" className="own-home-error">{error}</p>}
      <ul className="own-home-list">
        {(versions || []).map((v) => {
          const present = own.page && v.id === own.page.id;
          return (
            <li key={v.id}>
              <button type="button" onClick={() => onLook(v.id)} disabled={present && own.active}>
                <span className="own-home-when">
                  {day(v.created_at)}, {time(v.created_at)}
                  {present && (own.active ? ', the page you have now' : ', your last page')}
                  {v.reverted && ', used again'}
                </span>
                <span className="own-home-wished">{v.wish}</span>
              </button>
            </li>
          );
        })}
        <li>
          <button type="button" onClick={onLoores} disabled={!own.active}>
            <span className="own-home-when">
              Loore&apos;s own Home{own.active ? '' : ', the page you have now'}
            </span>
          </button>
        </li>
      </ul>
      <div className="own-home-actions"><Other onClick={onBack}>Back to Home</Other></div>
    </section>
  );
}

// ── Home ────────────────────────────────────────────────────────────────

/**
 * Home for a person who may have a page of their own (`user.own_home`,
 * only there with OWN_HOME_V1 on). *LooreHome*: Loore's own Home, with
 * `foot` for what stands below its cards and `still` for a copy that is
 * only looked at.
 */
export default function OwnHome({ LooreHome }) {
  const { user, setUser } = useUser();
  const [params, setParams] = useSearchParams();
  const view = params.get('home');
  const expected = !!user?.own_home?.active;
  const [own, setOwn] = useState(null);
  const [failed, setFailed] = useState(false);
  const [stopped, setStopped] = useState(null);
  const [line, setLine] = useState(null);
  const [slip, setSlip] = useState(null);
  const [tries, setTries] = useState(0);
  const top = useRef(null);

  const take = useCallback((data) => {
    setOwn(data);
    setUser((prev) => (prev?.own_home && prev.own_home.active !== data.active
      ? { ...prev, own_home: { ...prev.own_home, active: data.active } } : prev));
  }, [setUser]);

  useEffect(() => {
    let here = true;
    setFailed(false);
    api.get('/own-home/').then(({ data }) => {
      if (!here) return;
      // Only the first time: after "Try it again" the mark is of this visit.
      if (!tries && data.active && wasStarting(data.page.id)) {
        clearStarting();
        markStopped(data.page.id, 'froze', 0);
      }
      setStopped(data.page ? stoppedBefore(data.page.id) : null);
      take(data);
    }, () => here && setFailed(true));
    return () => { here = false; };
  }, [take, tries]);

  const go = useCallback((next, more = {}) => {
    setLine(null);
    setSlip(null);
    setParams(next ? { home: next, ...more } : {});
    window.scrollTo(0, 0);
  }, [setParams]);

  const showOwn = async (on) => {
    try {
      await api.post('/own-home/show', { own: on });
      take({ ...own, active: on });
      if (on) { clearStopped(); setStopped(null); }
      go(null);
    } catch {
      setLine("Loore couldn't be reached. Try it again.");
    }
  };
  const setMemory = useCallback((memory) => {
    setOwn((prev) => (prev ? { ...prev, memory } : prev));
  }, []);
  const again = () => { clearStopped(); setStopped(null); setTries((n) => n + 1); };
  const askRepair = async (kind, at) => {
    try {
      const { data } = await api.post('/own-home/proposals', {
        from: 'page',
        repair: at ? `${kind}:${at}` : kind,
      });
      setOwn((prev) => ({ ...prev, proposal: data.proposal }));
      go(NEW);
    } catch (e) {
      setLine(messageOf(e, "Loore couldn't be reached. Try it again."));
    }
  };

  if (own && view === CHANGE) {
    return (
      <Change
        own={own} onBack={() => go(null)}
        onAsked={(proposal) => {
          setOwn((prev) => ({ ...prev, proposal }));
          go(NEW);
        }}
      />
    );
  }
  if (own && view === NEW) {
    return (
      <NewPage
        own={own} setOwn={setOwn} LooreHome={LooreHome}
        onChange={() => go(CHANGE, { of: 'new' })}
        onLeave={() => { setOwn((prev) => ({ ...prev, proposal: null })); go(null); }}
        onKept={(data) => { clearStopped(); setStopped(null); take(data); go(null); }}
      />
    );
  }
  if (own && view === EARLIER) {
    return (
      <Earlier
        own={own} setOwn={setOwn} LooreHome={LooreHome}
        onLook={(v) => go(EARLIER, v ? { v } : {})}
        onLoores={() => showOwn(false)} onBack={() => go(null)}
        onUsed={(data) => { clearStopped(); setStopped(null); take(data); go(null); }}
      />
    );
  }

  const proposal = own?.proposal;
  const waiting = proposal && (
    <p className="own-home-waiting" role="status">
      {proposal.status === 'writing' ? 'Your new page is being written.'
        : proposal.status === 'ready' && proposal.code ? 'Your new page is here.'
          : 'There is an answer to what you asked for.'}{' '}
      <Quiet onClick={() => go(NEW)}>
        {proposal.status === 'writing' ? 'Show' : 'Look at it'}
      </Quiet>
    </p>
  );
  const change = <Quiet onClick={() => go(CHANGE)}>Change this page</Quiet>;
  const earlier = <Quiet onClick={() => go(EARLIER)}>Earlier pages</Quiet>;

  // Nothing is known yet: not Loore's Home for a moment and then theirs.
  if (!own && !failed && expected) return <div className="own-home-opening" aria-busy="true" />;

  if (own?.active && !stopped) {
    return (
      <div className="own-home" ref={top}>
        <Row line={line || (slip && SLIP)}>
          {waiting}
          {slip && !line && (
            <Quiet onClick={() => askRepair('error', slip.at)}>Ask {own.writer.model} to repair it</Quiet>
          )}
          <Quiet onClick={() => showOwn(false)}>Loore&apos;s Home</Quiet>
          {earlier}
          {change}
        </Row>
        <LivePage
          key={`${own.page.id}:${tries}`} own={own} onMemory={setMemory} onLine={setLine}
          onSlip={(at) => { setLine(null); setSlip({ at }); }}
          onStopped={(kind, at) => {
            setLine(null);
            setSlip(null);
            // What passes by itself is tried again at the next visit.
            if (!['read', 'load'].includes(kind)) markStopped(own.page.id, kind, at);
            setStopped({ kind, line: at });
          }}
        />
      </div>
    );
  }

  const why = own?.active && stopped ? stoppedLine(stopped.kind)
    : (failed && expected ? stoppedLine('load') : null);
  const newcomer = user?.has_own_entries === false;
  return (
    <>
      {why && (
        <div className="own-home">
          <Row line={line || why}>
            <Quiet onClick={again}>Try it again</Quiet>
            {own && REPAIRABLE.includes(stopped?.kind) && (
              <Quiet onClick={() => askRepair(stopped.kind, stopped.line)}>Ask {own.writer.model} to repair it</Quiet>
            )}
            {own && earlier}
          </Row>
        </div>
      )}
      <LooreHome
        foot={own && !newcomer && !why ? (
          <div className="own-home-foot">
            {line && <p className="own-home-line" role="status">{line}</p>}
            {waiting}
            <div>
              {own.page && !own.active && <Quiet onClick={() => showOwn(true)}>Your page</Quiet>}
              {own.page && earlier}
              {change}
            </div>
          </div>
        ) : null}
      />
    </>
  );
}
