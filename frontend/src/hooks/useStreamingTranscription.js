import { useState, useCallback, useRef, useEffect } from 'react';
import { useStreamingMediaRecorder } from './useStreamingMediaRecorder';
import { useDraftTranscriptionSSE } from './useSSE';
import { useToast } from '../contexts/ToastContext';
import api from '../api';
import { isSpendCapError, spendCapToastMessage } from '../utils/spendCap';
import { isSubscriptionRequiredError } from '../utils/subscription';
import { isAiUsageRefusedError, aiUsageRefusalScope } from '../utils/aiUsage';
import { isThreadTooLong } from '../utils/threadLength';
import { isApprovalPendingError } from '../utils/toolApprovals';
import {
  boundRefusalMessage, finalRefusalMessage, isNotAnnouncedChunk,
  isStartRefusal, TOO_MANY_RECORDINGS_MESSAGE, untranscribedMessage,
} from '../utils/recordingLimits';
import { onPageReturn } from '../utils/pageReturn';
import { playErrorSound } from '../utils/errorSound';
import { RECORDING_DEVICE_KEY, TAKEN_OVER_CODE } from '../utils/recordingDevice';
import { setRecordingActive } from '../utils/recordingActivity';

/**
 * Play an urgent mic-interruption alert: the descending error motif once,
 * louder — the recording just auto-paused because the OS took the mic
 * (phone call, lock screen), so the user needs to notice within seconds,
 * not 20 minutes later (#245). Best-effort: during an actual call the OS
 * may not route app audio at all, which is why the caller re-fires this
 * when the page returns to the foreground.
 */
function playInterruptionAlert() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    // The context can be suspended when the tab is backgrounded — resume it.
    if (ctx.state === 'suspended') ctx.resume();
    const playTone = (freq, startTime, duration) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.frequency.value = freq;
      osc.type = 'square';
      gain.gain.setValueAtTime(0.25, startTime);
      gain.gain.exponentialRampToValueAtTime(0.01, startTime + duration);
      osc.start(startTime);
      osc.stop(startTime + duration);
    };
    const now = ctx.currentTime;
    playTone(660, now, 0.15);
    playTone(440, now + 0.18, 0.15);
    playTone(330, now + 0.36, 0.25);
    setTimeout(() => ctx.close(), 1000);
  } catch (e) {
    console.warn('[StreamingTranscription] Could not play interruption alert:', e);
  }
}

// #320: shown when the session this tab records was ended somewhere else
// (another tab recovered or discarded it). Nothing more can go into it.
const SESSION_ENDED_MESSAGE =
  'This recording was ended from another tab or window, so recording stopped here.';

// #388: shown when another tab or device continued the session this tab
// records ("Continue recording"). The server refuses what this tab still
// sends; the audio it did not send stays in this tab's recorder.
const TAKEN_OVER_MESSAGE =
  'This recording was continued in another tab or on another device, so '
  + 'recording stopped here. Any audio this device had not sent yet is not part of it.';

// #388: why "Continue recording" could not claim the session.
const CLAIM_ENDED_MESSAGE = "This recording has already ended, so it can't be continued.";
const CLAIM_REFUSED_MESSAGES = {
  session_live: 'This recording is still in progress in another tab or on another device.',
  session_not_active: CLAIM_ENDED_MESSAGE,
  session_not_found: CLAIM_ENDED_MESSAGE,
};
// A live conversation's recording that is in the thread, without a reply.
const SAVED_WITHOUT_REPLY_TEXT = "What you said is saved, but Loore didn't answer it.";
const CLAIM_FAILED_MESSAGE = 'The recording could not be continued. Please try again.';

/**
 * Tell the server this tab no longer records the session, so another view
 * may recover it at once instead of after the server's liveness window
 * (#320). sendBeacon survives page unload; the POST is the fallback. The
 * device key lets the server ignore it once another device continued the
 * session (#388).
 */
function releaseSession(sessionId) {
  const path = `/drafts/streaming/${sessionId}/release`
    + `?device_key=${encodeURIComponent(RECORDING_DEVICE_KEY)}`;
  try {
    if (navigator.sendBeacon && navigator.sendBeacon(
      `${process.env.REACT_APP_BACKEND_URL || ''}/api${path}`
    )) {
      return;
    }
  } catch (_) { /* fall through to the POST */ }
  api.post(path).catch(() => {});
}

/**
 * Make this page the writer of an interrupted session before it continues
 * recording it (#388), so the device that recorded it before is refused
 * from now on. Resolves to the chunk index to continue from; rejects with a
 * fatal, user-facing error when the session cannot be continued.
 */
async function claimSession(sessionId, listedChunkCount) {
  try {
    const res = await api.post(`/drafts/streaming/${sessionId}/claim`, {
      device_key: RECORDING_DEVICE_KEY,
    });
    const next = res.data?.next_chunk_index;
    return Number.isInteger(next) ? next : (listedChunkCount || 0);
  } catch (err) {
    const code = err.response?.data?.code;
    console.warn('[StreamingTranscription] Claim refused:', code || err.message);
    // Continuing a recording that had stopped is checked as a start is
    // (utils/recordingLimits): the server's words say why.
    const refused = new Error(CLAIM_REFUSED_MESSAGES[code]
      || finalRefusalMessage(err) || CLAIM_FAILED_MESSAGE);
    refused.fatal = true;
    throw refused;
  }
}

// Whether the server can say what became of a recording that has no row any
// more: Stop's answer, which ended it, is named by its status.
const isKnown = async (session) => {
  try {
    await api.get(`/drafts/streaming/${session}/status`);
    return true;
  } catch (err) {
    const saved = err.response?.data;
    return !!(saved && (saved.llm_node_id || saved.user_node_id));
  }
};

/**
 * useStreamingTranscription - Complete streaming transcription workflow (Draft-based).
 *
 * This hook orchestrates the entire streaming transcription process using drafts:
 * 1. Initialize a streaming session (creates a Draft, NOT a node)
 * 2. Start recording with chunked output
 * 3. Upload chunks as they're captured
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
 * @param {Function} options.onError - Called on errors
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
  const [uploadedChunks, setUploadedChunks] = useState(0);
  const [transcribedChunks, setTranscribedChunks] = useState(0);
  const [errorMessage, setErrorMessage] = useState(null);
  // #388: a continued session's claim is out. Its transcription stream
  // stays off until then: opened with this page's key before the claim
  // made it the writer, the server would answer session_taken_over (also
  // when Stop is pressed meanwhile, which sets 'finalizing').
  const [claimPending, setClaimPending] = useState(false);

  // Refs for tracking state across callbacks
  const sessionIdRef = useRef(null);
  const draftIdRef = useRef(null);
  const totalChunksRef = useRef(0);
  const pendingUploadsRef = useRef([]); // Track in-flight upload promises
  const failedChunksRef = useRef([]); // Track chunks that failed all retries
  // The first chunk the server refused as past what one recording may hold
  // ({ sessionId, index }): the finalize announces no chunk from it on.
  const limitRef = useRef(null);
  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;
  // #320: true once this tab asked the server to finalize the session.
  // all_complete before that means the session was ended elsewhere.
  const finalizeRequestedRef = useRef(false);
  // The session already stopped as ended elsewhere (dedups the several
  // in-flight chunk uploads that all come back rejected).
  const endedSessionRef = useRef(null);
  // The session this tab already released (pagehide, unmount and cancel
  // can all fire for the same departure).
  const releasedSessionRef = useRef(null);
  // Filled in once the recorder and SSE hooks below have returned, like
  // resetMediaRecorderRef.
  const stopMediaRecorderRef = useRef(null);
  const resetSSERef = useRef(null);
  // For the online-retry listener, registered once (#388).
  const stopEndedSessionRef = useRef(null);
  // #388: the claim of a continued session ({ sessionId, shift, settled }).
  // Its chunks wait until it answers and are numbered from the index it
  // names (`shift` from the listed chunk count); `settled` resolves false
  // when it was refused. Null for a session this tab started.
  const claimRef = useRef(null);
  // A live conversation this recording runs along with (call/session.js,
  // docs/LIVE-CALL.md): 'live' while it goes on: the sound is only stored;
  // 'stopping' from Stop on: the server ends the session with its answer;
  // 'given' when Stop was given to the recording, and an answer may have
  // ended the session all the same; 'alone' when the recording goes on
  // without it. Null for an ordinary recording.
  const liveRef = useRef(null);
  // The start under way ({ sessionId }, once the server has opened one), null
  // when there is none: Stop, or leaving, ends it before anything is recorded.
  const startingRef = useRef(null);
  // "<session>:<code>" of the notices already shown that a recording's
  // audio is kept without its text (utils/recordingLimits): once each.
  const untranscribedNoticesRef = useRef(new Set());

  // #320: this tab stops recording a session it never finalized (reload,
  // close, navigating away, cancel): tell the server, so the session can
  // be recovered at once rather than after the server's liveness window.
  const releaseIfAbandoned = useCallback(() => {
    const current = sessionIdRef.current;
    if (!current || finalizeRequestedRef.current
        || endedSessionRef.current === current
        || releasedSessionRef.current === current) {
      return;
    }
    releasedSessionRef.current = current;
    releaseSession(current);
  }, []);

  // Indirection ref: uploadChunk (defined below) needs to stop the recorder
  // on a fatal upload error, but the recorder's reset fn isn't in scope yet
  // because useStreamingMediaRecorder is called *after* uploadChunk. Wire it
  // up via a ref that gets populated once the recorder hook has returned.
  const resetMediaRecorderRef = useRef(null);

  // Network status
  const [isOffline, setIsOffline] = useState(!navigator.onLine);

  // #245: mic-interruption alert plumbing. The toast is long-lived (cleared
  // when the interruption ends), so the user who looks at the phone 20
  // minutes later still sees WHY the recording paused.
  const { addToast, removeToast } = useToast();
  const interruptionToastRef = useRef(null);

  const handleInterruption = useCallback(() => {
    // The conversation asks for the microphone again itself, and says so.
    if (liveRef.current === 'live') return;
    console.warn('[StreamingTranscription] Mic interruption detected — alerting user');
    playInterruptionAlert();
    if (interruptionToastRef.current) removeToast(interruptionToastRef.current);
    interruptionToastRef.current = addToast(
      'Recording paused — another app took the microphone (phone call?). '
      + 'Everything up to the interruption is saved. Press Resume to continue.',
      24 * 60 * 60 * 1000
    );
  }, [addToast, removeToast]);

  // #320: the session was ended elsewhere — another tab recovered it
  // (all_complete arrived before this tab finalized) or discarded it
  // (uploads come back session_not_found / session_not_active). Stop the
  // recorder so the mic turns off and no chunk is sent into a dead
  // session, and report it as a fatal error rather than a completed
  // recording: the transcript is unfinished, and in voice mode onComplete
  // would send it to the LLM.
  //
  // Stop, not reset: stopping keeps the recorded audio in memory, so text
  // mode's "Save audio" can still download it — after a discard elsewhere
  // it is the only complete copy. The final chunk's upload is rejected
  // and deduplicated here. The SSE state is reset because it marked
  // itself complete, which would switch off its reconnect and stale
  // checks for this tab's next recording.
  //
  // #388: the same when another tab or device continued the session
  // (TAKEN_OVER_MESSAGE): the server refuses what this tab still sends.
  const stopEndedSession = useCallback((endedSessionId, message = SESSION_ENDED_MESSAGE) => {
    // Its own Stop ended it, maybe with an answer that did not come here:
    // then a chunk that is still being sent again is refused, and finalize
    // and the status check find the answer.
    if (liveRef.current === 'stopping') return;
    if (liveRef.current === 'given' && message !== TAKEN_OVER_MESSAGE) return;
    if (!endedSessionId || endedSessionRef.current === endedSessionId) return;
    endedSessionRef.current = endedSessionId;
    console.warn(`[StreamingTranscription] Session ${endedSessionId} was ended or continued elsewhere — stopping the recorder`);
    if (stopMediaRecorderRef.current) {
      stopMediaRecorderRef.current();
    }
    if (resetSSERef.current) {
      resetSSERef.current();
    }
    failedChunksRef.current = failedChunksRef.current.filter(
      (c) => c.sessionId !== endedSessionId);
    setSessionState('error');
    setErrorMessage(message);
    playErrorSound();
    if (onError) {
      const endedErr = new Error(message);
      try {
        endedErr.fatal = true;
        endedErr.sessionEnded = true;
      } catch (_) { /* sealed */ }
      onError(endedErr);
    }
  }, [onError]);
  stopEndedSessionRef.current = stopEndedSession;

  /**
   * Upload a single chunk with exponential backoff retry.
   * Returns { success: true } on success, or { success: false, fatalError?: string }
   * on failure. `fatalError` is set when the server returned a deterministic
   * error (e.g. chunk 0's init segment didn't parse) where retrying wouldn't
   * help — retries are skipped and the caller surfaces a distinct message.
   */
  const uploadChunkWithRetry = useCallback(async (blob, chunkIndex, sessionId, storeOnly = false) => {
    const maxRetries = 4;
    const baseDelay = 2000; // 2 seconds

    // The blob's `type` is set from the MediaRecorder's mimeType (which
    // may include codec params like ';codecs=opus'). Derive the on-disk
    // extension from the family so the backend can store + look up
    // chunks correctly. Default to webm for safety.
    const blobType = blob.type || 'audio/webm';
    const family = blobType.split(';')[0].trim().toLowerCase();
    const ext = family === 'audio/mp4' ? '.mp4' : '.webm';

    // #88: if the page is hidden (phone call / lock screen / closing),
    // a normal XHR may be killed mid-flight. sendBeacon survives page
    // death; fire it first and still run the normal upload — the server
    // dedupes by chunk_index, so a double-delivery is harmless.
    if (typeof document !== 'undefined'
        && document.visibilityState === 'hidden'
        && navigator.sendBeacon) {
      try {
        const beaconForm = new FormData();
        beaconForm.append('chunk', blob, `chunk_${chunkIndex}${ext}`);
        beaconForm.append('chunk_index', chunkIndex.toString());
        beaconForm.append('mime_type', blobType);
        beaconForm.append('device_key', RECORDING_DEVICE_KEY);
        if (storeOnly) beaconForm.append('store_only', '1');
        const sent = navigator.sendBeacon(
          `${process.env.REACT_APP_BACKEND_URL || ''}/api/drafts/streaming/${sessionId}/audio-chunk`,
          beaconForm
        );
        console.log(`[StreamingTranscription] sendBeacon fallback for chunk ${chunkIndex}: ${sent ? 'queued' : 'rejected'}`);
      } catch (e) {
        console.warn('[StreamingTranscription] sendBeacon failed', e);
      }
    }

    for (let attempt = 0; attempt <= maxRetries; attempt++) {
      try {
        const formData = new FormData();
        formData.append('chunk', blob, `chunk_${chunkIndex}${ext}`);
        formData.append('chunk_index', chunkIndex.toString());
        formData.append('mime_type', blobType);
        formData.append('device_key', RECORDING_DEVICE_KEY);
        if (storeOnly) formData.append('store_only', '1');

        await api.post(`/drafts/streaming/${sessionId}/audio-chunk`, formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
          timeout: 600000,
        });

        console.log(`[StreamingTranscription] Upload complete: chunk=${chunkIndex} mime=${blobType}` + (attempt > 0 ? ` (after ${attempt} retries)` : ''));
        return { success: true };
      } catch (err) {
        // #320: the session no longer takes chunks — it was completed or
        // discarded from another tab. Retrying cannot help.
        const code = err.response?.data?.code;
        if (code === 'session_not_active' || code === 'session_not_found') {
          console.warn(`[StreamingTranscription] Session rejected chunk ${chunkIndex} (${code}); not retrying`);
          return { success: false, fatalError: SESSION_ENDED_MESSAGE, sessionEnded: true };
        }
        // #388: another tab or device continued the session.
        if (code === TAKEN_OVER_CODE) {
          console.warn(`[StreamingTranscription] Session continued elsewhere: chunk ${chunkIndex} refused, not retrying`);
          return { success: false, fatalError: TAKEN_OVER_MESSAGE, sessionEnded: true };
        }
        // Past what one recording may hold (utils/recordingLimits): the
        // server holds every chunk before this one. The recording stops and
        // is finalized with those.
        const bound = boundRefusalMessage(err);
        if (bound) {
          console.warn(`[StreamingTranscription] Chunk ${chunkIndex} is past the recording's limit (${code}); not retrying`);
          return { success: false, limit: bound };
        }
        // Past the count this recording's finalize announced: it was
        // finished without this chunk. Not the bound; nothing to say, and
        // not sent again.
        if (isNotAnnouncedChunk(err)) {
          console.warn(`[StreamingTranscription] Chunk ${chunkIndex} came after the finalize; dropped`);
          return { success: false, dropped: true };
        }
        // A recording that had stopped and may not be continued (the
        // account's bounds, the usage limit; utils/recordingLimits):
        // retrying cannot help. The server keeps every chunk before this
        // one; the recording stops here and can be recovered.
        const refusal = finalRefusalMessage(err);
        if (refusal) {
          console.warn(`[StreamingTranscription] Chunk ${chunkIndex} refused (${code || err.response?.status}); not retrying`);
          return { success: false, fatalError: refusal, sessionEnded: true };
        }

        // Server rejected chunk 0 because it couldn't parse the format's
        // init segment. Retrying will yield the exact same bytes, so
        // short-circuit with a fatal-error message the caller can surface
        // distinctly from ordinary network flakiness. After the MP4
        // fallback fix, this path means corruption in transit (or a
        // browser producing genuinely malformed output across both
        // formats), not a browser-incompatibility issue.
        if (err.response?.data?.code === 'init_parse_failed') {
          const detail = err.response?.data?.detail || 'unknown parse error';
          console.error(`[StreamingTranscription] Fatal: server could not parse chunk ${chunkIndex}'s init segment (${detail}); not retrying`);
          return {
            success: false,
            fatalError: `Your audio recording could not be processed. Please try recording again. (${detail})`,
          };
        }

        if (attempt < maxRetries) {
          const delay = baseDelay * Math.pow(2, attempt); // 2s, 4s, 8s, 16s
          console.warn(`[StreamingTranscription] Upload failed (attempt ${attempt + 1}/${maxRetries + 1}): chunk=${chunkIndex}, retrying in ${delay}ms...`, err.message);
          await new Promise(resolve => setTimeout(resolve, delay));
        } else {
          console.error(`[StreamingTranscription] Upload FAILED after ${maxRetries + 1} attempts: chunk=${chunkIndex}`, err);
          return { success: false };
        }
      }
    }
    return { success: false };
  }, []);

  // The server refused chunk `chunkIndex` as past what one recording may
  // hold: no chunk from it on is sent or announced at the finalize. Said
  // once in the server's words; the caller stops as on Stop (unless Stop is
  // under way), so the recording is finalized with the chunks the server took.
  const reachedLimit = useCallback((sessionId, chunkIndex, message) => {
    if (sessionIdRef.current !== sessionId) return;
    const current = limitRef.current;
    const first = !current || current.sessionId !== sessionId;
    if (first || chunkIndex < current.index) {
      limitRef.current = { sessionId, index: chunkIndex };
    }
    if (!first) return;
    playErrorSound();
    addToast(message, 10000);
    if (!finalizeRequestedRef.current && onLimitReachedRef.current) {
      onLimitReachedRef.current(message);
    }
  }, [addToast]);
  const reachedLimitRef = useRef(reachedLimit);
  reachedLimitRef.current = reachedLimit;

  // Handle chunk upload
  const uploadChunk = useCallback(async (blob, recorderIndex) => {
    if (!sessionIdRef.current) {
      console.error('[StreamingTranscription] Cannot upload chunk: session not initialized');
      return;
    }

    const sessionId = sessionIdRef.current;
    const storeOnly = liveRef.current === 'live' || liveRef.current === 'stopping';
    console.log(`[StreamingTranscription] Starting upload: chunk=${recorderIndex}, blobSize=${blob.size}, session=${sessionId}`);

    const uploadPromise = (async () => {
      // #388: a continued session sends nothing before its claim answered,
      // and numbers its chunks from the index the claim named.
      let chunkIndex = recorderIndex;
      const claim = claimRef.current;
      if (claim && claim.sessionId === sessionId) {
        if (!(await claim.settled)) return;
        chunkIndex += claim.shift;
      }
      // Past the recording's limit: the server takes no more (the page
      // keeps the audio for "Save audio").
      const limit = limitRef.current;
      if (limit && limit.sessionId === sessionId && chunkIndex >= limit.index) return;
      const result = await uploadChunkWithRetry(blob, chunkIndex, sessionId, storeOnly);

      if (result.success) {
        setUploadedChunks(prev => prev + 1);
        totalChunksRef.current = Math.max(totalChunksRef.current, chunkIndex + 1);
      } else if (result.limit) {
        reachedLimitRef.current(sessionId, chunkIndex, result.limit);
      } else if (result.dropped) {
        // The recording was finished without it (chunk_not_announced).
      } else if (result.fatalError && sessionIdRef.current !== sessionId) {
        // A late fatal answer for a session this tab no longer records
        // (a retry that outlived cancelStreaming) must not stop the
        // recording that replaced it.
        console.warn(`[StreamingTranscription] Ignoring fatal upload result for old session ${sessionId}`);
      } else if (result.sessionEnded) {
        stopEndedSession(sessionId, result.fatalError);
      } else {
        // Queue for reconnect retry only if the failure wasn't fatal —
        // retrying a parse-failed chunk will produce the same bytes and
        // the same 500, so it would just loop on every online event.
        if (!result.fatalError) {
          failedChunksRef.current.push({
            blob, chunkIndex, sessionId, storeOnly,
          });
        } else {
          // Stop the MediaRecorder so the mic turns off and no further
          // chunks are recorded into a doomed session. The user has already
          // been shown a device-compatibility error; letting them keep
          // talking into the void would be worse than silent.
          if (resetMediaRecorderRef.current) {
            resetMediaRecorderRef.current();
          }
          setSessionState('error');
          setErrorMessage(result.fatalError);
        }
        playErrorSound();
        if (onError) {
          const uploadErr = new Error(
            result.fatalError
            || `Failed to upload chunk ${chunkIndex} after retries`
          );
          // Tag fatal errors so the parent can distinguish them from
          // recoverable transient failures and surface a toast +
          // reset phase. Non-fatal uploads (transient network) keep the
          // existing behavior of just queueing for retry without UI.
          if (result.fatalError) {
            try { uploadErr.fatal = true; } catch (_) { /* sealed */ }
          }
          onError(uploadErr);
        }
      }
    })();

    pendingUploadsRef.current.push(uploadPromise);
  }, [onError, uploadChunkWithRetry, stopEndedSession]);

  // Streaming media recorder
  const {
    status: recorderStatus,
    mediaBlob,
    mediaUrl,
    duration,
    chunkCount,
    error: recorderError,
    interrupted,
    startRecording: startMediaRecorder,
    stopRecording: stopMediaRecorder,
    pauseRecording,
    resumeRecording,
    resetRecording: resetMediaRecorder,
    getTotalChunks,
    getPartialBlob,
    getStream,
    cutRecording,
    setMuted,
    reacquire,
  } = useStreamingMediaRecorder({
    chunkIntervalMs,
    onChunkReady: uploadChunk,
    onInterruption: handleInterruption,
  });

  // Clear the interruption toast once the episode ends (resume/stop/reset).
  useEffect(() => {
    if (!interrupted && interruptionToastRef.current) {
      removeToast(interruptionToastRef.current);
      interruptionToastRef.current = null;
    }
  }, [interrupted, removeToast]);

  // #245: audio often can't reach the user while the OS holds the mic (the
  // phone is on a call, or the screen is locked) — so when the page comes
  // back to the foreground with the interruption still unresolved, re-fire
  // the audible alert. The toast is already on screen at that point.
  const interruptedRef = useRef(false);
  interruptedRef.current = interrupted;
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

  // Populate the indirection ref so uploadChunk can stop the recorder
  // on a fatal upload error (declared above, resetMediaRecorder not yet
  // in scope there).
  resetMediaRecorderRef.current = resetMediaRecorder;
  stopMediaRecorderRef.current = stopMediaRecorder;

  // SSE subscription for transcription updates (draft-based)
  const {
    isConnected: sseConnected,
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
    onChunkComplete: (data) => {
      setTranscribedChunks(prev => prev + 1);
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
        });
      }
    },
    onError: (data) => {
      // Audio kept without its text (a recording past the length one
      // recording may have transcribed): the recording goes on and its
      // text ends with a note. Said once per recording, with no error
      // sound (utils/recordingLimits).
      const keptMessage = untranscribedMessage(data?.code);
      if (keptMessage) {
        const key = `${sessionIdRef.current}:${data.code}`;
        if (!untranscribedNoticesRef.current.has(key)) {
          untranscribedNoticesRef.current.add(key);
          addToast(keptMessage, 10000);
        }
        return;
      }
      console.error('Transcription error:', data);
      playErrorSound();
      if (onError) {
        onError(new Error(data.error || 'Transcription failed'));
      }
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
        });
      }
    };

    const checkStatus = async () => {
      if (cancelled || done || inFlight || !sessionIdRef.current) return;
      inFlight = true;
      try {
        const res = await api.get(`/drafts/streaming/${sessionIdRef.current}/status`);
        if (cancelled) return;
        if (res.data.streaming_status === 'completed'
            && (res.data.content || (liveRef.current
              && (res.data.llm_node_id || res.data.user_node_id)))) {
          console.log('[StreamingTranscription] Polling recovery: transcription already complete');
          finish(res.data);
          return; // Done — don't schedule another poll
        }
      } catch (err) {
        // The stream that says so removes the recording's row, also when it
        // reached nobody (offline at that moment): the 404 names the entry
        // and the reply.
        const saved = err.response?.status === 404 && err.response.data;
        if (!cancelled && saved
            && (saved.llm_node_id || (liveRef.current && saved.user_node_id))) {
          finish({
            ...saved,
            content: '',
            warning: saved.llm_node_id ? null : SAVED_WITHOUT_REPLY_TEXT,
          });
          return;
        }
        console.error('[StreamingTranscription] Polling status check failed:', err);
      } finally {
        inFlight = false;
      }
      // Not completed yet — schedule another check
      if (!cancelled) {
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
  }, [sessionState, disconnectSSE]);

  // Online/offline detection and retry failed chunks
  useEffect(() => {
    const handleOnline = async () => {
      setIsOffline(false);
      console.log('[StreamingTranscription] Network back online');

      // Retry failed chunks
      if (failedChunksRef.current.length > 0) {
        console.log(`[StreamingTranscription] Retrying ${failedChunksRef.current.length} failed chunks...`);
        const chunksToRetry = [...failedChunksRef.current];
        failedChunksRef.current = [];

        for (const { blob, chunkIndex, sessionId, storeOnly } of chunksToRetry) {
          const result = await uploadChunkWithRetry(blob, chunkIndex, sessionId, storeOnly);
          if (result.success) {
            setUploadedChunks(prev => prev + 1);
            totalChunksRef.current = Math.max(totalChunksRef.current, chunkIndex + 1);
          } else if (result.limit) {
            // Past the recording's limit: not retried again.
            reachedLimitRef.current(sessionId, chunkIndex, result.limit);
          } else if (result.dropped) {
            // The recording was finished without it: not retried again.
          } else if (result.sessionEnded) {
            // Ended or continued elsewhere while this tab was offline
            // (#320, #388): stop recording into it, as a first upload's
            // refusal does. The audio stays in the recorder.
            if (sessionIdRef.current === sessionId && stopEndedSessionRef.current) {
              stopEndedSessionRef.current(sessionId, result.fatalError);
            }
          } else if (!result.fatalError) {
            // Still failing for a retryable reason — put it back for the
            // next online event. Fatal errors (e.g. webm_header_parse_failed)
            // are deterministic, so we drop them rather than loop.
            failedChunksRef.current.push({
              blob, chunkIndex, sessionId, storeOnly,
            });
          }
        }

        if (failedChunksRef.current.length > 0) {
          console.warn(`[StreamingTranscription] ${failedChunksRef.current.length} chunks still failing after online retry`);
        }
      }
    };

    const handleOffline = () => {
      setIsOffline(true);
      console.log('[StreamingTranscription] Network went offline');
    };

    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, [uploadChunkWithRetry]);

  // #320: a tab that goes away mid-recording (reload, close, navigating
  // off the site) releases its session, so the reloaded page offers
  // recovery at once. Without this the server keeps treating the session
  // as live — and hides it from recovery — for its liveness window.
  // The same when the component recording goes away in-app (text mode's
  // StreamingMicButton on SPA navigation has no cleanup of its own).
  useEffect(() => {
    window.addEventListener('pagehide', releaseIfAbandoned);
    return () => {
      window.removeEventListener('pagehide', releaseIfAbandoned);
      releaseIfAbandoned();
    };
  }, [releaseIfAbandoned]);

  // NOTE: Emergency chunk upload on page unload was attempted using both
  // sendBeacon and fetch+keepalive, but Chrome fires ondataavailable from
  // requestData() asynchronously, so there's no synchronous way to extract
  // buffered audio from MediaRecorder during page teardown. The beforeunload
  // dialog gives users a chance to stay, and the recovery banner on Reflect/
  // Orient pages lets them continue the session. At most 15s of audio
  // (one chunk interval) is lost on unexpected page unload.

  // Initialize streaming session (creates draft, NOT node)
  // overrideParentId allows callers to pass the current parent at call time
  // (useful when parentId changes between recording turns)
  // isWanted(): false once it was stopped, or the page was left.
  const initSession = useCallback(async (overrideParentId, isWanted = () => true) => {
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
      if (!isWanted()) return { draftId: draft_id, sessionId: session_id };

      setDraftId(draft_id);
      setSessionId(session_id);
      draftIdRef.current = draft_id;
      sessionIdRef.current = session_id;

      return { draftId: draft_id, sessionId: session_id };

    } catch (err) {
      if (!isWanted()) throw err;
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
      if (isStartRefusal(err)) {
        // The account holds several open recordings (the server's limit,
        // utils/recordingLimits):
        // refused before any draft existed and before the mic opened. Shown
        // in the server's words, by the parent as a start that failed.
        try {
          err.message = err.response.data.error || TOO_MANY_RECORDINGS_MESSAGE;
          err.fatal = true;
        } catch (_) { /* sealed error object */ }
      }
      setSessionState('error');
      setErrorMessage(err.message);
      if (onError) {
        onError(err);
      }
      throw err;
    }
  }, [parentId, privacyLevel, aiUsage, label, onError, addToast]);

  // A session without a sound, which nobody wants any more.
  const discardSession = useCallback((id) => {
    api.delete(`/drafts/streaming/${id}/discard`).catch((err) => {
      console.warn('[StreamingTranscription] Failed to discard a session that was stopped before it began (non-fatal):', err?.message);
    });
  }, []);

  // Start streaming transcription
  // overrideParentId: optional parent ID to use instead of the hook's parentId
  // audio: what is asked of the microphone; live: a live conversation is to
  // run along with it (see liveRef). Resolves to whether it records.
  const startStreaming = useCallback(async (overrideParentId, { audio, live = false } = {}) => {
    let initSucceeded = false;
    const start = { sessionId: null };
    startingRef.current = start;
    const isWanted = () => startingRef.current === start;
    liveRef.current = live ? 'live' : null;
    finalizeRequestedRef.current = false;
    releasedSessionRef.current = null;
    claimRef.current = null;
    setClaimPending(false);
    // A new session starts from fresh SSE state even when the previous
    // one ended without cancelStreaming (e.g. voice mode back to ready).
    resetSSE();
    try {
      const opened = await initSession(overrideParentId, isWanted);
      if (!isWanted()) {
        discardSession(opened.sessionId);
        return false;
      }
      start.sessionId = opened.sessionId;
      initSucceeded = true;
      // False: stopped before there was a microphone (stopStreaming).
      if (await startMediaRecorder(audio ? { audio } : undefined) === false) return false;
      startingRef.current = null;
      setSessionState('recording');
      return true;
    } catch (err) {
      if (!isWanted()) return false;
      startingRef.current = null;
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
      if (initSucceeded && sessionIdRef.current) {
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
      if (initSucceeded && onError) {
        try { err.startup = true; } catch (_) { /* DOMException may be sealed */ }
        onError(err);
      }
      return false;
    }
  }, [initSession, discardSession, startMediaRecorder, onError, resetSSE]);

  // Resume an existing interrupted session (continue recording).
  // New chunks start after existingChunkCount, duration continues from estimated offset.
  // existingMimeType: family-only mime ('audio/webm' or 'audio/mp4') from the
  //   /drafts/interrupted payload. The recorder must record in the same family
  //   chunk 0 was uploaded with, otherwise the server rejects subsequent chunks
  //   with mime_mismatch. If this browser can't record that family, the
  //   recorder hook throws NotSupportedError and we surface that via onError.
  // #388: once the recorder runs, this page claims the session, so the
  //   device that recorded it before is refused from now on. A continue
  //   that cannot record (mic denied, a format this browser can't record)
  //   fails before the claim and leaves the session to that device. Chunks
  //   wait for the claim's answer and are numbered from the index it names.
  const resumeStreaming = useCallback(async (existingSessionId, existingDraftId, existingChunkCount, existingMimeType) => {
    let initSucceeded = false;
    startingRef.current = null;
    liveRef.current = null;
    finalizeRequestedRef.current = false;
    releasedSessionRef.current = null;
    // This page may have been the device that lost the session before.
    endedSessionRef.current = null;
    const listedIndex = existingChunkCount || 0;
    let settleClaim = () => {};
    const claim = {
      sessionId: existingSessionId,
      shift: 0,
      settled: new Promise((resolve) => { settleClaim = resolve; }),
    };
    claimRef.current = claim;
    setClaimPending(true);
    try {
      setSessionState('initializing');
      setErrorMessage(null);

      setDraftId(existingDraftId);
      setSessionId(existingSessionId);
      draftIdRef.current = existingDraftId;
      sessionIdRef.current = existingSessionId;
      totalChunksRef.current = listedIndex;
      initSucceeded = true;

      const durationOffset = listedIndex * (chunkIntervalMs / 1000);
      const records = await startMediaRecorder({
        startingChunkIndex: listedIndex,
        durationOffset,
        forceMimeFamily: existingMimeType || null,
      });
      // Left before there was a microphone: the session stays with whoever has
      // it. (After Stop it is claimed all the same, to be finalized.)
      if (records === false && claimRef.current !== claim) {
        settleClaim(false);
        return;
      }

      try {
        const next = await claimSession(existingSessionId, listedIndex);
        claim.shift = next - listedIndex;
        totalChunksRef.current = next;
        settleClaim(true);
        setClaimPending(false);
      } catch (claimErr) {
        // Nothing was sent: what the recorder caught while the claim was
        // out goes with it.
        settleClaim(false);
        resetMediaRecorder();
        throw claimErr;
      }
      // Not when Stop was pressed while the claim was out.
      if (!finalizeRequestedRef.current) setSessionState('recording');
    } catch (err) {
      settleClaim(false);
      setClaimPending(false);
      console.error('Failed to resume streaming:', err);
      setSessionState('error');
      setErrorMessage(err.message);
      // Mirror startStreaming's onError plumbing so the parent sees the
      // resume-incompatible-browser case and can reset the UI. A refused
      // claim (fatal, its message written for the user) is told too.
      if ((initSucceeded || err?.fatal) && onError) {
        try { err.startup = true; } catch (_) { /* DOMException may be sealed */ }
        onError(err);
      }
    }
  }, [startMediaRecorder, resetMediaRecorder, chunkIntervalMs, onError]);

  // Stop streaming and finalize
  // extraParams: optional { parent_id, model } for server-side LLM chain
  const finalizeStreaming = useCallback(async (extraParams) => {
    console.log(`[StreamingTranscription] stopStreaming called: session=${sessionIdRef.current}, pendingUploads=${pendingUploadsRef.current.length}`);

    finalizeRequestedRef.current = true;
    setSessionState('finalizing');

    // Stop recording and wait for the final ondataavailable handler to complete.
    // This guarantees the final chunk has been emitted and its upload enqueued
    // in pendingUploadsRef before we proceed.
    await stopMediaRecorder();

    // Now wait for ALL pending uploads to complete (including the final chunk's upload)
    const uploadsToWait = [...pendingUploadsRef.current];
    console.log(`[StreamingTranscription] Waiting for ${uploadsToWait.length} pending uploads to complete...`);
    await Promise.allSettled(uploadsToWait);

    // #388: a continued session whose claim was refused has nothing to
    // finalize (resumeStreaming said why); a claimed one counts from the
    // index the claim named.
    const claim = claimRef.current;
    let claimShift = 0;
    if (claim && claim.sessionId === sessionIdRef.current) {
      if (!(await claim.settled)) return;
      claimShift = claim.shift;
    }

    // Get total chunks — should now include the final chunk. Past the
    // recording's limit, only the chunks the server took (it refuses a
    // larger count).
    let totalChunks = getTotalChunks() + claimShift;
    const limit = limitRef.current;
    if (limit && limit.sessionId === sessionIdRef.current) {
      totalChunks = Math.min(totalChunks, limit.index);
    }
    console.log(`[StreamingTranscription] All uploads settled. totalChunks=${totalChunks}, uploadedChunks=${totalChunksRef.current}`);

    // An upload came back saying the session was ended or continued
    // elsewhere (#320, #388): stopEndedSession has told the user, and
    // there is nothing here to finalize.
    if (sessionIdRef.current && endedSessionRef.current === sessionIdRef.current) {
      console.warn('[StreamingTranscription] Session ended or continued elsewhere; not finalizing');
      return;
    }

    try {
      // Call finalize endpoint
      const finalizePayload = { total_chunks: totalChunks, device_key: RECORDING_DEVICE_KEY };
      if (label) finalizePayload.label = label;
      // Include workflow params for server-side LLM + TTS chain
      if (extraParams?.parent_id) finalizePayload.parent_id = extraParams.parent_id;
      if (extraParams?.model) finalizePayload.model = extraParams.model;
      // A fresh Voice thread started from the Glean card (#435).
      if (extraParams?.entry) finalizePayload.entry = extraParams.entry;
      await api.post(`/drafts/streaming/${sessionIdRef.current}/finalize`,
        finalizePayload, {
        timeout: 120000, // 2 minutes for finalize (just queues the task)
      });

      console.log(`[StreamingTranscription] Finalize request sent: total_chunks=${totalChunks}`);
      // SSE will notify when complete
      // Keep finalizing state until SSE signals completion

    } catch (err) {
      // #388: another tab or device continued the session while this one
      // was stopped (paused, then Stop with no chunk left to send).
      if (err.response?.data?.code === TAKEN_OVER_CODE) {
        stopEndedSession(sessionIdRef.current, TAKEN_OVER_MESSAGE);
        return;
      }
      // Stop of a live conversation was answered after all, though its
      // answer never came here: the status check above brings it, also when
      // the recording has no row any more (404) but is known.
      if (liveRef.current && err.response?.status === 400) return;
      if (liveRef.current && err.response?.status === 404 && await isKnown(sessionIdRef.current)) return;
      console.error(`[StreamingTranscription] Finalize FAILED:`, err);
      playErrorSound();
      setErrorMessage(err.message);
      if (onError) {
        onError(err);
      }
    }
  }, [stopMediaRecorder, getTotalChunks, onError, label, stopEndedSession]);

  // Save the streaming draft as a node
  const saveAsNode = useCallback(async (editedContent = null) => {
    if (!sessionIdRef.current) {
      throw new Error('No streaming session to save');
    }

    try {
      const response = await api.post(`/drafts/streaming/${sessionIdRef.current}/save-as-node`, {
        content: editedContent || transcript,
      });

      return response.data;
    } catch (err) {
      console.error('Failed to save streaming draft as node:', err);
      if (onError) {
        onError(err);
      }
      throw err;
    }
  }, [transcript, onError]);

  // Cancel/reset everything
  const cancelStreaming = useCallback(() => {
    // Abandoning a recording this tab never finalized (e.g. the voice page
    // unmounts mid-recording): release it so it is recoverable right away
    // (#320). The server ignores this for a session no longer recording.
    releaseIfAbandoned();
    startingRef.current = null;
    finalizeRequestedRef.current = false;
    disconnectSSE();
    resetMediaRecorder();
    resetSSE();

    setSessionState('idle');
    setDraftId(null);
    setSessionId(null);
    setTranscript('');
    setUploadedChunks(0);
    setTranscribedChunks(0);
    setErrorMessage(null);

    draftIdRef.current = null;
    sessionIdRef.current = null;
    totalChunksRef.current = 0;
    pendingUploadsRef.current = [];
    failedChunksRef.current = [];
    limitRef.current = null;
    claimRef.current = null;
    liveRef.current = null;
    setClaimPending(false);
  }, [disconnectSSE, resetMediaRecorder, resetSSE, releaseIfAbandoned]);

  // Stop. Pressed before anything is recorded, nothing will be: a session, or
  // a microphone, that is granted later is given back, and the page is told
  // (*stopped*, which is no error).
  const stopStreaming = useCallback(async (extraParams) => {
    const start = startingRef.current;
    if (!start) {
      await finalizeStreaming(extraParams);
      return;
    }
    if (start.sessionId) {
      endedSessionRef.current = start.sessionId;
      discardSession(start.sessionId);
    }
    cancelStreaming();
    if (onError) {
      onError(Object.assign(new Error('Stopped before the recording began'),
        { startup: true, stopped: true }));
    }
  }, [finalizeStreaming, cancelStreaming, discardSession, onError]);

  // What a live conversation does with the recording that runs along
  // (call/session.js). Always the same object.
  const along = useRef({}).current;
  Object.assign(along, {
    session: () => sessionIdRef.current,
    stream: getStream,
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
      return stopMediaRecorder();
    },
    // Everything recorded so far is on the server, or was given up.
    saved: async () => {
      await cutRecording();
      await Promise.allSettled([...pendingUploadsRef.current]);
    },
    // The recording goes on without the conversation, as any does. Not when
    // Stop was pressed: then it is only finalized.
    goOn: ({ stopped = false } = {}) => {
      if (!liveRef.current) return;
      liveRef.current = stopped ? 'given' : 'alone';
      if (interruptedRef.current && !stopped) handleInterruption();
    },
    // The conversation has ended in the thread: nothing is finalized, and
    // no page is to offer to go on with it.
    over: () => {
      endedSessionRef.current = sessionIdRef.current;
      cancelStreaming();
    },
  });

  return {
    // State
    sessionState,
    draftId,
    sessionId,
    transcript,
    duration,
    chunkCount,
    uploadedChunks,
    transcribedChunks,
    errorMessage,
    recorderError,

    // Connection status
    isRecording: recorderStatus === 'recording',
    isPaused: recorderStatus === 'paused',
    isInterrupted: interrupted,
    isSSEConnected: sseConnected,
    isOffline,

    // Media
    mediaBlob,
    mediaUrl,

    // Actions
    startStreaming,
    resumeStreaming,
    stopStreaming,
    pauseRecording,
    resumeRecording,
    saveAsNode,
    cancelStreaming,
    getPartialBlob,
    along,
  };
}
