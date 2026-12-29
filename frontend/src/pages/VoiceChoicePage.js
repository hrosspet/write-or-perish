import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, Navigate } from 'react-router-dom';
import { FaCheck, FaPause, FaPlay } from 'react-icons/fa';
import api from '../api';
import { useAudio } from '../contexts/AudioContext';
import { useAppDialogOpen } from '../contexts/AppDialogContext';
import { useUser } from '../contexts/UserContext';
import {
  aboutVoice, choiceIsGone, defaultVoice, loadVoices, sampleUrl, voiceInUse,
} from '../utils/voices';
import './VoiceChoicePage.css';

// Loore's voice (/account/voice, from the Account page and the phone apps):
// every voice Loore can read in, one sample each. Pressing a card plays it;
// a second, separate act ("Use this voice") makes it the account's, so that
// listening around changes nothing. The layout and the keys are those of the
// page the owner chose Loore's own voice on (2026-12-29).
//
// `cur` is the voice the person is at in the list. `comparing`: the voice in
// use plays from the bar at the top, and `cur` keeps its place, so a
// candidate can be heard against it and is not lost among a hundred.

const SEXES = [['', 'All'], ['woman', 'Women'], ['man', 'Men']];

// What the two kinds of voices do. The makers' other names for them mean
// nothing to a listener. A voice's name says HD too (backend speech_voices.json).
const isHd = (voice) => voice.kind === 'hd';
const GROUPS = [
  { key: 'steady', title: 'Steady voices', about: 'They read the same words the same way every time.', holds: (v) => !isHd(v) },
  { key: 'hd', title: 'HD voices', about: 'They follow the mood of a text, and read it a little differently each time.', holds: isHd },
];

const MESSAGE_MS = 7000;

const capital = (s) => s.replace(/^./, (c) => c.toUpperCase());

export default function VoiceChoicePage() {
  const { setUser } = useUser();
  const { isPlaying: reading, pause: pauseReading } = useAudio();
  const dialogOpen = useAppDialogOpen();

  const [offer, setOffer] = useState(undefined); // undefined: not here yet; null: there is no choice
  const [loadFailed, setLoadFailed] = useState(false);
  const [sex, setSex] = useState('');
  const [curId, setCurId] = useState(null);
  const [comparing, setComparing] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [all, setAll] = useState(false); // from one voice to the next, by itself
  const [heard, setHeard] = useState(() => new Set());
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null); // { text, problem }

  const audioRef = useRef(null);
  const progressRef = useRef(null);
  const listRef = useRef(null);
  const inUseRef = useRef(null);

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      setOffer(await loadVoices());
    } catch (e) {
      setLoadFailed(true);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const say = useCallback((text, problem = false) => setMessage({ text, problem }), []);
  // A problem stays until the next thing the person does; the rest goes.
  useEffect(() => {
    if (!message || message.problem) return undefined;
    const timer = setTimeout(() => setMessage(null), MESSAGE_MS);
    return () => clearTimeout(timer);
  }, [message]);

  const voices = useMemo(() => {
    const offered = offer?.voices || [];
    return GROUPS.flatMap((g) => offered.filter(g.holds));
  }, [offer]);
  const shown = useMemo(() => voices.filter((v) => !sex || v.sex === sex), [voices, sex]);
  const cur = voices.find((v) => v.id === curId) || null;
  const inUse = voiceInUse(offer);
  const standard = defaultVoice(offer);
  const now = comparing ? inUse : cur;

  // ---- playing ----

  const cardOf = (id) => [...(listRef.current?.querySelectorAll('[data-voice]') || [])]
    .find((c) => c.dataset.voice === id);

  const play = (voice, compare = false) => {
    const el = audioRef.current;
    if (!el || !voice) return;
    pauseReading?.(); // what Loore is reading elsewhere in the app
    setMessage(null);
    setComparing(compare);
    if (!compare) {
      // The keyboard's place moves along with the voice.
      const inList = listRef.current?.contains(document.activeElement);
      setCurId(voice.id);
      const card = cardOf(voice.id);
      card?.scrollIntoView?.({ block: 'nearest' });
      if (inList) card?.querySelector('button')?.focus({ preventScroll: true });
    }
    if (!voice.sample) {
      el.pause();
      cannotPlay(voice);
      return;
    }
    el.src = sampleUrl(voice);
    el.volume = Math.min(1, Math.max(0, voice.volume ?? 1));
    const started = el.play();
    started?.catch((e) => { if (e?.name !== 'AbortError') cannotPlay(voice); });
  };
  const cannotPlay = (voice) => {
    setPlaying(false);
    setAll(false);
    say(`${voice.name} can't be played right now.`, true);
  };

  const step = (by, onItsOwn = false) => {
    if (!shown.length) return;
    let at = shown.findIndex((v) => v.id === curId);
    if (cur && at < 0) {
      // The filter hides the voice the person is at: on from its place.
      const place = voices.indexOf(cur);
      at = shown.findIndex((v) => voices.indexOf(v) > place);
      if (at < 0) at = shown.length;
      if (by > 0) at -= 1;
    }
    // Playing one after the other, a voice without a sample is passed by.
    const next = onItsOwn ? shown.slice(at + 1).find((v) => v.sample) : shown[at + by];
    if (next) {
      play(next);
    } else {
      if (onItsOwn) setAll(false);
      say(by > 0 ? 'That was the last voice.' : 'This is the first voice.');
    }
  };

  const toggle = () => {
    const el = audioRef.current;
    if (!now) step(1);
    else if (playing) el.pause();
    else if (el.ended || el.error || !now.sample) play(now, comparing);
    else {
      pauseReading?.();
      el.play()?.catch((e) => { if (e?.name !== 'AbortError') cannotPlay(now); });
    }
  };
  const press = (voice) => {
    if (voice.id === curId && !comparing && playing) audioRef.current.pause();
    else play(voice);
  };
  const again = () => { if (cur) play(cur); };
  const playAll = () => {
    if (all) { setAll(false); return; }
    setAll(true);
    if (!cur) step(1);
    else if (comparing || audioRef.current.ended) play(cur);
    else if (!playing) toggle();
  };
  // With no candidate yet, or at the voice in use itself, it is simply
  // played in its place in the list.
  const compare = () => {
    if (!inUse) return;
    if (comparing && playing) { audioRef.current.pause(); return; }
    if (all) setAll(false);
    if (!cur || cur.id === inUse.id) {
      if (sex && inUse.sex !== sex) setSex('');
      play(inUse);
    } else {
      play(inUse, true);
    }
  };
  // The card of the voice in use may only now be back on the page (the
  // filter was taken off for it).
  useEffect(() => {
    if (curId) cardOf(curId)?.scrollIntoView?.({ block: 'nearest' });
  }, [sex]); // eslint-disable-line react-hooks/exhaustive-deps

  const onTime = () => {
    const el = audioRef.current;
    if (!el.duration) return;
    if (progressRef.current) {
      progressRef.current.style.transform = `scaleX(${Math.min(1, (el.currentTime + 0.25) / el.duration)})`;
    }
    if (now && el.currentTime > el.duration / 2 && !heard.has(now.id)) {
      setHeard((h) => new Set(h).add(now.id));
    }
  };
  const onEnded = () => {
    setPlaying(false);
    if (all && !comparing) step(1, true);
  };

  // Something else in the app starts to read (the bar at the top): the
  // sample stops. Leaving the page lets go of the sound.
  useEffect(() => { if (reading) audioRef.current?.pause(); }, [reading]);
  useEffect(() => {
    const el = audioRef.current;
    return () => {
      if (!el) return;
      el.pause();
      el.removeAttribute('src');
      el.load?.();
    };
  }, []);

  // ---- choosing ----

  const savingRef = useRef(false);
  // `id` null: back to the default, whichever voice that is later.
  const use = async (id) => {
    if (savingRef.current || !offer) return;
    const before = offer;
    const after = { ...offer, current: id };
    const voice = voiceInUse(after);
    savingRef.current = true;
    setSaving(true);
    setMessage(null);
    setOffer(after);
    try {
      const { data } = await api.put('/dashboard/user', { speech_voice: id });
      if (data?.user) setUser(data.user);
      say(`From now on, Loore reads to you in ${voice.name}'s voice.`);
    } catch (e) {
      setOffer(before);
      const still = voiceInUse(before);
      say(`That wasn't saved. Loore still reads in ${still ? `${still.name}'s` : 'its earlier'} voice. Please try again.`, true);
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };
  // The button pressed for it goes away; the voice in use is beside it.
  const toDefault = (e) => {
    if (e.detail === 0) inUseRef.current?.focus({ preventScroll: true });
    use(null);
  };
  const curInUse = !!cur && cur.id === inUse?.id;
  const useCur = () => { if (cur && !curInUse) use(cur.id); };

  // ---- the keys ----

  const keysRef = useRef(null);
  keysRef.current = {
    ' ': toggle, ArrowRight: () => step(1), ArrowLeft: () => step(-1), Enter: again,
    a: playAll, c: compare, u: useCur,
  };
  useEffect(() => {
    if (dialogOpen || !offer) return undefined;
    const onKey = (e) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      const at = e.target instanceof Element ? e.target : document.body;
      if (at.closest('input, textarea, select, [contenteditable="true"], [role="dialog"], [role="menu"]')) return;
      // A focused button or link keeps the keys that press it.
      if ((e.key === ' ' || e.key === 'Enter') && at.closest('button, a')) return;
      const act = keysRef.current[e.key.length === 1 ? e.key.toLowerCase() : e.key];
      if (!act) return;
      e.preventDefault();
      act();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [dialogOpen, offer]);

  if (offer === null) return <Navigate to="/account" replace />;

  const tabStop = shown.some((v) => v.id === curId) ? curId : shown[0]?.id;
  const sounding = (voice) => playing && !comparing && voice.id === curId;

  return (
    <main className="voice-choice" data-empty={!offer || undefined}>
      <header className="voice-choice-head">
        <div>
          <Link to="/account#voice" className="voice-choice-back">‹ Account</Link>
          <h1>Loore's voice</h1>
          <p>
            Press a voice to hear it. Choose one with “Use this voice”, and Loore
            reads to you in it from then on. What it has already read to you keeps
            its sound.
          </p>
          <p className="voice-choice-quiet">
            The card names the language a voice was made for; it reads others too.
            Microsoft makes the voices, and gets the text that Loore reads aloud.
          </p>
        </div>
        {offer?.text && (
          <figure className="voice-choice-text">
            <figcaption>They all read these words:</figcaption>
            <blockquote>“{offer.text}”</blockquote>
          </figure>
        )}
      </header>

      {!offer && !loadFailed && <p role="status" className="voice-choice-wait">Loading the voices…</p>}
      {loadFailed && (
        <div role="alert" className="voice-choice-wait">
          <p>The voices didn't load.</p>
          <button type="button" className="voice-choice-button" onClick={load}>Try again</button>
        </div>
      )}

      {offer && (
        <>
          {choiceIsGone(offer) && standard && (
            <div className="voice-choice-gone" role="note">
              <p>
                The voice you chose is no longer offered. Loore reads in the default
                voice, {standard.name}, until you choose another.
              </p>
              <button type="button" className="voice-choice-button" disabled={saving} onClick={toDefault}>
                Keep {standard.name}
              </button>
            </div>
          )}

          <div className="voice-choice-top">
            <div className="voice-choice-now">
              {inUse && (
                <button
                  ref={inUseRef}
                  type="button"
                  className="voice-choice-in-use"
                  data-sounding={(playing && comparing) || undefined}
                  aria-label={`${playing && comparing ? 'Pause' : 'Play'} ${inUse.name}, the voice in use`}
                  aria-keyshortcuts="C"
                  onClick={(e) => { giveBackKeys(e); compare(); }}
                >
                  {playing && comparing ? <FaPause aria-hidden="true" /> : <FaPlay aria-hidden="true" />}
                  <span>In use</span>
                  <b>{inUse.name}</b>
                  <Key>C</Key>
                  {playing && comparing && <i ref={progressRef} aria-hidden="true" />}
                </button>
              )}
              {standard && inUse && inUse.id !== standard.id && (
                <button type="button" className="voice-choice-to-default" disabled={saving} onClick={toDefault}>
                  Back to the default, {standard.name}
                </button>
              )}
            </div>
            <div className="voice-choice-sexes" role="group" aria-label="Which voices">
              {SEXES.map(([key, label]) => (
                <button key={label} type="button" aria-pressed={sex === key} onClick={(e) => { giveBackKeys(e); setSex(key); }}>
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div ref={listRef}>
            {GROUPS.map(({ key, title, about, holds }) => {
              const mine = shown.filter(holds);
              if (!mine.length) return null;
              return (
                <section key={key} aria-labelledby={`voices-${key}`}>
                  <h2 id={`voices-${key}`}>{title}</h2>
                  <p className="voice-choice-quiet">{about}</p>
                  <ul className="voice-choice-cards">
                    {mine.map((voice) => (
                      <VoiceCard
                        key={voice.id}
                        voice={voice}
                        inUse={voice.id === inUse?.id}
                        isDefault={voice.id === standard?.id}
                        current={voice.id === curId}
                        sounding={sounding(voice)}
                        heard={heard.has(voice.id)}
                        tabStop={voice.id === tabStop}
                        saving={saving}
                        progressRef={progressRef}
                        onPress={press}
                        onUse={use}
                      />
                    ))}
                  </ul>
                </section>
              );
            })}
          </div>

          <div className="voice-choice-foot">
            <div role="status" className="voice-choice-says">
              {message && !message.problem && <p>{message.text}</p>}
            </div>
            <div role="alert" className="voice-choice-says">
              {message?.problem && <p data-problem>{message.text}</p>}
            </div>
            <div className="voice-choice-player" role="region" aria-label="Player">
              <div>
                <div className="voice-choice-what">
                  {now ? (
                    <>
                      <p className="voice-choice-name">{now.name}</p>
                      <p>{comparing ? 'The voice in use' : capital(aboutVoice(now))}</p>
                    </>
                  ) : (
                    <>
                      <p className="voice-choice-name">Press a voice to hear it</p>
                      <p className="voice-choice-long">or the space bar, to begin with the first.</p>
                    </>
                  )}
                </div>
                <div className="voice-choice-row">
                  {comparing && cur ? (
                    <Press hint="Enter" onClick={again}>Back to {cur.name}</Press>
                  ) : (
                    <Press hint="←" shortcut="ArrowLeft" onClick={() => step(-1)}>Previous</Press>
                  )}
                  <Press hint="Space" onClick={toggle} className="voice-choice-play">{playing ? 'Pause' : 'Play'}</Press>
                  <Press hint="→" shortcut="ArrowRight" onClick={() => step(1)}>Next</Press>
                  <Press hint="A" onClick={playAll} aria-pressed={all}>
                    <span>
                      {all ? 'Stop' : 'Play all'}
                      <span className="voice-choice-long">{all ? ' after this one' : ' from here'}</span>
                    </span>
                  </Press>
                </div>
                <Press
                  hint={cur && !curInUse && !saving ? 'U' : null}
                  shortcut="U"
                  onClick={useCur}
                  className="voice-choice-use"
                  disabled={!cur}
                  aria-disabled={curInUse || saving || undefined}
                  data-in-use={(curInUse && !saving) || undefined}
                >
                  {saving ? 'Saving…' : curInUse ? <><FaCheck aria-hidden="true" /> In use</>
                    : comparing ? `Use ${cur.name}` : 'Use this voice'}
                </Press>
              </div>
            </div>
          </div>
        </>
      )}
      <audio
        ref={audioRef}
        preload="none"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={onEnded}
        onTimeUpdate={onTime}
        onError={() => { if (now && audioRef.current?.getAttribute('src')) cannotPlay(now); }}
      />
    </main>
  );
}

/** One voice: pressed, it plays; while the person is at it, "Use" makes it theirs. */
function VoiceCard({
  voice, inUse, isDefault, current, sounding, heard, tabStop, saving, progressRef, onPress, onUse,
}) {
  const playRef = useRef(null);
  const about = aboutVoice(voice);
  const name = [
    `${sounding ? 'Pause' : 'Play'} ${voice.name}`, about,
    isDefault && 'the default', inUse && 'in use', heard && 'heard',
  ].filter(Boolean).join(', ');
  return (
    <li
      className="voice-choice-card"
      data-voice={voice.id}
      data-in-use={inUse || undefined}
      data-current={current || undefined}
      data-sounding={sounding || undefined}
      data-heard={heard || undefined}
    >
      <button
        ref={playRef}
        type="button"
        className="voice-choice-say"
        aria-label={name}
        // One stop for the Tab key; the arrow keys go from voice to voice.
        tabIndex={tabStop ? 0 : -1}
        onClick={(e) => { giveBackKeys(e); onPress(voice); }}
      >
        <b>{voice.name}{isDefault && <span className="voice-choice-default">default</span>}</b>
        <small>{capital(about)}</small>
      </button>
      {inUse ? (
        <span className="voice-choice-mark" aria-hidden="true"><FaCheck />In use</span>
      ) : current && (
        <button
          type="button"
          className="voice-choice-take"
          aria-label={`Use ${voice.name}`}
          disabled={saving}
          onClick={(e) => {
            // It goes away with the choice: the keyboard's place is the card.
            if (e.detail === 0) playRef.current?.focus({ preventScroll: true });
            onUse(voice.id);
          }}
        >
          Use
        </button>
      )}
      {sounding && <i ref={progressRef} aria-hidden="true" />}
    </li>
  );
}

// Pressed with a mouse or a finger, a button gives the keys back to the page:
// the space bar then plays and pauses, as its label says.
const giveBackKeys = (e) => { if (e.detail > 0) e.currentTarget.blur(); };

/** A button of the player, with its key named beside it where there is a keyboard. */
function Press({ hint, shortcut, children, onClick, className = '', ...rest }) {
  return (
    <button
      type="button"
      className={`voice-choice-button ${className}`}
      aria-keyshortcuts={shortcut || hint || undefined}
      onClick={(e) => {
        giveBackKeys(e);
        onClick(e);
      }}
      {...rest}
    >
      {children}
      {hint && <Key>{hint}</Key>}
    </button>
  );
}

function Key({ children }) {
  return <kbd className="voice-choice-key" aria-hidden="true">{children}</kbd>;
}
