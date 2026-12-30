// One live call: puts the microphone, the transcription, the rules
// (engine.js), Loore's voice and the server together. No React here;
// hooks/useLiveCall starts it and shows what it says.
//
// The Voice page's usual recording runs along (docs/LIVE-CALL.md): the
// microphone is the recording's, and whatever happens to the call, the
// recording has what was said since the last answer.

import isIOS from '../utils/isIOS';
import { RULES, createEngine } from './engine';
import {
  isBlocked, listenTo, microphoneText, whenAllowed,
} from './microphone';
import { createPlayer } from './player';
import { closeSound } from './press';
import { createRecordings, sendRecording, transcribeRecording } from './recordings';
import {
  discardRecording, endCall, endCallNow, fetchSound, followReply, freshSecret, letGo, mayPass, refusalOf,
  sendTurn, stopReply,
} from './server';
import { createTiming } from './timing';
import { createTranscriber } from './transcriber';
import {
  FRAME_MS, createGate, createLevelMeter, createToneMeter, createVoiceDetector,
} from './voice';
import { createWave } from './wave';

// INTRODUCED HEURISTICS.
const TICK_FRAMES = 5; // a tick with every fifth frame: ten a second
const TICK_MS = 250; // and without frames (no microphone), from a timer
const MICROPHONE_AGAIN_MS = 3000;
const SOUND_STARTS_MS = 1000;
const BEHIND_AGAIN_MS = 500;
const END_RETRY_MS = [1000, 3000, 8000, 20000];
// So long the end waits for the recording's last sound to arrive, and for the
// answered part to be let go of.
const SAVED_WITHIN_MS = 5000;
const LET_GO_WITHIN_MS = 2000;
// And a Stop with nothing unanswered for the answer that it has interrupted.
const STOPPED_WITHIN_MS = 1000;

export const NO_ANSWER_TEXT = "Loore couldn't answer. What you said is saved. "
  + 'Say something to try again.';
export const NOT_SENT_TEXT = "Loore can't be reached. What you said is kept "
  + 'and goes with your next words.';
export const NOT_UNDERSTOOD_TEXT = "Loore couldn't make out what you said. Say it once more.";

const randomKey = () => {
  const bytes = new Uint8Array(9);
  window.crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
};

const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const within = (promise, ms) => Promise.race([promise, wait(ms)]);

/**
 *   context     the audio context the person's press has unlocked
 *   recorder    the recording that runs along (useStreamingTranscription's
 *               *along*); the microphone is its stream
 *   starting    the promise of the server's answer to POST /call/start. What
 *               is said until then is kept and goes out with it
 *   nodeId      the node the first entry comes under, or null
 *   entry       'glean' when a new thread is started from the Glean card
 *   craftMode() whether timings are shown in the console
 *   onView(view)  what the page shows (engine.view), when it has changed
 *   onOver(how) the call is over. how.reason:
 *               answered {replyId, entryId}   the answer to Stop, to be
 *                   followed as the one after a recording; with *closing* it
 *                   is Loore's closing turn (engine.js)
 *               refused {message, code, entryId}   there is none
 *               recording {why, gaveWay}   the recording goes on alone;
 *                   *finalize*: Stop was pressed, and it has the words
 *               stopped, quiet, close   nothing is unanswered
 *               and node, the newest one of this call or null
 *   onLeft()    something said is only in the recording (the call was
 *               refused or closed in the middle of it): it can be offered
 */
export function createSession({
  context, recorder, starting, nodeId = null, entry = null, craftMode = () => false,
  onView, onOver, onLeft = () => {},
}) {
  const recording = recorder.session();
  let callId = null;
  const callKey = `${randomKey()}-`;
  const wave = createWave();
  const recordings = createRecordings();
  const detector = createVoiceDetector();
  // A browser can't say where its sound comes out. On an iPhone or iPad it is
  // most likely the loudspeaker, which leaks from the first sentence on; with a
  // headset that is soon forgotten. On a computer nothing came back.
  detector.leaks(isIOS);
  const gate = createGate();
  const meter = createLevelMeter();
  const toneOf = createToneMeter();
  const timing = createTiming({ showInConsole: craftMode });

  let over = false;
  let deaf = false; // the call ends: nothing more is heard
  let muted = false;
  let segment = 1; // the one sound goes to now
  let microphone = null;
  let microphoneTimer = null;
  let frames = 0;
  let isDrawn = false; // the person's voice, on the line
  let shown = '';
  const following = {};
  // Which segments an entry's recording in the thread already has.
  const attached = {};
  // Whether an entry's own recording is saved: {entryId: promise}.
  const saved = {};
  // Where the running recording is cut: the number of the chunk that began in
  // the pause after which the last turn was sent. All that is said later may
  // not be in its entry. And the cuts the server was told of, or not yet.
  let sinceTurn = Promise.resolve(0);
  let lettingGo = Promise.resolve();
  let finalKey = null; // of the turn that Stop sent
  let interrupting = Promise.resolve(); // the server learns where Loore was

  const queue = [];
  let working = false;

  const player = createPlayer({
    context,
    fetchSound,
    onSounding: (replyId) => {
      timing.mark('firstSound', replyId);
      dispatch({ type: 'sounding', replyId });
    },
    onHeard: (replyId, index) => dispatch({ type: 'heard', replyId, index }),
  });
  wave.listenTo(player.analyser);

  const engine = createEngine({
    clock: () => Date.now(),
    position: () => player.position(),
    keyPrefix: callKey,
    parentId: nodeId,
  });

  const goOnAlone = (why, atOnce = false) => dispatch({ type: 'plain', why, atOnce });

  // Whether the engine was told that there is no transcription (yet).
  let isOffline = false;
  const start = starting.then((started) => {
    callId = started.call_id;
    // From now on it is a connection like any other that is not there.
    if (isOffline && !over) dispatch({ type: 'offline' });
    return started;
  });
  // Without an answer the connection was too slow, or gone.
  start.catch((error) => goOnAlone(error && error.response ? 'refused' : 'slow', true));

  // Without a secret there is no live transcription, now or in a minute.
  const isRefused = (error) => !mayPass(error)
    || (error.response && error.response.status === 429);
  let isFirst = true;
  const getSecret = async () => {
    const started = await start;
    if (isFirst && started.transcription) {
      isFirst = false;
      return started.transcription;
    }
    return freshSecret(callId).catch((error) => {
      if (isRefused(error)) goOnAlone('lost');
      throw error;
    });
  };

  const transcriber = createTranscriber({
    ready: start,
    getSecret,
    onWords: (words) => dispatch({ type: 'words', ...words }),
    onOffline: () => {
      isOffline = true;
      dispatch({ type: 'offline' });
    },
    onOnline: () => {
      if (!isOffline) return;
      isOffline = false;
      dispatch({ type: 'online' });
    },
  });

  // Events that come while commands are carried out wait their turn.
  function dispatch(event) {
    queue.push(event);
    if (working) return;
    working = true;
    try {
      while (queue.length) engine.handle(queue.shift()).forEach(carryOut);
    } finally {
      working = false;
    }
    if (engine.view().state === 'ending') stopHearing();
    show();
  }

  function show() {
    const view = engine.view();
    const next = JSON.stringify(view);
    if (next === shown) return;
    shown = next;
    onView(view);
  }

  // ── The turn ───────────────────────────────────────────────────────────

  async function takeTurn(command) {
    const { key, pausedAt, final } = command;
    if (final) finalKey = key;
    timing.start(key, pausedAt);
    // Taken now: the call may end meanwhile and let go of the sound.
    const sound = command.missing ? recordings.soundOf(command.segments) : null;
    const seconds = transcriber.takeSeconds();
    try { await start; } catch (error) { return; } // the recording goes on
    // Loore's closing turn reads how far its last answer was heard. Words are
    // sent at once: the page may close.
    if (final && !command.text) await within(interrupting, STOPPED_WITHIN_MS);
    let answer = await sendTurn({
      call_id: callId,
      key,
      text: command.text,
      parent_id: command.parentId,
      seconds,
      session: recording,
      ...(command.replaces ? { replaces: command.replaces } : {}),
      ...(command.silent ? { silent: true } : {}),
      ...(command.missing ? { recording: true } : {}),
      ...(entry && !command.parentId ? { entry } : {}),
      ...(final ? { final: true } : {}),
      ...(command.promised ? { promised: true } : {}),
      ...(command.after ? { after: command.after } : {}),
    }, {
      onTrouble: () => dispatch({ type: 'trouble', key }),
      // Its words went with Stop's turn, or are the recording's now.
      isTaken: () => over || (finalKey !== null && finalKey !== key),
    });
    if (command.missing && !answer.refused) {
      dispatch({ type: 'taken', key });
      answer = await fromRecording(command, answer, sound);
    }
    if (answer.refused) {
      dispatch({
        type: 'refused',
        key,
        entryId: answer.entryId,
        ends: answer.ends,
        code: answer.code,
        message: answer.message || (answer.ends ? null : NOT_SENT_TEXT),
      });
      return;
    }
    timing.answered(key, answer.replyId);
    dispatch({ type: 'answered', key, ...answer });
  }

  // The transcription broke down: the words come from the recording.
  async function fromRecording(command, { entryId }, sound) {
    const heard = await transcribeRecording({
      callId, entryId, sound, silent: command.silent,
    }, { wantsReply: () => !over, isSlow: isBehind() });
    if (heard.text) attached[entryId] = String(command.segments);
    if (heard.replyId) {
      return {
        entryId, replyId: heard.replyId, text: heard.text, then: heard.then,
      };
    }
    // The entry and its recording are saved; the call goes on.
    return {
      refused: true, entryId, ends: false,
      message: refusalOf(heard.error).message || NOT_UNDERSTOOD_TEXT,
    };
  }

  // An entry's own recording is not needed before the live sound is through:
  // on a slow line it would hold up the words.
  const isBehind = () => !over && transcriber.behind() > RULES.BEHIND_MS;
  const isThrough = async () => {
    const isSlow = isBehind();
    while (isBehind()) await wait(BEHIND_AGAIN_MS); // eslint-disable-line no-await-in-loop
    return isSlow;
  };

  const keepRecording = ({ entryId, segments }) => {
    saved[entryId] = attached[entryId] === String(segments) ? Promise.resolve(true)
      : sendRecording({ callId, entryId, sound: recordings.soundOf(segments) }, { isThrough });
    recordings.forget(segments);
  };

  // An entry was answered, and what comes now is the next one's. Once its
  // own recording is saved, the running one holds nothing of it any more.
  // At an end with nothing unanswered the server drops all of it (/end).
  let nothingLeft = false;
  let held = null; // the newest answered part that it still has
  const passed = ({ entryId, parentId, clean }) => {
    const cut = clean ? recorder.next() : sinceTurn;
    let asking = null;
    const part = {
      letGo: () => {
        asking = asking || cut.then((before) => letGo({
          callId, session: recording, before, entryId, parentId,
        })).finally(() => { asking = null; });
        return asking;
      },
    };
    held = part;
    lettingGo = Promise.all([saved[entryId], lettingGo]).then(async ([isSaved]) => {
      if (!isSaved || nothingLeft) return;
      if (await part.letGo() && held === part) held = null;
    });
  };

  const onReply = ({ at_stop: atStop, until_stop: untilStop, ...event }) => {
    if (event.type === 'text') timing.mark('firstText', event.replyId);
    if (event.type === 'part') timing.mark('firstPart', event.replyId);
    dispatch({
      ...event,
      ...(event.type === 'failed' ? { error: event.error || NO_ANSWER_TEXT } : {}),
      ...(atStop ? { atStop } : {}),
      ...(untilStop ? { untilStop } : {}),
    });
  };

  const stopFollowing = (replyId) => {
    if (following[replyId]) following[replyId]();
    delete following[replyId];
  };

  function carryOut(command) {
    switch (command.type) {
      case 'again': {
        const sound = recordings.endOf(command.segments, command.seconds);
        if (sound) transcriber.again(command.segment, sound);
        break;
      }
      case 'commit':
        gate.close();
        segment = command.segment + 1;
        transcriber.commit(command.segment);
        break;
      case 'turn':
        if (!command.final) sinceTurn = recorder.next();
        takeTurn(command);
        break;
      case 'follow': following[command.replyId] = followReply(command.replyId, onReply); break;
      case 'unfollow': stopFollowing(command.replyId); break;
      case 'load': player.load(command); break;
      case 'begin': player.begin(command.replyId); break;
      case 'quieter': player.quieter(); break;
      case 'hold': player.hold(); break;
      case 'louder': player.louder(); break;
      case 'silence': player.silence(); break;
      case 'stop':
        interrupting = stopReply(command.replyId, command.heard, command.ended);
        break;
      case 'deaf': stopHearing(); break;
      case 'recording': keepRecording(command); break;
      case 'passed': passed(command); break;
      case 'lessSensitive': detector.lessSensitive(); break;
      // asSensitive: the detector forgets the leak by itself.
      case 'finish': finish(command); break;
      case 'over': handOver(command); break;
      default:
    }
  }

  // ── The microphone ─────────────────────────────────────────────────────

  // On the line, too, a key that is pressed while Loore speaks is no voice.
  const drawVoice = (on, change = null) => {
    if (on === isDrawn) return;
    isDrawn = on;
    wave.voice(on, change ? (change.from || change.since) + 40 : 0);
  };

  const onFrame = (samples) => {
    if (over || deaf) return;
    frames += 1;
    if (!muted) {
      const isLoore = player.isSounding();
      detector.loore(isLoore);
      const change = detector.push(meter(samples), toneOf(samples));
      drawVoice(detector.voice && (detector.sure || !isLoore), change);
      if (change) {
        dispatch(change.voice
          ? { type: 'sound', since: change.since, sure: change.sure }
          : { type: 'silence', since: change.since });
      }
      if (over) return;
      gate.push(samples, detector.voice, change?.from || 0).forEach((frame) => {
        transcriber.append(frame);
        recordings.append(segment, frame);
      });
    }
    wave.frame(samples, FRAME_MS);
    if (frames % TICK_FRAMES === 0) tick();
  };

  function tick() {
    if (over) return;
    transcriber.tick();
    const behind = Math.round(transcriber.behind());
    dispatch({ type: 'tick', dip: detector.dip, ...(behind ? { behind } : {}) });
  }
  const ticking = setInterval(tick, TICK_MS);

  // Stop: the recording ends with the listening.
  let stopped = Promise.resolve();
  function stopHearing() {
    if (deaf) return;
    closeMicrophone();
    stopped = Promise.resolve(recorder.stop());
  }

  const quietMicrophone = () => {
    drawVoice(false);
    detector.reset();
    gate.reset();
  };

  let microphoneIsGone = false;
  const loseMicrophone = (data = {}) => {
    microphoneIsGone = true;
    quietMicrophone();
    dispatch({ type: 'microphone', ok: false, ...data });
  };
  const haveMicrophone = () => {
    microphoneIsGone = false;
    dispatch({ type: 'microphone', ok: true });
  };

  // From the press on Stop nothing more is heard; the last words may still
  // be on their way.
  function closeMicrophone() {
    if (deaf) return;
    deaf = true;
    clearTimeout(microphoneTimer);
    stopWaiting();
    if (microphone) microphone.close();
  }

  const openMicrophone = async (stream) => {
    if (deaf) return;
    const opened = await listenTo(context, stream, {
      onFrame,
      onLost: (reason) => {
        if (over || deaf) return;
        loseMicrophone();
        if (isHidden()) goOnAlone('hidden', true);
        else if (reason === 'ended') openAgain();
      },
      onBack: () => openAgain(),
    });
    if (deaf) { opened.close(); return; }
    if (microphone) microphone.close();
    microphone = opened;
  };

  // The headset was unplugged, or the browser took the microphone away: the
  // recording asks for the one there is now until there is one, and goes on
  // with it. A browser that refuses it is not asked every few seconds: the
  // page says what to do.
  let blocked = false;
  let stopWaiting = () => {};
  function openAgain() {
    clearTimeout(microphoneTimer);
    stopWaiting();
    if (deaf) return;
    recorder.again().then(openMicrophone).then(() => {
      blocked = false;
      if (!deaf) haveMicrophone();
    }).catch((error) => {
      if (deaf) return;
      blocked = isBlocked(error);
      if (blocked) {
        stopWaiting = whenAllowed(openAgain);
        loseMicrophone({ blocked: microphoneText(error, 'press Try again') });
      } else {
        loseMicrophone();
        microphoneTimer = setTimeout(openAgain, MICROPHONE_AGAIN_MS);
      }
    });
  }

  // The browser's recorder gave up (useStreamingMediaRecorder): the recording
  // goes on with a new stream, or it needs one.
  const onStream = (stream) => {
    if (over || deaf) return;
    if (stream) {
      openMicrophone(stream).then(() => {
        if (!deaf && microphoneIsGone) haveMicrophone();
      }).catch(() => { loseMicrophone(); openAgain(); });
    } else {
      loseMicrophone();
      openAgain();
    }
  };

  // ── The browser's own interruptions ────────────────────────────────────

  // Nothing is heard in the background any more (a locked phone): what a
  // page can still do there, the usual recording does.
  const isHidden = () => document.visibilityState === 'hidden';
  const onVisibility = () => {
    if (isHidden()) {
      if (microphoneIsGone || soundGone) goOnAlone('hidden', true);
      return;
    }
    if (context.state !== 'running') context.resume().catch(() => {});
    // A page in the background is refused it, too.
    if (blocked) openAgain();
  };

  // A phone call or another app has the sound: nothing is heard here until
  // it is over.
  let soundGone = false;
  let soundTimer = null;
  const onSoundState = () => {
    if (over) return;
    if (context.state === 'running') {
      if (soundGone && !microphoneIsGone) dispatch({ type: 'microphone', ok: true });
      soundGone = false;
    } else if (context.state !== 'closed') {
      soundGone = true;
      quietMicrophone();
      dispatch({ type: 'microphone', ok: false });
      if (isHidden()) goOnAlone('hidden', true);
      else context.resume().catch(() => {});
    }
  };

  // ── The end ────────────────────────────────────────────────────────────

  const close = () => {
    clearInterval(ticking);
    clearTimeout(soundTimer);
    document.removeEventListener('visibilitychange', onVisibility);
    context.removeEventListener('statechange', onSoundState);
    closeMicrophone();
    transcriber.close();
    Object.keys(following).forEach(stopFollowing);
    player.close();
    // After the voice has faded out.
    setTimeout(() => closeSound(context), 200);
  };

  // Stop was answered, or the recording goes on without the call.
  async function handOver({ type, ...how }) {
    over = true;
    const { node } = engine.view();
    close();
    if (how.reason === 'leave') return;
    // The recording finds only what was not answered. The own recording of the
    // last answered entry may still be on its way (it is sent on): its words
    // are in the thread, and would be there twice. Not from a page that is
    // hidden: it may never send it.
    const isAlone = how.reason === 'recording' && how.why !== 'hidden';
    const last = held && isAlone ? held.letGo() : lettingGo;
    if (how.why === 'finalize') {
      await within(Promise.all([stopped, last]), LET_GO_WITHIN_MS);
    }
    onOver({ ...how, node });
  }

  async function finish(command) {
    over = true;
    const { reason, message, code } = command;
    const holdsWords = !!command.text || command.missing || command.unheard;
    const end = () => ({
      callId,
      key: `${callKey}end`,
      text: command.text,
      parentId: command.parentId,
      seconds: transcriber.takeSeconds(),
      recording: command.missing,
      unheard: command.unheard,
      session: recording,
    });
    const { node } = engine.view();
    close();
    if (reason === 'leave') {
      if (callId) endCallNow(end());
      return;
    }
    nothingLeft = !holdsWords;
    const last = end();
    // The last sound of it goes out first: onOver ends the recording.
    if (holdsWords) await within(stopped.then(() => recorder.saved()), SAVED_WITHIN_MS);
    onOver({
      reason, message, code, node,
    });
    if (await isEnded(last) || holdsWords) return;
    // No call to end: what was recorded holds no word.
    discardRecording(recording);
  }

  async function isEnded(end) {
    try { await start; } catch (error) { return false; }
    const last = { ...end, callId };
    for (let i = 0; i <= END_RETRY_MS.length; i += 1) {
      try {
        const answer = await endCall(last); // eslint-disable-line no-await-in-loop
        if (answer.recording) onLeft();
        return true;
      } catch (error) {
        if (!mayPass(error)) return false;
        await wait(END_RETRY_MS[Math.min(i, END_RETRY_MS.length - 1)]); // eslint-disable-line no-await-in-loop
      }
    }
    return false;
  }

  return {
    wave,
    async open() {
      context.addEventListener('statechange', onSoundState);
      document.addEventListener('visibilitychange', onVisibility);
      if (recorder.listen) recorder.listen(onStream);
      try {
        await openMicrophone(recorder.stream());
      } catch (error) {
        goOnAlone('refused', true);
        return;
      }
      // The server has not answered yet: what is said is kept until then.
      if (callId === null && !over) {
        isOffline = true;
        dispatch({ type: 'offline', starting: true });
      }
      // Not started by the press, or interrupted before anybody listened
      // for it: no event comes of that, and nothing would be heard.
      soundTimer = setTimeout(() => {
        if (context.state !== 'running') onSoundState();
      }, SOUND_STARTS_MS);
      show();
    },
    // The person has allowed the microphone.
    askAgain: openAgain,
    mute(on) {
      recorder.mute(on);
      if (over || muted === on) return;
      muted = on;
      quietMicrophone();
      dispatch({ type: on ? 'mute' : 'unmute' });
    },
    stop() { dispatch({ type: 'stop' }); },
    // The page closes, or another page of Loore opens.
    leave() { dispatch({ type: 'leave' }); },
  };
}
