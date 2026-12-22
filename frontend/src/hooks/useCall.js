import { useCallback, useEffect, useRef, useState } from 'react';
import { askForMicrophone } from '../call/microphone';
import { noteExplained, takePress, unlockSound } from '../call/press';
import { serverText, startCall } from '../call/server';
import { createSession } from '../call/session';
import { setRecordingActive } from '../utils/recordingActivity';

export const UNREACHABLE_TEXT = "Loore can't be reached. Check your connection, "
  + 'then start the call again.';

const isIOS = () => /iPad|iPhone|iPod/.test(navigator.userAgent)
  || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

// Whether the person has let this page use the microphone before. False
// where the browser doesn't say.
const isAllowed = async () => {
  try {
    return (await navigator.permissions.query({ name: 'microphone' })).state === 'granted';
  } catch (e) { return false; }
};

// Why there is no microphone, and what to do.
export function microphoneText(error) {
  const name = error && error.name;
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError' || name === 'OverconstrainedError') {
    return 'No microphone was found. Connect one, then start the call again.';
  }
  if (name === 'NotReadableError' || name === 'TrackStartError' || name === 'AbortError') {
    return "Another app is using the microphone. Close it, then start the call again.";
  }
  if (name === 'NotSupportedError') {
    return "This browser can't make calls. Update it, or use a current Chrome, Safari or Firefox.";
  }
  if (/system/i.test((error && error.message) || '')) {
    return "Your computer doesn't let this browser use the microphone. Allow it in the "
      + 'system settings, under privacy and microphone, then start the call again.';
  }
  return isIOS()
    ? "Loore can't hear you: the microphone is blocked for this page. In Safari, tap the "
      + 'button at the left end of the address bar, then Website Settings, and set '
      + 'Microphone to Allow. Then start the call again.'
    : "Loore can't hear you: the microphone is blocked for this page. Press the icon at the "
      + 'left end of the address bar and set the microphone to Allow. Then start the call again.';
}

const BEFORE = {
  phase: 'before', view: null, wave: null, problem: null, over: null,
};

/**
 * A live call (docs/LIVE-CALL.md). *nodeId*: the thread it goes on in.
 *   phase    before | starting | live | ending | over
 *   view     what the engine shows: state, words, loore, note
 *   problem  why it could not start: {message, code}
 *   over     how it ended: {reason, message, node, thread, unsaved, trying};
 *            node: the last one of this call; thread: where to go from here
 * start() has to be called in a press (it unlocks the sound).
 */
export function useCall({ nodeId = null, craftMode = false, onEnded, onEntry } = {}) {
  const [call, setCall] = useState(BEFORE);
  const sessionRef = useRef(null);
  const attemptRef = useRef(0);
  const callbacks = useRef({});
  callbacks.current = { craftMode, onEnded, onEntry };
  const threadRef = useRef(nodeId);
  const leaveTimer = useRef(null);
  const unheardRef = useRef(false); // the last start had no microphone

  const release = useCallback(() => {
    sessionRef.current = null;
    setRecordingActive(threadRef, false);
  }, []);

  const start = useCallback(async (press = null) => {
    if (sessionRef.current) return;
    attemptRef.current += 1;
    const attempt = attemptRef.current;
    const isOff = () => attemptRef.current !== attempt;
    const context = press || unlockSound();
    setCall({ ...BEFORE, phase: 'starting' });
    // Both at once when the microphone is certain. Otherwise first the
    // microphone: every start uses one of the few transcription secrets an
    // account gets in an hour, and four tries with a blocked microphone
    // would lock the person out.
    const microphone = askForMicrophone();
    const server = (unheardRef.current ? microphone : isAllowed().then((yes) => yes || microphone))
      .then(() => startCall(threadRef.current));
    server.catch(() => {}); // it may be refused before it is waited for
    const letGo = () => {
      microphone.then((stream) => stream.getTracks().forEach((t) => t.stop())).catch(() => {});
      if (context) context.close().catch(() => {});
    };
    const refuse = (problem) => {
      letGo();
      if (!isOff()) setCall({ ...BEFORE, problem });
    };
    if (!context) {
      refuse({ message: microphoneText({ name: 'NotSupportedError' }), code: 'microphone' });
      return;
    }
    let stream;
    let started;
    try {
      stream = await microphone;
      unheardRef.current = false;
    } catch (error) {
      unheardRef.current = true;
      refuse({ message: microphoneText(error), code: 'microphone' });
      return;
    }
    try {
      started = await server;
    } catch (error) {
      const code = error && error.response && error.response.data && error.response.data.code;
      refuse({ message: serverText(error) || UNREACHABLE_TEXT, code: code || null });
      return;
    }
    if (isOff()) { letGo(); return; }

    let entryNoted = false;
    const session = createSession({
      context,
      stream,
      started,
      nodeId: threadRef.current,
      craftMode: () => callbacks.current.craftMode,
      onView: (view) => {
        if (sessionRef.current !== session) return;
        if (view.node && view.node !== threadRef.current) {
          threadRef.current = view.node;
          // A reload goes on in the same thread.
          const url = new URL(window.location);
          url.searchParams.set('node', String(view.node));
          window.history.replaceState(window.history.state, '', url);
          if (!entryNoted && callbacks.current.onEntry) callbacks.current.onEntry();
          entryNoted = true;
        }
        setCall((now) => ({
          ...now, view, phase: ['ending', 'ended'].includes(view.state) ? 'ending' : 'live',
        }));
      },
      onOver: (ended) => {
        if (sessionRef.current !== session) return;
        if (ended.node) threadRef.current = ended.node;
        const over = { ...ended, thread: threadRef.current };
        if (over.unsaved !== null && over.trying) {
          setCall({ ...BEFORE, phase: 'over', over });
          return;
        }
        release();
        setCall({ ...BEFORE, phase: 'over', over });
        if (over.unsaved === null && callbacks.current.onEnded) callbacks.current.onEnded(over);
      },
    });
    sessionRef.current = session;
    setRecordingActive(threadRef, true);
    setCall({ ...BEFORE, phase: 'live', wave: session.wave });
    noteExplained();
    try {
      await session.open();
    } catch (error) {
      if (sessionRef.current !== session) return;
      release();
      session.leave();
      setCall({
        ...BEFORE, problem: { message: microphoneText({ name: 'NotSupportedError' }), code: 'microphone' },
      });
    }
  }, [release]);

  const end = useCallback(() => {
    if (sessionRef.current) sessionRef.current.end();
  }, []);

  const mute = useCallback((on) => {
    if (sessionRef.current) sessionRef.current.mute(on);
  }, []);

  // The page closes: words not yet sent go with a beacon.
  useEffect(() => {
    const onHide = () => {
      if (!sessionRef.current) return;
      sessionRef.current.leave({ now: true });
      release();
      // Shown when the browser brings the page back from its memory.
      setCall({
        ...BEFORE, phase: 'over', over: { reason: 'left', thread: threadRef.current, unsaved: null },
      });
    };
    window.addEventListener('pagehide', onHide);
    return () => window.removeEventListener('pagehide', onHide);
  }, [release]);

  // Another page of Loore opens: the call ends. A moment later, because
  // React's strict mode takes a component down and up again at once.
  useEffect(() => {
    clearTimeout(leaveTimer.current);
    return () => {
      leaveTimer.current = setTimeout(() => {
        attemptRef.current += 1;
        if (sessionRef.current) sessionRef.current.leave();
        release();
      }, 0);
    };
  }, [release]);

  return {
    ...call, start, end, mute, takePress,
  };
}
