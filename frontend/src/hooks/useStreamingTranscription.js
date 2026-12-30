import { useState, useCallback, useRef, useEffect } from 'react';
import { useStreamingMediaRecorder } from './useStreamingMediaRecorder';
import { useDraftTranscriptionSSE } from './useSSE';
import { useToast } from '../contexts/ToastContext';
import { useUser } from '../contexts/UserContext';
import api from '../api';
import { isSpendCapError, spendCapToastMessage } from '../utils/spendCap';
import { isSubscriptionRequiredError } from '../utils/subscription';
import { isAiUsageRefusedError, aiUsageRefusalScope } from '../utils/aiUsage';
import { isThreadTooLong } from '../utils/threadLength';
import { isApprovalPendingError } from '../utils/toolApprovals';
import {
  continueRefusalMessage, isNotReached, LONGEST_RECORDING_MESSAGE, startFailureMessage,
  untranscribedMessage,
} from '../utils/recordingLimits';
import { onPageReturn } from '../utils/pageReturn';
import { playErrorSound, playInterruptionAlert } from '../utils/errorSound';
import { RECORDING_DEVICE_KEY } from '../utils/recordingDevice';
import { NO_ANSWER, REFUSED, SIGNED_OUT } from '../utils/recordingPiece';
import { createSender, unsentMessage } from '../utils/recordingSender';
import { setRecordingActive } from '../utils/recordingActivity';
import { AUDIO_ARRIVED, forgetRecording } from '../utils/unsentAudio';

// #245: why a recording is held paused although nobody pressed Pause. The
// toast stays until the recording goes on, so somebody who looks at the
// phone 20 minutes later still sees why.
const INTERRUPTION_MESSAGES = {
  microphone: 'Recording paused — another app took the microphone (phone call?). '
    + 'Everything up to the interruption is saved. Press Resume to continue.',
  recorder: 'Recording paused — the browser stopped recording. '
    + 'Everything up to that moment is saved. Press Resume to continue.',
};
// On the screen, for as long as it is held.
const INTERRUPTION_LINES = {
  recorder: 'Recording paused — the browser stopped recording. '
    + 'Everything up to that moment is saved.',
};
const RESUME_REFUSED_MESSAGE =
  'The microphone could not be opened. The recording is still paused.';
const LASTING_MS = 24 * 60 * 60 * 1000;

// What a failed recorder cost before a fresh one went on.
const gapMessage = (seconds) => 'The recording stopped for about '
  + `${seconds < 90 ? `${seconds} seconds` : `${Math.round(seconds / 60)} minutes`}`
  + ' and goes on now. What you said in that time was not recorded.';

const NO_TEXT_MESSAGE =
  'Part of this recording could not be turned into text. Its audio is saved.';

// #320: shown when the session this tab records was ended somewhere else
// (another tab recovered or discarded it). Nothing more can go into it.
const SESSION_ENDED_MESSAGE =
  'This recording was ended from another tab or window, so recording stopped here.';

// #388: shown when another tab or device continued the session this tab
// records ("Continue recording"). What this tab still sends stays part of it
// (A.247).
const TAKEN_OVER_MESSAGE =
  'This recording was continued in another tab or on another device, so '
  + 'recording stopped here. What you said here is part of it.';

// After Stop: the server could not finish the recording and offers it as an
// interrupted one (backend/utils/recording_finish.py), or it is finished and
// this page did not hear how (its stream was cut at that moment).
const GIVEN_BACK_MESSAGE =
  "Loore couldn't finish your recording. What you said is kept: open Voice to continue or discard it.";
const FINISHED_MESSAGE = 'This recording is finished. What you said is in your Log.';
// A live conversation's recording that is in the thread, without a reply.
const SAVED_WITHOUT_REPLY_TEXT = "What you said is saved, but Loore didn't answer it.";

// INTRODUCED HEURISTIC: the text of a recording comes within seconds after
// Loore has all of it. Not there after a minute, that is said.
const TEXT_LATE_MS = 60 * 1000;
const TEXT_LATE_MESSAGE = 'The text of your recording is taking longer than usual. '
  + "What you said is saved, and Loore keeps trying. You don't have to wait here.";

// #388: why "Continue recording" could not claim the session.
const CLAIM_ENDED_MESSAGE = "This recording has already ended, so it can't be continued.";
const CLAIM_REFUSED_MESSAGES = {
  session_live: 'This recording is still in progress in another tab or on another device.',
  session_not_active: CLAIM_ENDED_MESSAGE,
  session_not_found: CLAIM_ENDED_MESSAGE,
};
const CLAIM_FAILED_MESSAGE = 'The recording could not be continued. Please try again.';
// The recorder already runs while the claim is out, and what it hears is lost
// when the claim fails: that is told after this time at the latest.
const CLAIM_TIMEOUT_MS = 15000;

/**
 * Make this page the writer of an interrupted session before it continues
 * recording it (#388), so the device that recorded it before stops.
 * *takeOver*: also when that device still holds it. Resolves to the chunk
 * index to continue from; rejects with a fatal, user-facing error when the
 * session cannot be continued.
 */
async function claimSession(sessionId, listedChunkCount, takeOver) {
  try {
    const res = await api.post(`/drafts/streaming/${sessionId}/claim`, {
      device_key: RECORDING_DEVICE_KEY,
      ...(takeOver ? { take_over: true } : {}),
    }, { timeout: CLAIM_TIMEOUT_MS });
    const next = res.data?.next_chunk_index;
    return Number.isInteger(next) ? next : (listedChunkCount || 0);
  } catch (err) {
    const code = err.response?.data?.code;
    console.warn('[StreamingTranscription] Claim refused:', code || err.message);
    // Continuing a recording that had stopped is checked as a start is
    // (utils/recordingLimits): the server's words say why.
    const refused = new Error(CLAIM_REFUSED_MESSAGES[code]
      || continueRefusalMessage(err) || CLAIM_FAILED_MESSAGE);
    refused.fatal = true;
    throw refused;
  }
}

// Whether a live conversation ended the recording with Stop's answer, though
// the answer never came here: a finalize then finds the recording completed
// (400), or no row any more (404), whose status names where it is.
const isAnswered = async (session, status) => {
  if (status === 400) return true;
  if (status !== 404) return false;
  try {
    await api.get(`/drafts/streaming/${session}/status`);
    return true;
  } catch (err) {
    const saved = err.response?.data;
    return !!(saved && (saved.llm_node_id || saved.user_node_id || saved.closing));
  }
};

/**
 * useStreamingTranscription - Complete streaming transcription workflow (Draft-based).
 *
 * This hook orchestrates the entire streaming transcription process using drafts:
 * 1. Initialize a streaming session (creates a Draft, NOT a node)
 * 2. Start recording with chunked output
 * 3. Send chunks as they're captured (utils/recordingSender: each until the
 *    server has confirmed it, kept in the browser until then)
 * 4. Receive transcription results via SSE (text appears in draft in real-time)
 * 5. Finalize when recording stops (transcript stays in draft)
 * 6. User can then edit the draft and save it as a node when ready
 *
 * No node is created until the user explicitly saves the draft.
 *
 * @param {Object} options
 * @param {number} options.parentId - Parent node ID (optional)
 * @param {string} options.privacyLevel - Privacy level for the eventual node
 * @param {string} options.aiUsage - AI usage setting for the eventual node
 * @param {number} options.chunkIntervalMs - Chunk interval (default: 5 minutes)
 * @param {Function} options.onTranscriptUpdate - Called with updated transcript text
 * @param {Function} options.onComplete - Called when transcription is complete
 * @param {Function} options.onError - Called when a recording could not start
 *   (`startup`) or has ended here without its transcript (`fatal`)
 * @param {Function} options.onLimitReached - Called once when the server
 *   takes no more of the recording (past what one recording may hold,
 *   utils/recordingLimits): the caller stops as on Stop, and the recording
 *   is finalized with the chunks the server took. The server's words are
 *   shown here.
 */
export function useStreamingTranscription(options = {}) {
  const {
    parentId = null,
    privacyLevel = 'private',
    aiUsage = 'none',
    chunkIntervalMs = 15 * 1000, // 15 seconds — frequent uploads for safety
    label = null, // e.g. "Reflect", "Orient" — used as title instead of "Voice note"
    onTranscriptUpdate = null,
    onComplete = null,
    onError = null,
    onLimitReached = null,
  } = options;
  const onLimitReachedRef = useRef(onLimitReached);
  onLimitReachedRef.current = onLimitReached;

  // State
  const [sessionState, setSessionState] = useState('idle'); // idle, initializing, recording, finalizing, complete, error
  // A session counts as a recording in progress until its transcript is in
  // (utils/recordingActivity): the app does not leave for the subscribe
  // page meanwhile (#438), so its last chunks and its finalize go out. Not
  // while initializing: a refused start must show that page at once.
  const sessionActivityRef = useRef(null);
  if (sessionActivityRef.current === null) sessionActivityRef.current = {};
  useEffect(() => {
    setRecordingActive(sessionActivityRef.current,
      sessionState === 'recording' || sessionState === 'finalizing');
  }, [sessionState]);
  useEffect(() => {
    const id = sessionActivityRef.current;
    return () => setRecordingActive(id, false);
  }, []);
  const [draftId, setDraftId] = useState(null);
  const [sessionId, setSessionId] = useState(null);
  const [transcript, setTranscript] = useState('');
  const [errorMessage, setErrorMessage] = useState(null);
  // Audio that has not reached Loore, as recordingSender describes it (null:
  // nothing to say). The screen shows it for as long as it lasts.
  const [unsent, setUnsent] = useState(null);
  // The server said that this recording is past the length turned into text.
  const [textEnded, setTextEnded] = useState(false);
  // The server has everything, and finishes the recording.
  const [finalized, setFinalized] = useState(false);
  // Its text is not there a minute later.
  const [late, setLate] = useState(false);
  // Why the recording is held paused: a key of INTERRUPTION_MESSAGES.
  const [interruption, setInterruption] = useState(null);
  // #388: a continued session's claim is out. Its transcription stream
  // stays off until then: opened with this page's key before the claim
  // made it the writer, the server would answer session_taken_over (also
  // when Stop is pressed meanwhile, which sets 'finalizing').
  const [claimPending, setClaimPending] = useState(false);

  // Refs for tracking state across callbacks
  const sessionIdRef = useRef(null);
  const draftIdRef = useRef(null);
  const userIdRef = useRef(null);
  userIdRef.current = useUser()?.user?.id;
  // The sender of the recording this screen shows, and the one that gets the
  // recorder's audio: the same, except that a screen that is left still has
  // the last audio of its recorder coming.
  const senderRef = useRef(null);
  const recorderSenderRef = useRef(null);
  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  // #320: set once this tab asked the server to finalize the session (the
  // promise of stopStreaming). all_complete before that means the session
  // was ended elsewhere.
  const finalizeRequestedRef = useRef(null);
  // The session that already stopped here as ended or refused: said once.
  const endedSessionRef = useRef(null);
  // Filled in once the recorder and SSE hooks below have returned.
  const stopMediaRecorderRef = useRef(null);
  const resetSSERef = useRef(null);
  // The recorder's stop under way: its last audio is still to come, so
  // nothing may reset it before that.
  const stoppingRef = useRef(null);
  const goneRef = useRef(false);
  // The session whose failed transcription was already told.
  const noTextToldRef = useRef(null);
  // A live conversation this recording runs along with (call/session.js,
  // docs/LIVE-CALL.md): 'live' while it goes on: the sound is only stored;
  // 'stopping' from Stop on: the server ends the session with its answer;
  // 'given' when Stop was given to the recording, and an answer may have
  // ended the session all the same; 'alone' when the recording goes on
  // without it. Null for an ordinary recording.
  const liveRef = useRef(null);
  // Its session (`along.listen`): the microphone has a new stream, or null:
  // the recorder gave up, and another one is to be asked for.
  const onStreamRef = useRef(null);
  // Whether the recorder's sound is only stored: also its last, that comes
  // after the conversation has ended.
  const storeOnlyRef = useRef(false);
  // When a conversation's recording is over: nothing of it is on its way.
  const settledRef = useRef(Promise.resolve());
  // Why the recording is held paused, also while a conversation says so.
  const heldForRef = useRef(null);

  // Network status
  const [isOffline, setIsOffline] = useState(!navigator.onLine);

  const { addToast, removeToast } = useToast();
  const interruptionToastRef = useRef(null);

  const handleInterruption = useCallback((reason) => {
    if (reason !== 'resume') heldForRef.current = reason;
    // The conversation asks for the microphone again itself, and says so. (It
    // hears of a microphone that is taken away, not of a recorder.)
    if (liveRef.current === 'live') {
      if (reason === 'recorder') onStreamRef.current?.(null);
      return;
    }
    console.warn(`[StreamingTranscription] Recording interrupted (${reason}) — alerting user`);
    playInterruptionAlert();
    if (reason === 'resume') {
      addToast(RESUME_REFUSED_MESSAGE, 10000);
      return;
    }
    setInterruption(reason);
    if (interruptionToastRef.current) removeToast(interruptionToastRef.current);
    interruptionToastRef.current = addToast(INTERRUPTION_MESSAGES[reason], LASTING_MS);
  }, [addToast, removeToast]);

  const handleGap = useCallback((seconds) => {
    playErrorSound();
    addToast(gapMessage(seconds), 10000);
  }, [addToast]);

  // Asked for each time, not shared: the recorder lets the second one wait for
  // the first, and stops what was started in between (another microphone).
  const stopRecorder = useCallback(() => {
    const stopping = stopMediaRecorderRef.current().finally(() => {
      if (stoppingRef.current === stopping) stoppingRef.current = null;
    });
    stoppingRef.current = stopping;
    return stopping;
  }, []);

  // This screen lets go of its recording without a Stop. What the recorder
  // still holds goes to Loore as well; what could not be sent yet is sent
  // later, also when the screen is gone.
  const letGo = useCallback(() => {
    const sender = senderRef.current;
    if (!sender) return;
    senderRef.current = null;
    setUnsent(null);
    stopRecorder().then(() => sender.leave());
  }, [stopRecorder]);

  // #320: the session was ended elsewhere — another tab recovered it
  // (all_complete arrived before this tab finalized) or discarded it — or
  // another tab or device continued it (#388), or the server takes nothing
  // more for now (the usage limit). Stop the recorder so the mic turns off,
  // and report it as a fatal error rather than a completed recording: the
  // transcript is unfinished, and in voice mode onComplete would send it to
  // the LLM. What was recorded here is still sent (utils/recordingSender).
  //
  // Stop, not reset: stopping keeps the recorded audio in memory, so text
  // mode's "Save audio" can still download it. The SSE state is reset
  // because it marked itself complete, which would switch off its reconnect
  // and stale checks for this tab's next recording.
  const stopEndedSession = useCallback((endedSessionId, message = SESSION_ENDED_MESSAGE) => {
    // Its own Stop ended it, maybe with an answer that did not come here:
    // finalize and the status check find the answer.
    if (liveRef.current === 'stopping') return;
    if (!endedSessionId || endedSessionRef.current === endedSessionId) return;
    endedSessionRef.current = endedSessionId;
    console.warn(`[StreamingTranscription] Session ${endedSessionId} ended here — stopping the recorder`);
    letGo();
    resetSSERef.current();
    setSessionState('error');
    setErrorMessage(message);
    playErrorSound();
    const endedErr = new Error(message);
    endedErr.fatal = true;
    endedErr.sessionEnded = true;
    onErrorRef.current?.(endedErr);
  }, [letGo]);

  // The server has all it takes of this recording. Said once in its words;
  // the caller stops as on Stop (unless Stop is under way), so the recording
  // is finalized with the chunks the server took.
  const reachedLimit = useCallback((message) => {
    playErrorSound();
    addToast(message, 10000);
    if (!finalizeRequestedRef.current) onLimitReachedRef.current?.(message);
  }, [addToast]);

  // The sender of a recording that this screen now shows.
  const openSender = useCallback((id) => {
    let told = null;
    const sender = createSender({
      sessionId: id,
      userId: userIdRef.current,
      onUnsent: (next) => {
        const here = senderRef.current === sender;
        if (here && next?.reason === REFUSED) {
          stopEndedSession(id, unsentMessage(next));
          told = REFUSED;
          return;
        }
        if (here) setUnsent(next);
        if (!next) told = null;
        // A recording that goes on without a connection is only shown. All
        // else also sounds, once; a screen that is gone says it in a toast.
        if (!next || (next.reason === NO_ANSWER && next.stage === 'recording')) return;
        if (next.reason === told) return;
        told = next.reason;
        playErrorSound();
        if (!here) addToast(unsentMessage(next), 10000);
      },
      onRecording: (state, message) => {
        if (senderRef.current !== sender) {
          if (message) addToast(message, 10000);
        } else if (state === 'full') {
          reachedLimit(message || LONGEST_RECORDING_MESSAGE);
        } else if (state === 'ended' && liveRef.current === 'given') {
          // As in stopEndedSession: the status check finds the answer.
        } else {
          stopEndedSession(id, message
            || (state === 'continued_elsewhere' ? TAKEN_OVER_MESSAGE : SESSION_ENDED_MESSAGE));
        }
      },
      onMessage: (message) => addToast(message, 10000),
    });
    senderRef.current = sender;
    recorderSenderRef.current = sender;
    setUnsent(null);
    setTextEnded(false);
    return sender;
  }, [addToast, reachedLimit, stopEndedSession]);

  const sendChunk = useCallback((blob) => {
    recorderSenderRef.current?.add(blob, {
      storeOnly: storeOnlyRef.current,
    });
  }, []);

  // Streaming media recorder
  const {
    status: recorderStatus,
    mediaBlob,
    duration,
    interrupted,
    startRecording: startMediaRecorder,
    stopRecording: stopMediaRecorder,
    pauseRecording,
    resumeRecording,
    resetRecording: resetMediaRecorder,
    getPartialBlob,
    getStream,
    cutRecording,
    setMuted,
    reacquire,
  } = useStreamingMediaRecorder({
    chunkIntervalMs,
    onChunkReady: sendChunk,
    onInterruption: handleInterruption,
    onGap: handleGap,
    onNewStream: (stream) => onStreamRef.current?.(stream),
  });

  // Clear the interruption toast once the episode ends (resume/stop/reset).
  useEffect(() => {
    if (interrupted) return;
    heldForRef.current = null;
    setInterruption(null);
    if (interruptionToastRef.current) {
      removeToast(interruptionToastRef.current);
      interruptionToastRef.current = null;
    }
  }, [interrupted, removeToast]);

  // #245: audio often can't reach the user while the OS holds the mic (the
  // phone is on a call, or the screen is locked) — so when the page comes
  // back to the foreground with the interruption still unresolved, re-fire
  // the audible alert. The toast is already on screen at that point.
  useEffect(() => {
    if (!interrupted) return;
    const onVisible = () => {
      if (document.visibilityState === 'visible' && liveRef.current !== 'live') {
        playInterruptionAlert();
      }
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [interrupted]);

  // Don't strand a long-lived toast if the recording UI unmounts.
  useEffect(() => () => {
    if (interruptionToastRef.current) {
      removeToast(interruptionToastRef.current);
    }
  }, [removeToast]);

  stopMediaRecorderRef.current = stopMediaRecorder;

  // A paused recording sends nothing by itself: the sender tells Loore that
  // it is still this page's, and at Resume asks whether it still is.
  useEffect(() => {
    if (recorderStatus === 'paused') senderRef.current?.setPaused(true);
    if (recorderStatus === 'recording') senderRef.current?.setPaused(false);
  }, [recorderStatus]);

  // SSE subscription for transcription updates (draft-based)
  const {
    isComplete: transcriptionComplete,
    finalContent,
    draftContent,
    disconnect: disconnectSSE,
    reset: resetSSE,
  } = useDraftTranscriptionSSE(sessionId, {
    enabled: (sessionState === 'recording' || sessionState === 'finalizing') && !claimPending,
    deviceKey: RECORDING_DEVICE_KEY,
    // #388: another tab or device continued this recording. Told on the
    // stream too, so a paused tab learns it without uploading a chunk.
    onTakenOver: () => {
      stopEndedSession(sessionIdRef.current, TAKEN_OVER_MESSAGE);
    },
    onContentUpdate: (data) => {
      // Update transcript with content from server
      setTranscript(data.content);
      if (onTranscriptUpdate) {
        onTranscriptUpdate(data.content);
      }
    },
    onAllComplete: (data) => {
      // #320: this tab never asked to finalize, so another view ended the
      // session (it recovered it as "interrupted") while this tab was still
      // recording. Not a finished recording: stop, and send nothing on.
      if (!finalizeRequestedRef.current) {
        stopEndedSession(sessionIdRef.current);
        return;
      }
      setSessionState('complete');
      setTranscript(data.content);
      if (onComplete) {
        onComplete({
          draftId: draftIdRef.current,
          sessionId: sessionIdRef.current,
          content: data.content,
          llmNodeId: data.llm_node_id || null,
          userNodeId: data.user_node_id || null,
          // Server-side warning (e.g. misconfigured {user_export}
          // placeholder rejected before LLM dispatch). Voice session
          // surfaces this as a toast.
          warning: data.warning || null,
          // "thread_too_long" (#648): the Voice session also says it.
          warningCode: data.warning_code || null,
          // Loore closes the conversation it ran along with.
          ...(data.closing ? { closing: true, aloud: !!data.aloud } : {}),
        });
      }
    },
    onError: (data) => {
      // Audio kept without its text, past the length one recording may have
      // transcribed: the recording goes on, and its text ends with a note.
      // The caller says it (useLongRecordingWarning).
      if (untranscribedMessage(data?.code)) {
        setTextEnded(true);
        return;
      }
      console.error('Transcription error:', data);
      // Not the end either: the recording goes on, and the entry's note says
      // it too. Said once, not for each of a batch's twenty chunks.
      if (data?.chunk_index === undefined || noTextToldRef.current === sessionIdRef.current) return;
      noTextToldRef.current = sessionIdRef.current;
      playErrorSound();
      addToast(NO_TEXT_MESSAGE, 10000);
    },
  });

  resetSSERef.current = resetSSE;

  // Update internal transcript when draft content changes from SSE
  // Note: Don't call onTranscriptUpdate here - it's already called in onContentUpdate callback.
  // Calling it here too causes duplicate updates, and the effect can run AFTER onComplete
  // due to React's effect timing, overwriting the combined content with just the new transcript.
  useEffect(() => {
    if (draftContent) {
      setTranscript(draftContent);
    }
  }, [draftContent]);

  // Handle transcription completion
  useEffect(() => {
    // An all_complete this tab did not ask for was handled as "ended
    // elsewhere" in onAllComplete (#320); it must not turn into complete.
    if (!finalizeRequestedRef.current) return;
    if (transcriptionComplete && finalContent) {
      setSessionState('complete');
      setTranscript(finalContent);
    }
  }, [transcriptionComplete, finalContent]);

  // iOS suspends SSE connections when backgrounded, so the all_complete event
  // can be missed. Poll the status endpoint as a reliable fallback while in
  // 'finalizing' state. On foreground, poll immediately; otherwise every 5s.
  // This replaces the old one-shot visibility check which raced with the
  // stopStreaming promise chain resuming after iOS suspension.
  useEffect(() => {
    if (sessionState !== 'finalizing') return;
    if (!sessionIdRef.current) return;

    let pollTimer = null;
    let cancelled = false;
    // One status check at a time, and onComplete at most once per finalize.
    // One return to the page can fire two events (a back/forward-cache
    // restore fires visibilitychange and then pageshow), and the 5 s timer
    // can overlap a return. clearTimeout does not stop a request already in
    // flight, so without these flags two answers that both say 'completed'
    // would both call onComplete (in Voice mode: two POST /voice, two user
    // nodes, two billed replies). The flags belong to this effect run, so the
    // next recording's finalize starts with both cleared.
    let inFlight = false;
    let done = false;
    let notFound = 0;
    const since = Date.now();

    const finish = (answer) => {
      done = true;
      disconnectSSE();
      setSessionState('complete');
      setTranscript(answer.content || '');
      if (onCompleteRef.current) {
        onCompleteRef.current({
          draftId: draftIdRef.current,
          sessionId: sessionIdRef.current,
          content: answer.content,
          llmNodeId: answer.llm_node_id || null,
          userNodeId: answer.user_node_id || null,
          warning: answer.warning || null,
          warningCode: answer.warning_code || null,
          ...(answer.closing ? { closing: true, aloud: !!answer.aloud } : {}),
        });
      }
    };

    const checkStatus = async () => {
      if (cancelled || done || inFlight || !sessionIdRef.current) return;
      inFlight = true;
      try {
        const res = await api.get(`/drafts/streaming/${sessionIdRef.current}/status`,
          { params: { recording: 1, device_key: RECORDING_DEVICE_KEY } });
        if (cancelled) return;
        if (res.data.streaming_status === 'completed'
            && (res.data.content || res.data.warning || (liveRef.current
              && (res.data.llm_node_id || res.data.user_node_id || res.data.closing)))) {
          console.log('[StreamingTranscription] Polling recovery: transcription already complete');
          finish(res.data);
          return; // Done — don't schedule another poll
        }
        if (finalized && res.data.streaming_status === 'recording') {
          stopEndedSession(sessionIdRef.current, GIVEN_BACK_MESSAGE);
          return;
        }
      } catch (err) {
        if (cancelled) return;
        // The stream that says so removes the recording's row, also when it
        // reached nobody (offline at that moment): the 404 names the entry
        // and the reply.
        const saved = err.response?.status === 404 && err.response.data;
        if (saved && (saved.llm_node_id
          || (liveRef.current && (saved.user_node_id || saved.closing)))) {
          finish({
            ...saved,
            content: '',
            warning: saved.llm_node_id || saved.closing ? null : SAVED_WITHOUT_REPLY_TEXT,
          });
          return;
        }
        console.error('[StreamingTranscription] Polling status check failed:', err);
        // The event that says so may be on its way: look again first.
        if (finalized && err.response?.status === 404) notFound += 1;
        if (notFound === 3) {
          stopEndedSession(sessionIdRef.current, FINISHED_MESSAGE);
          return;
        }
      } finally {
        inFlight = false;
      }
      // Not completed yet — schedule another check
      if (!cancelled) {
        if (finalized && Date.now() - since >= TEXT_LATE_MS) setLate(true);
        pollTimer = setTimeout(checkStatus, 5000);
      }
    };

    // On a return to the page (shown again, restored from the
    // back/forward cache, back online), poll immediately (iOS resumes JS
    // but SSE is dead)
    const stopListening = onPageReturn(() => {
      // Clear any pending delayed poll and check immediately
      if (pollTimer) clearTimeout(pollTimer);
      checkStatus();
    });

    // Start first poll after a short delay (give SSE a chance to deliver first)
    pollTimer = setTimeout(checkStatus, 5000);

    return () => {
      cancelled = true;
      if (pollTimer) clearTimeout(pollTimer);
      stopListening();
    };
  }, [sessionState, finalized, disconnectSSE, stopEndedSession]);

  useEffect(() => {
    const handleOnline = () => setIsOffline(false);
    const handleOffline = () => setIsOffline(true);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  // A recording is under way, or its Stop has not reached the server: ask
  // before the page is closed. What was recorded is kept either way; the last
  // seconds may not be. (Unsent audio only this page has asks by itself.)
  const inProgress = sessionState === 'recording' || (sessionState === 'finalizing' && !finalized);
  useEffect(() => {
    if (!inProgress) return undefined;
    const ask = (event) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', ask);
    return () => window.removeEventListener('beforeunload', ask);
  }, [inProgress]);

  // The screen goes away mid-recording (another page of the app).
  useEffect(() => {
    goneRef.current = false;
    return () => {
      goneRef.current = true;
      if (finalizeRequestedRef.current) senderRef.current = null;
      else letGo();
    };
  }, [letGo]);

  // Initialize streaming session (creates draft, NOT node)
  // overrideParentId allows callers to pass the current parent at call time
  // (useful when parentId changes between recording turns)
  const initSession = useCallback(async (overrideParentId) => {
    setSessionState('initializing');
    setErrorMessage(null);

    try {
      const response = await api.post('/drafts/streaming/init', {
        parent_id: overrideParentId !== undefined ? overrideParentId : parentId,
        privacy_level: privacyLevel,
        ai_usage: aiUsage,
        label: label || undefined,
        device_key: RECORDING_DEVICE_KEY,
      });

      const { draft_id, session_id } = response.data;

      setDraftId(draft_id);
      setSessionId(session_id);
      draftIdRef.current = draft_id;
      sessionIdRef.current = session_id;

      return { draftId: draft_id, sessionId: session_id };

    } catch (err) {
      console.error('Failed to initialize streaming session:', err);
      if (isSpendCapError(err)) {
        // Monthly spend cap (#341): the server refused before any draft
        // existed and before the mic opened. Nothing failed, so go back
        // to idle and say why (the api.js interceptor already raised the
        // banner). `spendCapped` + `startup` let the parent reset its UI
        // without treating this as an error.
        setSessionState('idle');
        addToast(spendCapToastMessage('record'), 8000);
        try {
          err.spendCapped = true;
          err.startup = true;
        } catch (_) { /* sealed error object */ }
        if (onError) onError(err);
        throw err;
      }
      if (isSubscriptionRequiredError(err)) {
        // Payments on (#438): no transcription without a subscription,
        // dictation included. Refused before any draft and before the mic
        // opened; the api.js interceptor raised the banner that says why.
        setSessionState('idle');
        try {
          err.subscriptionRequired = true;
          err.startup = true;
        } catch (_) { /* sealed error object */ }
        if (onError) onError(err);
        throw err;
      }
      if (isAiUsageRefusedError(err)) {
        // A Voice recording where AI may not read (AI usage 'none' on the
        // account or the thread): the server refused before any draft
        // existed and before the mic opened. Nothing failed; the parent
        // shows why instead of the record button. No toast here.
        setSessionState('idle');
        try {
          err.aiUsageRefused = true;
          err.aiUsageScope = aiUsageRefusalScope(err);
          err.startup = true;
        } catch (_) { /* sealed error object */ }
        if (onError) onError(err);
        throw err;
      }
      if (isApprovalPendingError(err)) {
        // A Voice recording in a thread where a change the AI proposed
        // waits for the user's approval (Peter, 2026-11-12): refused
        // before any draft existed and before the mic opened. Nothing
        // failed; the parent shows the change to decide. No toast here.
        // The server asks this before the thread's length, so a thread
        // both long and waiting answers with this code first.
        setSessionState('idle');
        try {
          err.approvalPending = true;
          err.startup = true;
        } catch (_) { /* sealed error object */ }
        if (onError) onError(err);
        throw err;
      }
      if (isThreadTooLong(err)) {
        // A Voice recording that would continue a thread already too long
        // for another reply (#648): refused before any draft existed and
        // before the mic opened. Nothing failed; the parent says why.
        setSessionState('idle');
        try {
          err.threadTooLong = true;
          err.startup = true;
        } catch (_) { /* sealed error object */ }
        if (onError) onError(err);
        throw err;
      }
      // No answer, a server that can't answer now, or another refusal (the
      // account holds several open recordings, utils/recordingLimits): no
      // draft exists that this page knows of, and the mic was never opened.
      // Shown by the parent as a start that failed, in these words.
      try {
        err.notReached = isNotReached(err);
        err.message = startFailureMessage(err);
        err.fatal = true;
        err.startup = true;
      } catch (_) { /* sealed error object */ }
      setSessionState('error');
      setErrorMessage(err.message);
      if (onError) {
        onError(err);
      }
      throw err;
    }
  }, [parentId, privacyLevel, aiUsage, label, onError, addToast]);

  // Start streaming transcription
  // overrideParentId: optional parent ID to use instead of the hook's parentId
  // audio: what is asked of the microphone; live: a live conversation is to
  // run along with it (see liveRef). Resolves to whether it records.
  const startStreaming = useCallback(async (overrideParentId, { audio, live = false } = {}) => {
    let sender = null;
    let initialized = false;
    liveRef.current = live ? 'live' : null;
    storeOnlyRef.current = live;
    finalizeRequestedRef.current = null;
    setFinalized(false);
    setLate(false);
    setClaimPending(false);
    // A new session starts from fresh SSE state even when the previous
    // one ended without cancelStreaming (e.g. voice mode back to ready).
    resetSSE();
    try {
      const { sessionId: id } = await initSession(overrideParentId);
      initialized = true;
      if (goneRef.current) throw new Error('The screen was left');
      sender = openSender(id);
      sender.begin(0);
      await startMediaRecorder(audio ? { audio } : undefined);
      setSessionState('recording');
      return true;
    } catch (err) {
      console.error('Failed to start streaming:', err);
      // Refused by the spend cap, by AI usage, by the plan (#438), by a
      // waiting change or for the thread's length: initSession already
      // returned to idle and told the parent. The mic was never requested.
      if (err?.spendCapped || err?.aiUsageRefused || err?.subscriptionRequired
          || err?.approvalPending || err?.threadTooLong) return false;
      // Always land in a terminal state. The error path here means recording
      // never started, so the session must not be left in 'recording' or
      // 'initializing' (which would strand the parent UI). 'error' is set
      // below; an orphaned draft is cleaned up first.

      // If initSession created a draft but recording could not start (the
      // mic permission denied, no microphone, the microphone held by
      // another app, any other failure), the draft is a dead streaming
      // session (streaming_status='recording', zero chunks): discard it, so
      // the recovery banner doesn't later offer it and it doesn't count
      // among the account's recent starts (backend/utils/recording_limits).
      // The discard endpoint is keyed by session_id (not draft_id) and
      // removes the draft, its chunk records, and audio dir. Failures here
      // are non-fatal (network/permissions).
      if (initialized) {
        sender?.drop();
        senderRef.current = null;
        try {
          await api.delete(`/drafts/streaming/${sessionIdRef.current}/discard`);
          console.log('[StreamingTranscription] Discarded orphaned draft after a failed start (session):', sessionIdRef.current);
        } catch (delErr) {
          console.warn('[StreamingTranscription] Failed to discard orphaned draft after a failed start (non-fatal):', delErr?.message);
        }
      }

      setSessionState('error');
      setErrorMessage(err.message);
      // initSession's catch already invokes onError before re-throwing, so
      // only fire it here for post-init failures (e.g. getUserMedia rejected
      // because mic permission was denied or the mic is held by another app).
      // Without this, the parent never learns recording failed and leaves
      // the UI stuck in the "recording" phase. Tag with `startup: true` so
      // the parent can distinguish from runtime chunk-upload errors and
      // safely reset its UI without disrupting an in-progress recording.
      if (initialized && onError && !goneRef.current) {
        try { err.startup = true; } catch (_) { /* DOMException may be sealed */ }
        onError(err);
      }
      return false;
    }
  }, [initSession, startMediaRecorder, onError, resetSSE, openSender]);

  // Resume an existing interrupted session (continue recording).
  // Duration continues from recordedSeconds, else from the listed count.
  // existingMimeType: family-only mime ('audio/webm' or 'audio/mp4') from the
  //   /drafts/interrupted payload. The recorder must record in the same family
  //   chunk 0 was uploaded with, otherwise the server can't join them. If this
  //   browser can't record that family, the recorder hook throws
  //   NotSupportedError and we surface that via onError.
  // takeOver: also when another device still holds the recording.
  // #388: once the recorder runs, this page claims the session, so the
  //   device that recorded it before stops. A continue that cannot record
  //   (mic denied, a format this browser can't record) fails before the claim
  //   and leaves the session to that device. Chunks wait for the claim's
  //   answer and are numbered from the index it names.
  const resumeStreaming = useCallback(async (
    existingSessionId, existingDraftId, existingChunkCount, existingMimeType,
    { recordedSeconds, takeOver } = {},
  ) => {
    let sender = null;
    liveRef.current = null;
    storeOnlyRef.current = false;
    finalizeRequestedRef.current = null;
    setFinalized(false);
    setLate(false);
    // This page may have been the device that lost the session before.
    endedSessionRef.current = null;
    const listedCount = existingChunkCount || 0;
    setClaimPending(true);
    try {
      setSessionState('initializing');
      setErrorMessage(null);

      setDraftId(existingDraftId);
      setSessionId(existingSessionId);
      draftIdRef.current = existingDraftId;
      sessionIdRef.current = existingSessionId;

      sender = openSender(existingSessionId);
      await startMediaRecorder({
        durationOffset: recordedSeconds ?? listedCount * (chunkIntervalMs / 1000),
        forceMimeFamily: existingMimeType || null,
      });
      sender.begin(await claimSession(existingSessionId, listedCount, takeOver));
      setClaimPending(false);
      // Not when Stop was pressed while the claim was out.
      if (!finalizeRequestedRef.current) setSessionState('recording');
    } catch (err) {
      // Nothing was sent: what the recorder caught while the claim was out
      // goes with it.
      sender?.drop();
      senderRef.current = null;
      resetMediaRecorder();
      setClaimPending(false);
      console.error('Failed to resume streaming:', err);
      setSessionState('error');
      setErrorMessage(err.message);
      // Mirror startStreaming's onError plumbing so the parent sees the
      // resume-incompatible-browser case and can reset the UI. A refused
      // claim (fatal, its message written for the user) is told too.
      if (onError && !goneRef.current) {
        try { err.startup = true; } catch (_) { /* DOMException may be sealed */ }
        onError(err);
      }
    }
  }, [startMediaRecorder, resetMediaRecorder, chunkIntervalMs, onError, openSender]);

  // Stop streaming and finalize. Resolves once the server has everything and
  // finishes the recording, however long the connection was gone; or when
  // there is nothing to finalize here any more.
  // extraParams: optional { parent_id, model } for server-side LLM chain
  const stopStreaming = useCallback((extraParams) => {
    const sender = senderRef.current;
    if (!sender) return Promise.resolve();
    if (!finalizeRequestedRef.current) {
      finalizeRequestedRef.current = (async () => {
        setSessionState('finalizing');
        // Resolves when the recorder has handed over its last chunk.
        await stopRecorder();
        const payload = {};
        if (label) payload.label = label;
        // Include workflow params for server-side LLM + TTS chain
        if (extraParams?.parent_id) payload.parent_id = extraParams.parent_id;
        if (extraParams?.model) payload.model = extraParams.model;
        // A fresh Voice thread started from the Glean card (#435).
        if (extraParams?.entry) payload.entry = extraParams.entry;
        // The live conversation it ran along with was over before Stop.
        if (extraParams?.gave_way) payload.gave_way = true;
        const session = sessionIdRef.current;
        await sender.finish(payload, liveRef.current ? {
          isAnswered: async (status) => {
            const found = await isAnswered(session, status);
            // Nobody knows it: then its end is an error, as any recording's.
            if (!found && liveRef.current) liveRef.current = 'alone';
            return found;
          },
        } : undefined);
        // The screen was left meanwhile: a form opened again at the place
        // was not offered what this page still sent.
        if (goneRef.current) window.dispatchEvent(new Event(AUDIO_ARRIVED));
        // SSE will notify when the transcript is complete; the state stays
        // 'finalizing' until then.
        setFinalized(true);
      })();
    }
    return finalizeRequestedRef.current;
  }, [stopRecorder, label]);

  // Cancel/reset everything
  const cancelStreaming = useCallback(() => {
    // Abandoning a recording that was never stopped (the voice page goes
    // away mid-recording): it can be continued from the recovery banner.
    if (!finalizeRequestedRef.current) letGo();
    senderRef.current = null;
    // A new recording resets the recorder itself.
    const reset = () => { if (!senderRef.current) resetMediaRecorder(); };
    if (stoppingRef.current) stoppingRef.current.then(reset);
    else reset();
    finalizeRequestedRef.current = null;
    disconnectSSE();
    resetSSE();

    setSessionState('idle');
    setDraftId(null);
    setSessionId(null);
    setTranscript('');
    setErrorMessage(null);
    setUnsent(null);
    setTextEnded(false);

    draftIdRef.current = null;
    sessionIdRef.current = null;
    liveRef.current = null;
    onStreamRef.current = null;
    setClaimPending(false);
  }, [disconnectSSE, resetMediaRecorder, resetSSE, letGo]);

  // What a live conversation does with the recording that runs along
  // (call/session.js). Always the same object.
  const along = useRef({}).current;
  Object.assign(along, {
    session: () => sessionIdRef.current,
    stream: getStream,
    listen: (onStream) => { onStreamRef.current = onStream; },
    // The number of the chunk that begins now.
    next: cutRecording,
    mute: setMuted,
    // The microphone was lost: another one, or the error that says why not.
    again: async () => {
      await reacquire();
      return getStream();
    },
    // Stop: nothing more is recorded; what there is goes out.
    stop: () => {
      liveRef.current = 'stopping';
      return stopRecorder();
    },
    // Everything recorded so far is on the server.
    saved: async () => {
      await cutRecording();
      await senderRef.current?.sent();
    },
    // The recording goes on without the conversation, as any does. Not when
    // Stop was pressed: then it is only finalized.
    goOn: ({ stopped = false } = {}) => {
      if (!liveRef.current) return;
      liveRef.current = stopped ? 'given' : 'alone';
      storeOnlyRef.current = false;
      onStreamRef.current = null;
      if (heldForRef.current && !stopped) handleInterruption(heldForRef.current);
    },
    // The conversation has ended in the thread: nothing is finalized, and
    // no page is to offer to go on with it. After an answer to Stop (or its
    // refusal: *isSaved*) nothing of the recording is needed. Resolves when
    // nothing of it is on its way any more.
    over: ({ isSaved = false } = {}) => {
      const session = sessionIdRef.current;
      const sender = senderRef.current;
      endedSessionRef.current = session;
      senderRef.current = null;
      settledRef.current = sender ? stopRecorder().then(
        () => (isSaved ? forgetRecording(session) : sender.settle())) : Promise.resolve();
      cancelStreaming();
    },
    settled: () => settledRef.current,
  });

  const textLate = late && sessionState === 'finalizing';

  // What the recording screen says in a line for as long as it is so.
  let notice = null;
  if (unsent) {
    notice = { text: unsentMessage(unsent), signIn: unsent.reason === SIGNED_OUT };
  } else if (textLate) {
    notice = { text: TEXT_LATE_MESSAGE, signIn: false };
  } else if (isOffline && sessionState === 'recording') {
    notice = { text: unsentMessage({ reason: NO_ANSWER, stage: 'recording' }), signIn: false };
  }

  return {
    // State
    sessionState,
    draftId,
    sessionId,
    transcript,
    duration,
    errorMessage,
    // Past the length one recording is turned into text.
    textEnded,
    // Said in `notice`; the caller chimes (useLongRecordingWarning).
    textLate,

    // The recorder
    isPaused: recorderStatus === 'paused',
    isInterrupted: interrupted,
    // Its line, when it was not the microphone that another app took.
    interruptionLine: (interrupted && INTERRUPTION_LINES[interruption]) || null,

    // { text, signIn } or null: audio that waits here for Loore
    // (utils/recordingSender), and whether to offer signing in; or a text
    // that is late.
    notice,

    // Media
    mediaBlob,

    // Actions
    startStreaming,
    resumeStreaming,
    stopStreaming,
    pauseRecording,
    resumeRecording,
    cancelStreaming,
    getPartialBlob,
    along,
  };
}
