import React, {
  useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import api from '../api';
import { useAudio } from '../contexts/AudioContext';
import { useToast } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';
import HomeNews from '../components/HomeNews';
import StreamingMicButton from '../components/StreamingMicButton';
import { createBridge } from './bridge';
import {
  clearStarting, clearStopped, markStarting, markStopped, stoppedBefore,
  wasStarting,
} from './marks';
import OwnHomeFrame from './OwnHomeFrame';
import { playRecording } from './play';
import {
  couldNotLine, doesNotRunLine, failureLine, NOT_KEPT, QUESTION_NOT_PASSED,
  READS_OF, readsLine, REPAIRABLE, REPAIRED, SLIP, STILL, stoppedLine,
  wouldLine,
} from './words';
import './ownHome.css';

const MAX_WISH = 6000;
const ASK_EVERY_MS = 2500;
// Heuristic: a new page that was on the screen this long before it stopped
// has been looked at. If its repair fails, it is still there.
const STOOD_MS = 5000;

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
function Row({ line, news = null, children }) {
  return (
    <div className="own-home-row">
      {news}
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

// The bridge of one page on the screen. *couldNot(name)*: Loore could not do
// what the page asked for just now, and the caller says so. *whyStopped*
// tells a page that ended because of that from one that made a mistake.
function usePage({ couldNot, ...given }) {
  const { user } = useUser();
  const unread = useRef(false);
  const latest = useRef(null);
  latest.current = { couldNot, ...given };
  const { page, agreed } = given;
  const answer = useMemo(() => createBridge({
    me: user?.username,
    reads: page.reads.filter((r) => agreed.includes(r)),
    memory: latest.current.memory,
    saveMemory: (memory) => latest.current.saveMemory(memory),
    deeds: Object.fromEntries(Object.keys(latest.current.deeds)
      .map((name) => [name, (...args) => latest.current.deeds[name](...args)])),
    onFailed: (name) => {
      if (READS_OF.includes(name)) unread.current = true;
      latest.current.couldNot(name);
    },
    onNotKept: () => latest.current.onNotKept(),
  }), [page, agreed, user?.username]);
  const whyStopped = (kind) => (unread.current && ['error', 'empty'].includes(kind) ? 'read' : kind);
  return { answer, whyStopped, readAgain: () => { unread.current = false; } };
}

function LivePage({ own, onStopped, onMemory, onLine, onUnread, onSlip }) {
  const deeds = useDeeds();
  const { addToast } = useToast();
  const { page } = own;
  const memoryRef = useRef(own.memory);
  const { answer, whyStopped } = usePage({
    page,
    agreed: own.agreed_reads,
    memory: memoryRef.current,
    saveMemory: async (memory) => {
      await api.put('/own-home/memory', { memory });
      memoryRef.current = memory;
      onMemory(memory);
    },
    deeds,
    couldNot: (name) => (READS_OF.includes(name) ? onUnread()
      : addToast(couldNotLine(name), 8000)),
    onNotKept: () => onLine(NOT_KEPT),
  });

  useEffect(() => {
    // In a tab behind another one a page gets no time to open.
    const left = () => { if (document.hidden) clearStarting(); };
    document.addEventListener('visibilitychange', left);
    window.addEventListener('pagehide', clearStarting);
    return () => {
      document.removeEventListener('visibilitychange', left);
      window.removeEventListener('pagehide', clearStarting);
      clearStarting();
    };
  }, []);

  return (
    <OwnHomeFrame
      title="Your page"
      page={page}
      answer={answer}
      onOpen={() => markStarting(page.id)}
      onSeen={clearStarting}
      onSlip={onSlip}
      onStopped={(kind, line) => {
        clearStarting();
        onStopped(whyStopped(kind), line);
      }}
    />
  );
}

// ── The wish ────────────────────────────────────────────────────────────

function Change({ own, onAsked, onBack }) {
  const { proposal, page, writer } = own;
  const [params] = useSearchParams();
  // of: a page they have looked at and not kept; the change is one of that
  // page, and otherwise one of the page they have, if any. again: what they
  // asked for last stands in the field, because they got no page for it.
  const looked = [proposal, proposal?.before]
    .find((p) => p?.code && p.id === Number(params.get('of')));
  const base = looked ? 'proposal' : (page ? 'page' : 'nothing');
  const [wish, setWish] = useState((params.get('again') && proposal?.wish) || '');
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
  // unfinished draft of it may turn up in Voice or Text mode later, also
  // when they go back to Home in the middle of it.
  const forget = () => sessions.current.splice(0).forEach((id) => {
    api.delete(`/drafts/streaming/${id}/discard`).catch(() => {});
  });
  useEffect(() => forget, []);

  const send = async () => {
    setSending(true);
    setError(null);
    try {
      const { data } = await api.post('/own-home/proposals', {
        wish: wish.trim(), from, ...(from === 'proposal' ? { id: looked.id } : {}),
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
        onSession={(id) => sessions.current.push(id)}
        onTranscriptUpdate={(said) => setWish(join(said).slice(0, MAX_WISH))}
        onComplete={(done) => {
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

const nothing = async () => {};
const NO_DEEDS = {
  record: nothing, write: nothing, open: nothing, play: nothing, go: nothing,
};

// The page they have now, beside another one. When it does not run, Loore's
// Home stands there, as it would on Home.
function Now({ own, page, LooreHome }) {
  const [stopped, setStopped] = useState(false);
  const { answer } = usePage({
    page, agreed: own.agreed_reads, memory: own.memory, saveMemory: nothing,
    deeds: NO_DEEDS, couldNot: () => {}, onNotKept: () => {},
  });
  return stopped ? <LooreHome still /> : (
    <OwnHomeFrame
      title="Your page now" page={page} answer={answer}
      onStopped={() => setStopped(true)}
    />
  );
}

function Beside({
  own, page, LooreHome, newTitle, onStopped, onSeen, memoryRef, children,
}) {
  const [tab, setTab] = useState('new');
  const [line, setLine] = useState(null);
  const [unread, setUnread] = useState(false);
  const [tries, setTries] = useState(0);
  const deeds = useMemo(() => Object.fromEntries(
    ['record', 'write', 'open', 'play', 'go'].map((name) => [name,
      async (...args) => setLine(wouldLine(name,
        name === 'go' ? { place: args[0] } : { question: args[0] }))])), []);
  const { answer, whyStopped, readAgain } = usePage({
    page,
    agreed: own.agreed_reads,
    memory: memoryRef.current,
    saveMemory: async (memory) => { memoryRef.current = memory; },
    deeds,
    couldNot: (name) => (READS_OF.includes(name) ? setUnread(true) : setLine(couldNotLine(name))),
    onNotKept: () => setLine(NOT_KEPT),
  });
  // Only to look at. Its own copy of the memory, so that nothing it does
  // on its own is kept.
  const now = own.active && own.page;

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
            {now ? <Now own={own} page={now} LooreHome={LooreHome} /> : <LooreHome still />}
          </Small>
        </section>
        <section className="own-home-new" aria-label={newTitle}>
          <h2>{newTitle}</h2>
          <p className="own-home-would" role="status">
            {unread ? couldNotLine('entries').replace('your page', 'the page') : line}{' '}
            {unread && (
              <Quiet onClick={() => { readAgain(); setUnread(false); setTries((n) => n + 1); }}>
                Try it again
              </Quiet>
            )}
          </p>
          <OwnHomeFrame
            key={tries} title={newTitle} page={page} answer={answer} onSeen={onSeen}
            onStopped={(kind, at) => onStopped(whyStopped(kind), at)}
            onSlip={() => setLine(SLIP.replace('your page', 'the page'))}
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
  // The pages that did not run, by their proposal's id: {kind, line}.
  const [stops, setStops] = useState({});
  const [error, setError] = useState(null);
  const memoryRef = useRef(own.memory);
  const seenAt = useRef({});
  const id = proposal?.id;
  const writing = proposal?.status === 'writing';
  const before = proposal?.before;
  const runs = (p) => !!p?.code && !stops[p.id];
  // The new page. When there is none, or it doesn't run, the one they
  // looked at before it: it changed nothing on that one.
  const shown = [proposal, before].find(runs) || null;
  const stopped = proposal && stops[id];

  const setProposal = useCallback((next) => {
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

  const setStop = (which, stop) => setStops((prev) => ({ ...prev, [which]: stop }));
  const repair = async (which, { kind, line }) => {
    setError(null);
    try {
      const { data } = await api.post('/own-home/proposals', {
        from: 'proposal', id: which, repair: line ? `${kind}:${line}` : kind,
        stood: Date.now() - (seenAt.current[which] ?? Infinity) >= STOOD_MS,
      });
      setProposal(data.proposal);
    } catch (e) {
      setStop(which, { kind, line });
      setError(messageOf(e, "Loore couldn't be reached. Try it again."));
    }
  };
  const leave = async () => {
    try {
      if (id) await api.delete(`/own-home/proposals${writing ? `/${id}` : ''}`);
    } catch (e) {
      if (e?.response?.status !== 404) {
        setError("Loore couldn't be reached. Try it again.");
        return;
      }
    }
    // "Stop" ends only the writing.
    if (writing && before) setProposal(before);
    else onLeave();
  };
  const keep = async () => {
    try {
      const { data } = await api.post(`/own-home/proposals/${shown.id}/keep`, {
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
  // Why they don't see the page they asked for last.
  let why = null;
  if (proposal.status === 'failed') why = failureLine(proposal, writer.model, !!shown);
  else if (!proposal.code) why = proposal.says;
  else if (stopped) why = doesNotRunLine(stopped.kind);
  const change = () => onChange({
    ...(shown ? { of: shown.id } : {}), ...(shown === proposal ? {} : { again: 1 }),
  });
  const First = shown ? Other : Main;
  const runAgain = stopped && (REPAIRABLE.includes(stopped.kind) ? (
    <First onClick={() => repair(id, stopped)}>Ask {writer.model} to repair it</First>
  ) : <First onClick={() => setStop(id, null)}>Try it again</First>);
  const wrong = error && <p role="alert" className="own-home-error">{error}</p>;

  if (!shown) {
    let title = why;
    if (proposal.status === 'failed') title = 'There is no new page.';
    else if (!proposal.code) title = 'Loore can\u2019t put this on a page.';
    const Next = stopped ? Other : Main;
    return (
      <section className="own-home-ask">
        <h1>{title}</h1>
        <p role="status">{stopped ? 'Your Home is as it was.' : why}</p>
        {wrong}
        <div className="own-home-actions">
          {runAgain}
          <Next onClick={change}>Change what I asked for</Next>
          <Other onClick={leave}>{LEAVE}</Other>
        </div>
      </section>
    );
  }
  const missing = shown.reads.some((r) => !own.agreed_reads.includes(r));
  if (missing) {
    return (
      <Agree
        page={shown} agreed={own.agreed_reads} onLeave={leave} leave={LEAVE}
        onAgreed={(reads) => setOwn((prev) => ({ ...prev, agreed_reads: reads }))}
      />
    );
  }
  const note = shown.says || (shown.repair ? REPAIRED : null);
  return (
    <Beside
      key={shown.id} own={own} page={shown} LooreHome={LooreHome}
      newTitle="The new page" memoryRef={memoryRef}
      onSeen={() => { seenAt.current[shown.id] ??= Date.now(); }}
      onStopped={(kind, line) => {
        // Once, by itself: nobody should have to look at a page that does
        // not run. After that only when they ask.
        if (shown === proposal && REPAIRABLE.includes(kind) && !shown.repair) repair(id, { kind, line });
        else setStop(shown.id, { kind, line });
      }}
    >
      <header className="own-home-says">
        {why ? <><p role="status">{why}</p><p>{STILL}</p></> : note && <p>{note}</p>}
        {wrong}
        <div className="own-home-actions">
          <Main onClick={keep}>Keep it</Main>
          <Other onClick={change}>Change something</Other>
          {runAgain}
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
          <p className="own-home-asked">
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
  const [unread, setUnread] = useState(false);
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
    setUnread(false);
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
  const again = () => {
    clearStopped();
    setStopped(null);
    setUnread(false);
    setTries((n) => n + 1);
  };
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
        onChange={(more) => go(CHANGE, more)}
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
        <Row line={line || (slip && SLIP) || (unread && couldNotLine('entries'))} news={<HomeNews />}>
          {waiting}
          {slip && !line && (
            <Quiet onClick={() => askRepair('error', slip.at)}>Ask {own.writer.model} to repair it</Quiet>
          )}
          {unread && <Quiet onClick={again}>Try it again</Quiet>}
          <Quiet onClick={() => showOwn(false)}>Loore&apos;s Home</Quiet>
          {earlier}
          {change}
        </Row>
        <LivePage
          key={`${own.page.id}:${tries}`} own={own} onMemory={setMemory} onLine={setLine}
          onUnread={() => setUnread(true)}
          onSlip={(at) => { setLine(null); setSlip({ at }); }}
          onStopped={(kind, at) => {
            setLine(null);
            setSlip(null);
            setUnread(false);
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
