import React, { useEffect, useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import { ModeCards } from '../components/cohort/sessions';
import {
  FIRST_REFLECTION_EYEBROW, FIRST_REFLECTION_NOTE, LISTEN_LABEL, OPEN_FAILED,
  freePeriodOf, isUninvited, openFirstReflection,
} from '../utils/freePeriod';

// The first reflection of a person who signed up uninvited (Peter,
// 2026-12-11: "An uninvited person gets the prepared first question, then
// the same dialog, then 14 days with no card"). Before their free period
// starts, every other page brings them here until they open it; the
// question is the server's (`free_period.question`, one place for every
// client), with its audio when the one file made for everyone is there.
// "Answer by voice" / "Answer in text" make the thread (POST
// /api/free-period/reflection: the prompt node and Loore's first message,
// the question; no model call) and open it, Voice at the record button.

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
  if (!user || !isUninvited(fp) || fp.state !== 'not_started') {
    return <Navigate to="/" replace />;
  }
  const question = (fp.question && fp.question.text) || '';
  const audio = fp.question && fp.question.audio;
  const begun = !!(fp.paths && fp.paths.reflection);

  const open = async (mode) => {
    if (busy) return;
    setBusy(mode);
    setError(null);
    try {
      const res = await openFirstReflection(mode);
      const data = (res && res.data) || {};
      if (data.free_period) setUser({ ...user, free_period: data.free_period });
      const target = data.open && data.open[mode];
      navigate(target || `/node/${data.question_node_id}`);
    } catch (e) {
      const said = e && e.response && e.response.data && e.response.data.error;
      setError(typeof said === 'string' ? said : OPEN_FAILED);
      setBusy(null);
    }
  };

  return (
    <div style={pageStyle}>
      <div style={eyebrowStyle}>{FIRST_REFLECTION_EYEBROW}</div>
      <h1 style={questionStyle} data-testid="first-question">{question}</h1>
      {audio && <ListenButton src={audio} />}
      <ModeCards verb={begun ? 'Continue' : 'Answer'}
        voice={!!user.voice_mode_enabled} busy={busy} onOpen={open} />
      <p style={noteStyle}>{FIRST_REFLECTION_NOTE}</p>
      {error && <p role="alert" style={errorStyle}>{error}</p>}
    </div>
  );
}
