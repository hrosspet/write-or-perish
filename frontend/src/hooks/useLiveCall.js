import { useCallback, useEffect, useRef, useState } from 'react';
import { SOUND, canListen } from '../call/microphone';
import { closeSound, unlockSound } from '../call/press';
import { startCall } from '../call/server';
import { createSession } from '../call/session';

// INTRODUCED HEURISTIC: a server that takes longer to answer the start has
// not started the call. The recording has gone on from the press on.
const START_MS = 5000;

const OFF = {
  phase: null, view: null, wave: null, alone: null,
};

const tooLate = (ms) => new Promise((_, reject) => {
  setTimeout(() => reject(new Error('The call did not start in time')), ms);
});

/**
 * The live conversation of a recording on the Voice page (docs/LIVE-CALL.md).
 * The recording starts as it always did; the call listens to its microphone
 * (*recorder*: useStreamingTranscription's *along*).
 *   phase   null | starting | live | stopping
 *   view    what the engine shows: state, words, loore, note
 *   wave    the sound of whoever speaks, for the line (call/CallLine)
 *   alone   why the recording goes on without the call, or null: refused
 *           (it did not start), until-stop (the person asked Loore only to
 *           listen), limit, lost, hidden
 *   muted
 * In the press on Record: press(nodeId) unlocks the sound and asks the
 * server. Once it records: open({nodeId, entry}).
 *   onNode(node)  the newest node of the thread has changed
 *   onOver(how)   the call is over (call/session.js)
 *   onChanges(node, callId)  what its answers change may be something else
 *                 now (hooks/useCallChanges)
 *   onLeft()      something said is only in the recording: it can be offered
 *   onGone()      the browser brought back a page whose call had ended
 */
export function useLiveCall({
  recorder, craftMode = false, onNode, onOver, onLeft, onGone, onChanges,
}) {
  const [call, setCall] = useState(OFF);
  const [muted, setMuted] = useState(false);
  const callbacks = useRef({});
  callbacks.current = {
    craftMode, onNode, onOver, onLeft, onGone, onChanges,
  };
  const pressRef = useRef(null); // {context, starting}, until it records
  const sessionRef = useRef(null);
  const goneRef = useRef(false);

  const press = useCallback((nodeId) => {
    setMuted(false);
    const context = canListen() ? unlockSound() : null;
    if (!context) {
      setCall({ ...OFF, alone: 'refused' });
      return null;
    }
    const starting = Promise.race([startCall(nodeId), tooLate(START_MS)]);
    starting.catch(() => {}); // it may be refused before it is waited for
    pressRef.current = { context, starting };
    setCall({ ...OFF, phase: 'starting' });
    return SOUND;
  }, []);

  const open = useCallback(({ nodeId, entry }) => {
    const pressed = pressRef.current;
    pressRef.current = null;
    if (!pressed) return;
    let node = nodeId;
    let started = false;
    const session = createSession({
      ...pressed,
      recorder,
      nodeId,
      entry,
      craftMode: () => callbacks.current.craftMode,
      onView: (view) => {
        if (sessionRef.current !== session) return;
        if (view.node && view.node !== node) {
          node = view.node;
          callbacks.current.onNode(node);
        }
        const phase = started ? 'live' : 'starting';
        setCall({
          ...OFF, wave: session.wave, view, phase: view.state === 'ending' ? 'stopping' : phase,
        });
      },
      onOver: (how) => {
        if (sessionRef.current !== session) return;
        sessionRef.current = null;
        const isAlone = how.reason === 'recording' && how.why !== 'finalize';
        setCall(isAlone ? { ...OFF, alone: how.why } : OFF);
        callbacks.current.onOver(how);
      },
      onLeft: () => callbacks.current.onLeft(),
      onChanges: (...at) => { if (callbacks.current.onChanges) callbacks.current.onChanges(...at); },
    });
    sessionRef.current = session;
    pressed.starting.then(() => {
      started = true;
      setCall((now) => (now.phase === 'starting' ? { ...now, phase: 'live' } : now));
    }, () => {});
    session.open();
  }, [recorder]);

  // Nothing is live any more, and nothing records: also when the recording
  // could not start.
  const reset = useCallback(() => {
    if (pressRef.current) closeSound(pressRef.current.context);
    pressRef.current = null;
    const session = sessionRef.current;
    sessionRef.current = null;
    if (session) session.leave();
    setCall(OFF);
  }, []);

  // Whether the call takes this Stop. If not, it is the recording's.
  const stop = useCallback(() => {
    if (sessionRef.current) {
      sessionRef.current.stop();
      return true;
    }
    if (pressRef.current) reset();
    return false;
  }, [reset]);

  const mute = useCallback((on) => {
    setMuted(on);
    if (sessionRef.current) sessionRef.current.mute(on);
    else recorder.mute(on);
  }, [recorder]);

  // The microphone was blocked during the call, and is allowed again.
  const askAgain = useCallback(() => {
    if (sessionRef.current) sessionRef.current.askAgain();
  }, []);

  // The page closes: words not yet sent go with a beacon. Should the browser
  // bring the page back from its memory, that call is over.
  useEffect(() => {
    const onHide = () => {
      if (!sessionRef.current) return;
      goneRef.current = true;
      reset();
    };
    const onShow = () => {
      if (!goneRef.current) return;
      goneRef.current = false;
      callbacks.current.onGone();
    };
    window.addEventListener('pagehide', onHide);
    window.addEventListener('pageshow', onShow);
    return () => {
      window.removeEventListener('pagehide', onHide);
      window.removeEventListener('pageshow', onShow);
    };
  }, [reset]);

  // Another page of Loore opens.
  useEffect(() => reset, [reset]);

  // The screen stays on while a conversation is held or listened to.
  const isOn = call.phase !== null || call.alone !== null;
  useEffect(() => {
    if (!isOn || !navigator.wakeLock) return undefined;
    let lock = null;
    let over = false;
    const keepAwake = async () => {
      if (document.visibilityState !== 'visible') return;
      try {
        lock = await navigator.wakeLock.request('screen');
        if (over) lock.release();
      } catch (e) { /* the browser doesn't let it */ }
    };
    keepAwake();
    document.addEventListener('visibilitychange', keepAwake);
    return () => {
      over = true;
      document.removeEventListener('visibilitychange', keepAwake);
      if (lock) lock.release().catch(() => {});
    };
  }, [isOn]);

  return {
    ...call, muted, press, open, stop, reset, mute, askAgain,
  };
}
