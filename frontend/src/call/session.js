// One live call: puts the microphone, the transcription, the rules
// (engine.js), Loore's voice and the server together. No React here;
// hooks/useCall starts it and shows what it says.

import { createEngine } from './engine';
import {
  askForMicrophone, isBlocked, listenTo, microphoneText, whenAllowed,
} from './microphone';
import { createPlayer } from './player';
import { closeSound } from './press';
import { createRecordings, sendRecording, transcribeRecording } from './recordings';
import {
  endCall, endCallNow, fetchSound, followReply, freshSecret, mayPass, refusalOf,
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
const END_RETRY_MS = [1000, 3000, 8000, 20000];
// A turn that takes longer than this at the end is said to be not saved yet.
const NOT_YET_SAVED_MS = 2000;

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

/**
 *   context     the audio context the person's press has unlocked
 *   stream      the microphone
 *   started     the server's answer to POST /call/start
 *   craftMode() whether timings are shown in the console
 *   onView(view)  what the page shows (engine.view), when it has changed
 *   onOver({reason, message, node, unsaved, trying})  the call has ended.
 *               *unsaved*: words that are not saved ('' when only their
 *               sound is known), else null; *trying*: it is tried again,
 *               and onOver says when it worked
 */
export function createSession({
  context, stream, started, nodeId = null, craftMode = () => false, onView, onOver,
}) {
  const callId = started.call_id;
  const callKey = `${randomKey()}-`;
  const wave = createWave();
  const recordings = createRecordings();
  const detector = createVoiceDetector();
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
  let wakeLock = null;
  const following = {};
  // The turns the server has not answered yet: what comes of each. And those
  // of which a try has failed.
  const turnsOnTheWay = new Map();
  const inTrouble = new Set();
  let recordingsWaitedFor = 0; // that hold words nothing else has
  // The segments whose words went with the call's end, not with a turn.
  let endTook = [];
  // Which segments an entry's recording in the thread already has.
  const attached = {};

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
    parentId: started.parent_id ?? nodeId,
  });

  const transcriber = createTranscriber({
    secret: started.transcription,
    getSecret: () => freshSecret(callId),
    onWords: (words) => dispatch({ type: 'words', ...words }),
    onOffline: () => dispatch({ type: 'offline' }),
    onOnline: () => dispatch({ type: 'online' }),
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
    if (engine.view().state === 'ending') closeMicrophone();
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
    const { key, pausedAt } = command;
    timing.start(key, pausedAt);
    const turn = {
      call_id: callId,
      key,
      text: command.text,
      parent_id: command.parentId,
      seconds: transcriber.takeSeconds(),
      ...(command.replaces ? { replaces: command.replaces } : {}),
      ...(command.silent ? { silent: true } : {}),
      ...(command.missing ? { recording: true } : {}),
    };
    let answered;
    turnsOnTheWay.set(key, new Promise((resolve) => { answered = resolve; }));
    // Taken now: the call may end meanwhile and let go of the sound.
    const file = command.missing ? recordings.fileOf(command.segments) : null;
    let answer = await sendTurn(turn, {
      onTrouble: () => {
        inTrouble.add(key);
        dispatch({ type: 'trouble', key });
      },
      isTaken: () => command.segments.some((n) => endTook.includes(n)),
      isLast: () => over,
    });
    if (command.missing && !answer.refused) {
      inTrouble.delete(key);
      dispatch({ type: 'taken', key });
      answer = await fromRecording(command, answer, file);
    }
    turnsOnTheWay.delete(key);
    inTrouble.delete(key);
    answered(answer);
    if (answer.refused) {
      dispatch({
        type: 'refused',
        key,
        entryId: answer.entryId,
        ends: answer.ends,
        message: answer.message || (answer.ends ? null : NOT_SENT_TEXT),
      });
      return;
    }
    timing.answered(key, answer.replyId);
    dispatch({ type: 'answered', key, ...answer });
  }

  // The transcription broke down: the words come from the recording.
  async function fromRecording(command, { entryId }, file) {
    recordingsWaitedFor += 1;
    const heard = await transcribeRecording({
      callId, entryId, file, silent: command.silent,
    }, { wantsReply: () => !over });
    recordingsWaitedFor -= 1;
    if (heard.text) attached[entryId] = String(command.segments);
    // After the end of the call there is no reply to wait for.
    if (heard.replyId || (over && heard.text)) {
      return { entryId, replyId: heard.replyId || null, text: heard.text };
    }
    // The entry and its recording are saved; the call goes on.
    return {
      refused: true, entryId, ends: false,
      message: refusalOf(heard.error).message || NOT_UNDERSTOOD_TEXT,
    };
  }

  const keepRecording = ({ entryId, segments }) => {
    if (attached[entryId] !== String(segments)) {
      sendRecording({ callId, entryId, file: recordings.fileOf(segments) });
    }
    recordings.forget(segments);
  };

  const onReply = (event) => {
    if (event.type === 'text') timing.mark('firstText', event.replyId);
    if (event.type === 'part') timing.mark('firstPart', event.replyId);
    dispatch(event.type === 'failed'
      ? { ...event, error: event.error || NO_ANSWER_TEXT } : event);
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
      case 'turn': takeTurn(command); break;
      case 'follow': following[command.replyId] = followReply(command.replyId, onReply); break;
      case 'unfollow': stopFollowing(command.replyId); break;
      case 'load': player.load(command); break;
      case 'begin': player.begin(command.replyId); break;
      case 'quieter': player.quieter(); break;
      case 'hold': player.hold(); break;
      case 'louder': player.louder(); break;
      case 'silence': player.silence(); break;
      case 'stop': stopReply(command.replyId, command.heard); break;
      case 'recording': keepRecording(command); break;
      case 'lessSensitive': detector.lessSensitive(); break;
      case 'asSensitive': detector.asSensitive(); break;
      case 'finish': finish(command); break;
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
    dispatch({ type: 'tick', dip: detector.dip });
  }
  const ticking = setInterval(tick, TICK_MS);

  const quietMicrophone = () => {
    drawVoice(false);
    detector.reset();
    gate.reset();
  };

  const letGo = (from) => from.getTracks().forEach((track) => track.stop());

  // From the press on End nothing more is heard; the last words may still
  // be on their way.
  function closeMicrophone() {
    if (deaf) return;
    deaf = true;
    clearTimeout(microphoneTimer);
    stopWaiting();
    if (microphone) microphone.close();
    letGo(stream);
  }

  const openMicrophone = async (from) => {
    if (deaf) { letGo(from); return; }
    let opened;
    try {
      opened = await listenTo(context, from, {
        onFrame,
        onLost: (reason) => {
          if (over || deaf) return;
          quietMicrophone();
          dispatch({ type: 'microphone', ok: false });
          if (reason === 'ended') openAgain();
        },
        onBack: () => dispatch({ type: 'microphone', ok: true }),
      });
    } catch (error) {
      letGo(from);
      throw error;
    }
    if (deaf) { opened.close(); return; }
    if (microphone) microphone.close();
    microphone = opened;
    microphone.mute(muted);
  };

  // The headset was unplugged, or the browser took the microphone away:
  // the one there is now is asked for until there is one. A browser that
  // refuses it is not asked every few seconds: the page says what to do.
  let blocked = false;
  let stopWaiting = () => {};
  function openAgain() {
    clearTimeout(microphoneTimer);
    stopWaiting();
    if (deaf) return;
    askForMicrophone().then(openMicrophone).then(() => {
      blocked = false;
      if (!deaf) dispatch({ type: 'microphone', ok: true });
    }).catch((error) => {
      if (deaf) return;
      blocked = isBlocked(error);
      if (blocked) {
        stopWaiting = whenAllowed(openAgain);
        dispatch({
          type: 'microphone', ok: false, blocked: microphoneText(error, 'press Try again'),
        });
      } else {
        dispatch({ type: 'microphone', ok: false });
        microphoneTimer = setTimeout(openAgain, MICROPHONE_AGAIN_MS);
      }
    });
  }

  // ── The screen, and the browser's own interruptions ────────────────────

  const keepAwake = async () => {
    try {
      if (!over && navigator.wakeLock && document.visibilityState === 'visible') {
        wakeLock = await navigator.wakeLock.request('screen');
        if (over) wakeLock.release();
      }
    } catch (e) { /* the browser doesn't let it; the call goes on */ }
  };

  const onVisible = () => {
    if (document.visibilityState !== 'visible') return;
    keepAwake();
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
      if (soundGone) dispatch({ type: 'microphone', ok: true });
      soundGone = false;
    } else if (context.state !== 'closed') {
      soundGone = true;
      quietMicrophone();
      dispatch({ type: 'microphone', ok: false });
      context.resume().catch(() => {});
    }
  };

  // ── The end ────────────────────────────────────────────────────────────

  const close = () => {
    clearInterval(ticking);
    clearTimeout(soundTimer);
    document.removeEventListener('visibilitychange', onVisible);
    context.removeEventListener('statechange', onSoundState);
    closeMicrophone();
    transcriber.close();
    Object.keys(following).forEach(stopFollowing);
    if (wakeLock) wakeLock.release().catch(() => {});
    player.close();
    // After the voice has faded out.
    setTimeout(() => closeSound(context), 200);
  };

  let closing = false; // the page goes away: nothing can be waited for
  let unsent = null; // what a closing page still sends after the call's end

  // Words that only this page has, or only a recording: closing the page now
  // would lose them, or most of them. The browser then asks the person.
  const holdsWords = () => unsent !== null || inTrouble.size > 0 || recordingsWaitedFor > 0
    || engine.hasUnheard();
  function askToStay(event) {
    if (!holdsWords()) return;
    event.preventDefault();
    event.returnValue = '';
  }

  const stopListening = () => {
    window.removeEventListener('pagehide', pageCloses);
    window.removeEventListener('beforeunload', askToStay);
  };

  function pageCloses() {
    closing = true;
    if (unsent) endCallNow(unsent());
    dispatch({ type: 'leave' });
  }

  // The last turn may still be on its way. What was said after it belongs
  // under its entry, so its answer is waited for, however long it takes.
  async function lastTurn(command, end, say) {
    const turn = turnsOnTheWay.get(command.after);
    if (!turn) return;
    const { unsaved } = command;
    unsent = () => (inTrouble.has(command.after)
      ? { ...end, text: unsaved, parentId: command.parentId, recording: false } : end);
    const notYet = setTimeout(
      () => say({ unsaved: unsaved || '', trying: true }), NOT_YET_SAVED_MS);
    const { entryId } = await turn;
    clearTimeout(notYet);
    if (entryId) end.parentId = entryId;
    else if (unsaved) Object.assign(end, { text: unsaved, parentId: command.parentId });
  }

  async function finish(command) {
    over = true;
    const file = command.segments.length ? recordings.fileOf(command.segments) : null;
    const recording = command.missing && !!file && !closing;
    const end = {
      callId,
      key: `${callKey}end`,
      text: command.text,
      parentId: command.parentId,
      seconds: transcriber.takeSeconds(),
      recording,
    };
    close();
    if (closing) {
      endTook = command.segments;
      endCallNow(end);
      stopListening();
      return;
    }
    const say = (more) => onOver({
      reason: command.reason, message: command.message, node: engine.view().node,
      unsaved: null, trying: false, ...more,
    });
    await lastTurn(command, end, say);
    const worthIt = !!end.text || recording;
    unsent = worthIt ? () => end : null;
    let entryId = null;
    let unsaved = null;
    for (let i = 0; ; i += 1) {
      try {
        entryId = (await endCall(end)).entry_id || null; // eslint-disable-line no-await-in-loop
        unsaved = null;
        break;
      } catch (error) {
        // Nothing to save: the end itself is not worth waiting for.
        if (!worthIt) break;
        unsaved = end.text || '';
        if (!mayPass(error)) break;
        // Said meanwhile, so that the words can be seen; tried on as long
        // as the page is open.
        say({ unsaved, trying: true });
        await wait(END_RETRY_MS[Math.min(i, END_RETRY_MS.length - 1)]); // eslint-disable-line no-await-in-loop
      }
    }
    unsent = null;
    say({ node: entryId || engine.view().node, unsaved });
    if (entryId && file) {
      const kept = { callId, entryId, file };
      if (recording) {
        recordingsWaitedFor += 1;
        await transcribeRecording(kept, { wantsReply: () => false });
        recordingsWaitedFor -= 1;
      } else sendRecording(kept);
    }
    stopListening();
  }

  return {
    wave,
    async open() {
      context.addEventListener('statechange', onSoundState);
      document.addEventListener('visibilitychange', onVisible);
      window.addEventListener('beforeunload', askToStay);
      keepAwake();
      await openMicrophone(stream);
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
      if (over || muted === on) return;
      muted = on;
      if (microphone) microphone.mute(on);
      quietMicrophone();
      dispatch({ type: on ? 'mute' : 'unmute' });
    },
    end() { dispatch({ type: 'end', reason: 'person' }); },
    // *now*: the page itself closes. Otherwise another page of Loore opens,
    // and the last words are waited for as at the end.
    leave({ now = false } = {}) {
      if (now) pageCloses();
      else {
        window.addEventListener('pagehide', pageCloses);
        dispatch({ type: 'end', reason: 'leave' });
      }
    },
  };
}
