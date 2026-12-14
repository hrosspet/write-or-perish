import React, { useEffect, useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import api from '../api';
import { ModeCards } from '../components/cohort/sessions';
import PrefillConsentCard from '../components/PrefillConsentCard';
import {
  FIRST_REFLECTION_EYEBROW, FIRST_REFLECTION_NOTE, LISTEN_LABEL, OPEN_FAILED,
  SKIP_LABEL, freePeriodOf, openFirstReflection, questionPending,
  skipFirstQuestion,
} from '../utils/freePeriod';
import {
  PREFILL_LOOKING, PROFILE_LATER, STILL_PREPARING, prefillAsks,
  prefillChecking, prefillRefusedText,
} from '../utils/tweetSeed';

// The question a person who signed up uninvited is asked first, once their
// free period runs (Peter, 2026-12-11: "uninvited users should get the
// decision to start free period right after they sign up. The cost of the
// first reflection is not that high in expectation, but it should count
// towards their free limit"). They land here after "Start", and every
// page but Account's and the about pages brings them here until they
// answer or skip it. The question is the server's (`free_period.question`,
// one place for every client), with its audio when the one file made for
// everyone is there. "Answer by voice" / "Answer in text" make an ordinary
// thread of the mode's whose first message is the question (POST
// /api/free-period/reflection; no model call) and open it, Voice at the
// record button; its replies count toward the period's ceiling like any
// other use. "Not now" skips it for good (Home still asks it while the
// person has written nothing).
//
// Before the question (A.202; Peter, 2026-12-14: "opting in to prefill
// shouldn't let the users in until the prefill is done"): when Loore knows
// it has the person's public tweets (a bundle, or the Community Archive;
// the server's `prefill_offer`), this page first asks whether to fill the
// account with them (PrefillConsentCard). While Loore is still looking it
// waits on a small progress state ("Looking for your public tweets…", a
// few seconds at most: the server stops saying "checking" after them).
// After a Yes the person stays on "Preparing your starting point…" until
// the material is in (or the server's wait limit passed), so the question's
// thread is made after the load and reads the loaded profile and
// intentions. "Not now" goes straight on to the question.

// How often the small progress state reads the user again.
export const LOOKING_POLL_MS = 2000;

const progressPageStyle = {
  maxWidth: 520, margin: '0 auto', padding: 'clamp(2.5rem, 9vh, 5.5rem) 1.5rem 3rem',
  boxSizing: 'border-box',
};

function LookingForTweets() {
  const { setUser } = useUser();
  useEffect(() => {
    let cancelled = false;
    const timer = setInterval(async () => {
      try {
        const res = await api.get('/dashboard', { params: { profile: 0 } });
        if (!cancelled && res && res.data && res.data.user) setUser(res.data.user);
      } catch (e) {
        // A missed read is retried on the next tick.
      }
    }, LOOKING_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [setUser]);
  return (
    <p role="status" aria-live="polite" style={{
      fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.95rem',
      color: 'var(--text-secondary)', textAlign: 'center', margin: 0,
    }} data-testid="prefill-looking">
      {PREFILL_LOOKING}
    </p>
  );
}

// What the wait left to say above the question; with no starting point,
// why a Yes brought nothing in (the server's `prefill_refused`).
export function afterWaitLine(sp, user) {
  if (!sp) {
    return user && user.prefill_consent === 'yes'
      ? prefillRefusedText(user.prefill_refused) : null;
  }
  if ((sp.status === 'checking' || sp.status === 'preparing') && sp.waited_out) {
    return STILL_PREPARING;
  }
  if (sp.status === 'ready' && sp.kind === 'tweets' && sp.profile_later) {
    return PROFILE_LATER;
  }
  if (sp.status === 'failed') {
    return "Your starting point isn't ready yet. Something went wrong while bringing it in. We've been alerted and will set it up for you.";
  }
  return null;
}

function waitsForStartingPoint(sp) {
  return !!(sp && (sp.status === 'checking' || sp.status === 'preparing')
    && !sp.waited_out);
}

const pageStyle = {
  maxWidth: 620, margin: '0 auto', padding: 'clamp(2.5rem, 9vh, 5.5rem) 1.5rem 3rem',
  textAlign: 'center', boxSizing: 'border-box',
};

const eyebrowStyle = {
  fontFamily: 'var(--sans)', fontWeight: 400, fontSize: '0.72rem',
  letterSpacing: '0.18em', textTransform: 'uppercase',
  color: 'var(--accent)', marginBottom: '1.6rem',
};

const questionStyle = {
  fontFamily: 'var(--serif)', fontWeight: 300,
  fontSize: 'clamp(1.5rem, 4.2vw, 2.1rem)', lineHeight: 1.35,
  color: 'var(--text-primary)', margin: '0 auto 1.6rem', maxWidth: 560,
};

const listenStyle = {
  background: 'transparent', border: 'none', padding: '6px 0',
  color: 'var(--text-secondary)', cursor: 'pointer',
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.9rem',
  letterSpacing: '0.03em', textDecoration: 'underline',
  textUnderlineOffset: 4, marginBottom: '1.4rem',
};

const errorStyle = {
  fontFamily: 'var(--sans)', fontSize: '0.9rem', color: 'var(--error)',
  marginTop: '1rem',
};

const skipStyle = {
  background: 'transparent', border: 'none', padding: '6px 0',
  color: 'var(--text-muted)', cursor: 'pointer',
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.88rem',
  letterSpacing: '0.03em', marginTop: '1.2rem',
};

const noteStyle = {
  fontFamily: 'var(--sans)', fontWeight: 300, fontSize: '0.88rem',
  color: 'var(--text-muted)', lineHeight: 1.6, marginTop: '1.2rem',
};

function ListenButton({ src }) {
  const audioRef = useRef(null);
  const [playing, setPlaying] = useState(false);
  useEffect(() => () => {
    if (audioRef.current) audioRef.current.pause();
  }, []);
  const toggle = () => {
    if (!audioRef.current) {
      const base = process.env.REACT_APP_BACKEND_URL || '';
      const audio = new Audio(src.startsWith('http') ? src : `${base}${src}`);
      audio.onended = () => setPlaying(false);
      audio.onpause = () => setPlaying(false);
      audioRef.current = audio;
    }
    const audio = audioRef.current;
    if (playing) {
      audio.pause();
      return;
    }
    const started = audio.play();
    setPlaying(true);
    if (started && typeof started.catch === 'function') {
      started.catch(() => setPlaying(false));
    }
  };
  return (
    <button type="button" style={listenStyle} onClick={toggle}
      aria-pressed={playing} data-testid="first-question-listen">
      {playing ? 'Pause' : LISTEN_LABEL}
    </button>
  );
}

export default function FirstReflectionPage() {
  const { user, setUser } = useUser();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const fp = freePeriodOf(user);
  // Set once the person answered or skipped: the page is on its way out
  // and leaves the move to its own navigate.
  const leaving = useRef(false);
  if (!user || !questionPending(fp)) {
    return leaving.current ? null : <Navigate to="/" replace />;
  }
  // First: whether to fill the account from the person's tweets, and the
  // wait after a Yes (A.202).
  const sp = user.starting_point;
  if (waitsForStartingPoint(sp) || prefillAsks(user)) {
    return (
      <div style={progressPageStyle}>
        <PrefillConsentCard style={{ maxWidth: 'none' }}
          onAnswered={() => {}} onDone={() => {}} />
      </div>
    );
  }
  if (prefillChecking(user)) {
    return <div style={progressPageStyle}><LookingForTweets /></div>;
  }
  const afterWait = afterWaitLine(sp, user);
  const question = (fp.question && fp.question.text) || '';
  const audio = fp.question && fp.question.audio;

  // The server's answer has the question no longer pending: the user is
  // updated with the move, so the gate does not bring the person back.
  const settle = (data) => {
    leaving.current = true;
    if (data && data.free_period) setUser({ ...user, free_period: data.free_period });
  };

  const open = async (mode) => {
    if (busy) return;
    setBusy(mode);
    setError(null);
    try {
      const res = await openFirstReflection(mode);
      const data = (res && res.data) || {};
      settle(data);
      const target = data.open && data.open[mode];
      navigate(target || `/node/${data.question_node_id}`);
    } catch (e) {
      const said = e && e.response && e.response.data && e.response.data.error;
      setError(typeof said === 'string' ? said : OPEN_FAILED);
      setBusy(null);
    }
  };

  const skip = async () => {
    if (busy) return;
    setBusy('skip');
    setError(null);
    try {
      const res = await skipFirstQuestion();
      settle((res && res.data) || {});
      navigate('/');
    } catch (e) {
      setError(OPEN_FAILED);
      setBusy(null);
    }
  };

  return (
    <div style={pageStyle}>
      {afterWait && (
        <p role="status" style={{ ...noteStyle, marginTop: 0, marginBottom: '1.6rem' }}
          data-testid="first-question-after-wait">
          {afterWait}
        </p>
      )}
      <div style={eyebrowStyle}>{FIRST_REFLECTION_EYEBROW}</div>
      <h1 style={questionStyle} data-testid="first-question">{question}</h1>
      {audio && <ListenButton src={audio} />}
      <ModeCards verb="Answer" voice={!!user.voice_mode_enabled} busy={busy}
        onOpen={open} fit />
      <p style={noteStyle}>{FIRST_REFLECTION_NOTE}</p>
      <div>
        <button type="button" style={skipStyle} onClick={skip}
          disabled={!!busy} data-testid="first-question-skip">
          {SKIP_LABEL}
        </button>
      </div>
      {error && <p role="alert" style={errorStyle}>{error}</p>}
    </div>
  );
}
