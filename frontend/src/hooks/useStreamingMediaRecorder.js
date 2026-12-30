import { useState, useRef, useCallback, useEffect } from 'react';
import { setRecordingActive } from '../utils/recordingActivity';

// Preference-ordered MIME list. WebM/Opus first (existing browsers stay
// on the optimized raw-byte-concat path), then MP4/AAC for iOS Safari
// and other WebKit-based browsers that don't ship WebM in MediaRecorder.
// Order matters: the first supported entry wins.
const PREFERRED_MIMES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/mp4;codecs=mp4a.40.2',
  'audio/mp4',
];

// Return 'audio/webm' or 'audio/mp4' (family prefix only) given any MIME
// string — matches the backend's `_mime_family` so resume passes round-trip.
const mimeFamily = (m) => (m || '').split(';', 1)[0].trim().toLowerCase();

// INTRODUCED HEURISTIC: a recorder that hands over no audio for the time of
// three chunks (45 s) is taken as failed and replaced.
const SILENT_CHUNKS = 3;
// INTRODUCED HEURISTIC: speech lost while a recorder was replaced is told
// from 5 s on.
const TELL_LOST_FROM_MS = 5000;
// INTRODUCED HEURISTIC: after a long silence, audio of less than a third of
// the size that time needs at the recorder's rate means that the time was
// not recorded. (The rate varies: quiet passages are smaller.)
const RECORDED_SHARE = 1 / 3;
// A recorder's error is followed by its last audio and a stop event. One
// that sends no stop event is replaced after this time.
const STOP_EVENT_WAIT_MS = 1000;
// INTRODUCED HEURISTIC: a microphone that is not granted within 5 s after a
// failure counts as refused (iOS keeps the request open while the page is
// hidden): the recording is held paused, and that is told.
const REPLACE_WAIT_MS = 5000;
// INTRODUCED HEURISTIC: a recorder that is stopped gives its last sound within
// some milliseconds. One that says nothing is waited for no longer than this.
const CUT_WITHIN_MS = 2000;

/**
 * useStreamingMediaRecorder hook for recording audio with real-time chunk emission.
 *
 * This hook uses MediaRecorder with timeslice to emit audio chunks at regular intervals
 * (default 5 minutes), enabling real-time transcription while still recording.
 *
 * Returns status, mediaBlob (final), chunks array, duration, and control functions.
 */
export function useStreamingMediaRecorder({
  chunkIntervalMs = 15 * 1000, // 15 seconds default — frequent uploads for safety
  onChunkReady = null, // Callback when a chunk is ready: (blob, chunkIndex) => void
  // Callback when the recording is held paused although nobody pressed
  // Pause: 'microphone' (the OS took it, #245) or 'recorder' (the browser's
  // recorder failed and could not be started again). Also when Resume was
  // pressed and the microphone was refused: 'resume'.
  onInterruption = null,
  // Callback when a failed recorder was replaced and speech was lost
  // meanwhile: (seconds) => void. The recording goes on.
  onGap = null,
  // Callback when a failed recorder was replaced: (stream) => void, the
  // microphone's new stream, for whoever listens to it as well (a live
  // conversation, call/session.js).
  onNewStream = null,
} = {}) {
  const [status, setStatus] = useState('idle'); // 'idle' | 'recording' | 'paused' | 'recorded'
  const [mediaBlob, setMediaBlob] = useState(null); // Final combined blob
  const [mediaUrl, setMediaUrl] = useState('');
  const [duration, setDuration] = useState(0);
  const [chunkCount, setChunkCount] = useState(0);
  const [error, setError] = useState(null);
  const [interrupted, setInterrupted] = useState(false); // UI mirror of interruptedRef

  const recorderRef = useRef(null);
  const streamRef = useRef(null);
  const startTimeRef = useRef(null);
  const chunksRef = useRef([]); // All chunks for final assembly
  const chunkIndexRef = useRef(0);
  const durationIntervalRef = useRef(null);
  const stopResolveRef = useRef(null); // Resolve fn for the stop promise
  const dataAvailableFiredRef = useRef(false); // Track if ondataavailable ran during stop
  const lifecycleCleanupRef = useRef(null); // #88 visibility/pagehide listeners
  const trackCleanupRef = useRef(null); // #88 mic-track mute/ended listeners
  const interruptedRef = useRef(false); // #88 mic taken by the OS (phone call / lock screen)
  const userStopRef = useRef(false); // A user-initiated stop is in flight
  const durationOffsetMsRef = useRef(0); // ms of audio recorded before this session (resume)
  const pausedAtRef = useRef(null); // Timestamp when paused
  const totalPausedMsRef = useRef(0); // Accumulated paused duration
  const mimeTypeRef = useRef(null); // Active recorder's mimeType (so non-state callbacks like getPartialBlob can read it)
  const onInterruptionRef = useRef(onInterruption);
  onInterruptionRef.current = onInterruption;
  const resumingRef = useRef(false); // Re-entrancy guard for resumeRecording
  const pendingResumeRef = useRef(false); // Resume requested while page hidden (lock screen)
  const onGapRef = useRef(onGap);
  onGapRef.current = onGap;
  const onNewStreamRef = useRef(onNewStream);
  onNewStreamRef.current = onNewStream;
  const audioRef = useRef(true); // What is asked of the microphone (getUserMedia's `audio`)
  const mutedRef = useRef(false); // The recording goes on in silence (setMuted)
  const cuttingRef = useRef(null); // The cut under way (cutRecording)
  // The audio the running recorder handed over: when the last of it came
  // (its start before the first), its size, and the time it covers.
  const handedRef = useRef({ at: 0, bytes: 0, ms: 0 });
  // The running recorder failed: { since, bytes }, the time of its last
  // audio before that and the size of what it still handed over after.
  const failedRef = useRef(null);
  // The failed recorder's replacement under way (an object of its own, so
  // that Pause, Stop and reset can call it off), and how many replacements
  // came since the last audio.
  const replacingRef = useRef(null);
  const replacementsRef = useRef(0);
  const unmountedRef = useRef(false);
  const stoppingRef = useRef(null); // The last stop (stopRecording)
  const runRef = useRef(0); // Counts the recordings

  // Mark the recording as held without the person's doing. The
  // onInterruption callback fires once per interruption episode (mute and
  // the ended/onstop that often follows it must not double-alert); the
  // episode ends when resume/stop/reset clears interruptedRef.
  const markInterrupted = useCallback((reason = 'microphone') => {
    const firstSignal = !interruptedRef.current;
    interruptedRef.current = true;
    setInterrupted(true);
    if (firstSignal && onInterruptionRef.current) {
      onInterruptionRef.current(reason);
    }
  }, []);

  // Clean up on unmount
  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      // The recorder still hands over its last audio and stops, now that
      // its microphone is released: not an interruption.
      unmountedRef.current = true;
      replacingRef.current = null;
      if (durationIntervalRef.current) {
        clearInterval(durationIntervalRef.current);
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach(track => track.stop());
      }
    };
  }, []);

  // Tell the rest of the app a recording is in progress (recording or
  // paused), so dialogs that open on their own wait (#599).
  const activityIdRef = useRef(null);
  if (activityIdRef.current === null) activityIdRef.current = {};
  useEffect(() => {
    const id = activityIdRef.current;
    setRecordingActive(id, status === 'recording' || status === 'paused');
  }, [status]);
  useEffect(() => {
    const id = activityIdRef.current;
    return () => setRecordingActive(id, false);
  }, []);

  const resetRecording = useCallback(() => {
    // Clean up previous recording
    if (lifecycleCleanupRef.current) {
      lifecycleCleanupRef.current();
      lifecycleCleanupRef.current = null;
    }
    if (trackCleanupRef.current) {
      trackCleanupRef.current();
      trackCleanupRef.current = null;
    }
    if (mediaUrl) {
      URL.revokeObjectURL(mediaUrl);
    }
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop();
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop());
    }
    if (durationIntervalRef.current) {
      clearInterval(durationIntervalRef.current);
      durationIntervalRef.current = null;
    }

    recorderRef.current = null;
    streamRef.current = null;
    failedRef.current = null;
    replacingRef.current = null;
    replacementsRef.current = 0;
    chunksRef.current = [];
    chunkIndexRef.current = 0;
    pausedAtRef.current = null;
    totalPausedMsRef.current = 0;
    mimeTypeRef.current = null;
    interruptedRef.current = false;
    userStopRef.current = false;
    durationOffsetMsRef.current = 0;
    pendingResumeRef.current = false;
    mutedRef.current = false;
    cuttingRef.current = null;
    stoppingRef.current = null;
    runRef.current += 1;
    setInterrupted(false);
    setMediaBlob(null);
    setMediaUrl('');
    setDuration(0);
    setChunkCount(0);
    setError(null);
    setStatus('idle');
  }, [mediaUrl]);

  // The recording is over: the preview blob, its length, the microphone off.
  const finish = useCallback((mimeType, stream) => {
    if (lifecycleCleanupRef.current) {
      lifecycleCleanupRef.current();
      lifecycleCleanupRef.current = null;
    }
    if (trackCleanupRef.current) {
      trackCleanupRef.current();
      trackCleanupRef.current = null;
    }
    if (pausedAtRef.current) {
      totalPausedMsRef.current += Date.now() - pausedAtRef.current;
      pausedAtRef.current = null;
    }
    // A stop event that comes after this is not a failure.
    if (recorderRef.current) {
      recorderRef.current.onstop = null;
      recorderRef.current.onerror = null;
    }
    // Combine all chunks into final blob
    const blob = new Blob(chunksRef.current, { type: mimeType });
    const url = URL.createObjectURL(blob);
    setMediaBlob(blob);
    setMediaUrl(url);

    const ms = Date.now() - startTimeRef.current - totalPausedMsRef.current + durationOffsetMsRef.current;
    setDuration(ms / 1000);
    setStatus('recorded');
    userStopRef.current = false;
    interruptedRef.current = false;
    setInterrupted(false);
    failedRef.current = null;
    replacingRef.current = null;

    // Stop duration tracking
    if (durationIntervalRef.current) {
      clearInterval(durationIntervalRef.current);
      durationIntervalRef.current = null;
    }

    // Stop all tracks
    if (stream) stream.getTracks().forEach(track => track.stop());
  }, []);

  // A recorder that stopped by itself (recorderStopped), for the functions
  // defined before it.
  const recorderStoppedRef = useRef(null);

  // The running recorder failed: it said so, or it hands nothing over. What
  // it still holds comes with its stop event; recorderStopped goes on there.
  const recorderFailed = useCallback((mediaRecorder, stream) => {
    if (recorderRef.current !== mediaRecorder || failedRef.current
        || userStopRef.current) return;
    const failure = { since: handedRef.current.at, bytes: 0 };
    failedRef.current = failure;
    try {
      if (mediaRecorder.state !== 'inactive') mediaRecorder.stop();
    } catch (e) { /* already dead */ }
    setTimeout(() => {
      if (failedRef.current === failure) recorderStoppedRef.current?.(mediaRecorder, stream);
    }, STOP_EVENT_WAIT_MS);
  }, []);

  // Wire ondataavailable/onstop/onerror on a recorder instance. Shared by the
  // initial start and the interruption re-acquire path (#88) so both
  // recorders behave identically. Every handler guards on
  // recorderRef.current so a stale recorder (replaced by reset or
  // re-acquire) can't emit chunks into the wrong session or clobber UI
  // state after teardown.
  const wireRecorder = useCallback((mediaRecorder, stream) => {
    handedRef.current = { at: Date.now(), bytes: 0, ms: 0 };
    // MediaRecorder with a timeslice emits format-specific fragments
    // of one continuous stream — only chunk 0 has the init prefix
    // (Matroska EBML/Segment/Tracks for WebM, ftyp+moov for fMP4);
    // chunks 1+ are header-less fragment bodies whose timestamps are
    // absolute to the original recording. Per the respective byte-stream
    // formats, those fragments concatenated in order as raw bytes form
    // exactly one valid file. So we upload each blob verbatim and let
    // the backend do the binary concat + a single remux pass to rewrite
    // duration metadata.
    mediaRecorder.ondataavailable = (e) => {
      if (recorderRef.current !== mediaRecorder) {
        // Stale recorder — drop the data, but never strand a pending stop.
        if (stopResolveRef.current) {
          stopResolveRef.current();
          stopResolveRef.current = null;
        }
        return;
      }
      const recorderState = recorderRef.current?.state || 'unknown';
      console.log(`[StreamingRecorder] ondataavailable fired: size=${e.data?.size || 0}, recorderState=${recorderState}, timeSinceStart=${Date.now() - startTimeRef.current}ms`);

      dataAvailableFiredRef.current = true;

      if (e.data && e.data.size > 0) {
        chunksRef.current.push(e.data);
        const now = Date.now();
        const passed = now - handedRef.current.at;
        // The first audio after a long silence (the page did not run).
        if (passed > SILENT_CHUNKS * chunkIntervalMs) recorderFailed(mediaRecorder, stream);
        if (failedRef.current) {
          failedRef.current.bytes += e.data.size;
        } else {
          replacementsRef.current = 0;
          handedRef.current = {
            at: now,
            bytes: handedRef.current.bytes + e.data.size,
            ms: handedRef.current.ms + passed,
          };
        }

        if (onChunkReady) {
          const chunkIndex = chunkIndexRef.current;
          chunkIndexRef.current += 1;
          setChunkCount(prev => prev + 1);

          console.log(`[StreamingRecorder] Chunk ${chunkIndex} ready: size=${e.data.size}, totalChunks=${chunksRef.current.length}`);
          onChunkReady(e.data, chunkIndex);
        }
      } else {
        console.warn(`[StreamingRecorder] ondataavailable with empty data: size=${e.data?.size}, recorderState=${recorderState}`);
      }

      if (stopResolveRef.current) {
        stopResolveRef.current();
        stopResolveRef.current = null;
      }
    };

    mediaRecorder.onstop = () => {
      if (recorderRef.current !== mediaRecorder) return;

      // #88: the recorder can stop on its own when the OS takes the mic
      // for good (track 'ended' — phone call / lock screen, esp. iOS).
      // That is an interruption, not a user stop (user stops set
      // userStopRef first): hold the session paused so the user can
      // resume with a re-acquired mic instead of finalizing half-dead.
      const track = stream.getAudioTracks()[0];
      const trackDied = interruptedRef.current
        || (track && track.readyState === 'ended');
      if (trackDied && !userStopRef.current) {
        if (unmountedRef.current) return;
        console.log('[StreamingRecorder] onstop from mic interruption — holding paused for resume');
        markInterrupted();
        stream.getTracks().forEach(t => t.stop());
        if (!pausedAtRef.current) pausedAtRef.current = Date.now();
        setStatus('paused');
        return;
      }
      // Nobody pressed Stop and the microphone is there: the browser's
      // recorder gave up.
      if (!userStopRef.current) {
        recorderStoppedRef.current?.(mediaRecorder, stream);
        return;
      }

      console.log(`[StreamingRecorder] onstop fired: totalChunks=${chunksRef.current.length}, chunkIndex=${chunkIndexRef.current}`);
      finish(mediaRecorder.mimeType, stream);

      // Fallback: if ondataavailable didn't fire (no data to emit),
      // resolve the stop promise here so stopStreaming doesn't hang.
      // When ondataavailable DID fire, it resolves the promise itself
      // after its async work completes — so we skip this.
      if (stopResolveRef.current && !dataAvailableFiredRef.current) {
        console.log('[StreamingRecorder] onstop resolving stop promise (no ondataavailable)');
        stopResolveRef.current();
        stopResolveRef.current = null;
      }
    };

    mediaRecorder.onerror = (e) => {
      if (recorderRef.current !== mediaRecorder) return;
      console.error('MediaRecorder error:', e);
      setError(e.error?.message || 'Recording error');
      recorderFailed(mediaRecorder, stream);
    };
  }, [onChunkReady, markInterrupted, chunkIntervalMs, recorderFailed, finish]);

  // #88: watch the mic track for OS-level interruption (phone call, lock
  // screen). 'mute' = capture suspended (may or may not come back);
  // 'ended' = gone for good. Either way the recorder would keep
  // "recording" silence with the timer climbing, so flush what's buffered
  // and auto-pause. Deliberately NO auto-resume on 'unmute' — the user
  // resumes explicitly (lock-screen play button), and resumeRecording
  // re-acquires the mic if the track died.
  const watchTrack = useCallback((mediaRecorder, stream) => {
    const track = stream.getAudioTracks()[0];
    if (!track) return;
    const onInterruption = (e) => {
      if (recorderRef.current !== mediaRecorder) return;
      if (mediaRecorder.state === 'recording') {
        console.log(`[StreamingRecorder] Mic track ${e.type} (phone call / lock screen) — auto-pausing`);
        markInterrupted();
        // Flush buffered audio through the normal upload path first —
        // same mechanism as a user pause.
        try { mediaRecorder.requestData(); } catch (err) { /* no-op */ }
        try { mediaRecorder.pause(); } catch (err) { /* no-op */ }
        if (!pausedAtRef.current) pausedAtRef.current = Date.now();
        setStatus('paused');
      } else if (e.type === 'ended') {
        // Already paused (or auto-stopped): mark the track dead so resume
        // knows to re-acquire rather than resume into silence. State only,
        // no alert — a user-paused session isn't losing content.
        interruptedRef.current = true;
        setInterrupted(true);
      }
    };
    track.addEventListener('mute', onInterruption);
    track.addEventListener('ended', onInterruption);
    trackCleanupRef.current = () => {
      track.removeEventListener('mute', onInterruption);
      track.removeEventListener('ended', onInterruption);
    };
  }, [markInterrupted]);

  // startingChunkIndex: offset for chunk numbering when resuming an interrupted session
  // durationOffset: seconds of audio already recorded before this session
  // forceMimeFamily: 'audio/webm' or 'audio/mp4' — required for resume; the
  //   recorder must match the family chunk 0 was uploaded with, otherwise
  //   the server rejects subsequent chunks with mime_mismatch.
  // audio: what is asked of the microphone, when more than sound (a live
  //   conversation listens to the same stream; call/microphone.js).
  const startRecording = useCallback(async ({
    startingChunkIndex = 0,
    durationOffset = 0,
    forceMimeFamily = null,
    audio = true,
  } = {}) => {
    resetRecording();
    audioRef.current = audio;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      const err = new Error('MediaDevices API not supported');
      setError(err.message);
      throw err;
    }

    if (typeof MediaRecorder === 'undefined') {
      const err = new Error('MediaRecorder API is not available in this browser. Please update your browser or operating system.');
      err.name = 'NotSupportedError';
      setError(err.message);
      throw err;
    }

    // Capture the codec capability matrix + UA for diagnostics — same log
    // that confirmed user 50's iOS-18.0-Safari case in the field.
    const codecSupport = {
      webm: MediaRecorder.isTypeSupported('audio/webm'),
      webmOpus: MediaRecorder.isTypeSupported('audio/webm;codecs=opus'),
      mp4: MediaRecorder.isTypeSupported('audio/mp4'),
      mp4Aac: MediaRecorder.isTypeSupported('audio/mp4;codecs=mp4a.40.2'),
    };

    // Permanent debug knob: ?force_mime=mp4 or ?force_mime=webm constrains
    // the negotiation to a single family. Useful for asking any user to
    // reproduce a specific codec path without code changes (e.g. exercising
    // the MP4 path on a WebM-supporting browser to validate the server-side
    // pipeline). No effect unless the param is present, so it can't be
    // triggered by accident in production. Resume paths (forceMimeFamily
    // branch below) ignore this since the session's family is already
    // locked by chunk 0.
    const forced = new URLSearchParams(window.location.search).get('force_mime');

    let chosenMime;
    if (forceMimeFamily) {
      // Resume path: the session's family is fixed by chunk 0. Refuse if
      // this browser can't record it — same behavior as a fresh start
      // hitting an unsupported environment.
      if (!MediaRecorder.isTypeSupported(forceMimeFamily)) {
        console.log('[StreamingRecorder] Codec support:', codecSupport, 'forceMimeFamily:', forceMimeFamily, 'forced:', forced, 'UA:', navigator.userAgent);
        const err = new Error(
          `Resumed session uses ${forceMimeFamily}, which this browser cannot record. (Detected codecs: ${JSON.stringify(codecSupport)})`
        );
        err.name = 'NotSupportedError';
        setError(err.message);
        throw err;
      }
      // Prefer a codec-qualified entry that shares the family for explicit
      // codec selection; fall back to family-only if none qualified.
      chosenMime =
        PREFERRED_MIMES.find(
          (m) => m.startsWith(forceMimeFamily + ';') && MediaRecorder.isTypeSupported(m),
        ) || forceMimeFamily;
    } else {
      let preferred = PREFERRED_MIMES;
      if (forced === 'mp4') {
        preferred = PREFERRED_MIMES.filter((m) => m.startsWith('audio/mp4'));
      } else if (forced === 'webm') {
        preferred = PREFERRED_MIMES.filter((m) => m.startsWith('audio/webm'));
      }
      chosenMime = preferred.find((m) => MediaRecorder.isTypeSupported(m));
      if (!chosenMime) {
        console.log('[StreamingRecorder] Codec support:', codecSupport, 'forced:', forced, 'UA:', navigator.userAgent);
        const err = new Error(
          forced
            ? `Forced mime '${forced}' is not supported by this browser. (Detected codecs: ${JSON.stringify(codecSupport)})`
            : `This browser cannot record in any supported audio format. (Detected codecs: ${JSON.stringify(codecSupport)})`
        );
        err.name = 'NotSupportedError';
        setError(err.message);
        throw err;
      }
    }

    console.log('[StreamingRecorder] Codec support:', codecSupport, 'chosen:', chosenMime, 'forced:', forced, 'UA:', navigator.userAgent);

    // Pre-check the microphone permission where the Permissions API is
    // available. On some platforms (notably Android Chrome) a previously
    // denied permission makes getUserMedia reject silently/inconsistently or
    // hang; querying first lets us fail fast with an unambiguous
    // NotAllowedError so the caller surfaces a clear "permission denied"
    // toast instead of a stuck "recording" state. Wrapped in try/catch so
    // browsers that don't support permissions.query (or the 'microphone'
    // name) simply fall through to getUserMedia as before.
    try {
      if (navigator.permissions?.query) {
        const permStatus = await navigator.permissions.query({ name: 'microphone' });
        if (permStatus?.state === 'denied') {
          const permErr = new Error('Microphone permission is denied.');
          permErr.name = 'NotAllowedError';
          throw permErr;
        }
      }
    } catch (permCheckErr) {
      // Re-throw our own denial; swallow unsupported-query errors so we still
      // attempt getUserMedia (the source of truth for the prompt/grant flow).
      if (permCheckErr?.name === 'NotAllowedError') {
        console.error('Microphone permission denied (permissions.query):', permCheckErr);
        setError(permCheckErr.message);
        throw permCheckErr;
      }
      console.log('[StreamingRecorder] permissions.query unavailable or failed; falling through to getUserMedia:', permCheckErr?.message);
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio });
      if (unmountedRef.current) {
        // The screen was left while the browser asked for the microphone.
        stream.getTracks().forEach(track => track.stop());
        throw new Error('The screen was left');
      }
      streamRef.current = stream;

      const options = { mimeType: chosenMime };
      const mediaRecorder = new MediaRecorder(stream, options);
      console.log('[StreamingRecorder] MediaRecorder constructed:', { requested: chosenMime, actual: mediaRecorder.mimeType, family: mimeFamily(mediaRecorder.mimeType) });
      recorderRef.current = mediaRecorder;
      mimeTypeRef.current = mediaRecorder.mimeType;
      chunksRef.current = [];
      chunkIndexRef.current = startingChunkIndex;

      wireRecorder(mediaRecorder, stream);
      watchTrack(mediaRecorder, stream);

      startTimeRef.current = Date.now();
      totalPausedMsRef.current = 0;
      pausedAtRef.current = null;
      interruptedRef.current = false;
      userStopRef.current = false;
      durationOffsetMsRef.current = durationOffset * 1000;

      // Start recording with timeslice for chunked output
      // #88: flush the in-flight timeslice when the page is about to be
      // hidden or unloaded (phone call, lock screen, tab switch, kill).
      // requestData() emits the buffered audio through the normal
      // ondataavailable → upload path while the page can still run JS;
      // the upload layer adds a sendBeacon fallback for dying pages.
      const lifecycleFlush = () => {
        if (recorderRef.current
            && recorderRef.current.state === 'recording') {
          console.log('[StreamingRecorder] Lifecycle flush (visibility/pagehide)');
          try { recorderRef.current.requestData(); } catch (e) { /* no-op */ }
        }
      };
      const onVisibility = () => {
        if (document.visibilityState === 'hidden') lifecycleFlush();
      };
      window.addEventListener('pagehide', lifecycleFlush);
      document.addEventListener('visibilitychange', onVisibility);
      lifecycleCleanupRef.current = () => {
        window.removeEventListener('pagehide', lifecycleFlush);
        document.removeEventListener('visibilitychange', onVisibility);
      };

      // The timeslice parameter makes ondataavailable fire at the specified interval
      mediaRecorder.start(chunkIntervalMs);
      setStatus('recording');
      setDuration(durationOffset);

      // Start duration tracking (subtracts paused time from elapsed)
      durationIntervalRef.current = setInterval(() => {
        const running = recorderRef.current;
        if (running?.state === 'recording'
            && Date.now() - handedRef.current.at > SILENT_CHUNKS * chunkIntervalMs) {
          console.warn('[StreamingRecorder] No audio from the recorder — replacing it');
          recorderFailed(running, streamRef.current);
        }
        if (startTimeRef.current && !pausedAtRef.current && !failedRef.current) {
          const elapsed = Date.now() - startTimeRef.current - totalPausedMsRef.current + durationOffsetMsRef.current;
          setDuration(elapsed / 1000);
        }
      }, 1000);

    } catch (err) {
      console.error('Error accessing microphone:', err);
      setError(err.message);
      // Preserve the permission-denial identity when rethrowing so the
      // parent's onError handler maps it to the right toast. Some browsers
      // use the legacy 'PermissionDeniedError' name; normalize both to a
      // rethrown error whose .name survives (a plain `throw err` already
      // preserves it, but guard against any environment that strips it).
      if (err && (err.name === 'NotAllowedError' || err.name === 'PermissionDeniedError')) {
        const permErr = new Error(err.message || 'Microphone permission is denied.');
        permErr.name = err.name;
        throw permErr;
      }
      throw err;
    }
  }, [resetRecording, chunkIntervalMs, wireRecorder, watchTrack, recorderFailed]);

  const pauseRecording = useCallback(() => {
    if (replacingRef.current) {
      // Between two recorders: nothing records now, and none shall start.
      replacingRef.current = null;
      setStatus('paused');
      return;
    }
    if (recorderRef.current && recorderRef.current.state === 'recording') {
      // Flush buffered audio as a chunk before pausing, so it gets uploaded
      // and transcribed into the draft. Protects against tab kills during
      // long pauses — the audio is safe on the server even if the tab dies.
      recorderRef.current.requestData();
      recorderRef.current.pause();
      pausedAtRef.current = Date.now();
      setStatus('paused');
    }
  }, []);

  // Take the microphone again and record on with a fresh recorder instead of
  // *rec*. Its first chunk carries its own init segment; the server detects
  // init-bearing chunks at N>0 and splits transcription into subsessions
  // (#124), so chunk numbering simply continues. (chunksRef then spans two
  // container streams — the local preview blob may only play up to the
  // boundary; the server-side merge is canonical.) Resolves false, with the
  // microphone released, when *stillWanted* says no once it is granted.
  // Rejects when it is refused, everything left as it was.
  const recordOn = useCallback(async (rec, stillWanted) => {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: audioRef.current });
    if (unmountedRef.current || recorderRef.current !== rec || !stillWanted()) {
      stream.getTracks().forEach(t => t.stop());
      return false;
    }
    // Detach + release the dead recorder/stream only once the new mic
    // is granted, so a failed re-acquire leaves the paused state intact.
    if (trackCleanupRef.current) {
      trackCleanupRef.current();
      trackCleanupRef.current = null;
    }
    const oldStream = streamRef.current;
    rec.ondataavailable = null;
    rec.onstop = null;
    rec.onerror = null;
    // Its last sound won't come any more: nobody is to wait for it.
    if (stopResolveRef.current) {
      stopResolveRef.current();
      stopResolveRef.current = null;
    }
    try {
      if (rec.state !== 'inactive') rec.stop();
    } catch (e) { /* already dead */ }
    if (oldStream) oldStream.getTracks().forEach(t => t.stop());

    streamRef.current = stream;
    if (mutedRef.current) stream.getAudioTracks().forEach((t) => { t.enabled = false; });
    const mediaRecorder = new MediaRecorder(
      stream,
      mimeTypeRef.current ? { mimeType: mimeTypeRef.current } : undefined
    );
    recorderRef.current = mediaRecorder;
    wireRecorder(mediaRecorder, stream);
    watchTrack(mediaRecorder, stream);
    mediaRecorder.start(chunkIntervalMs);

    if (pausedAtRef.current) {
      totalPausedMsRef.current += Date.now() - pausedAtRef.current;
      pausedAtRef.current = null;
    }
    failedRef.current = null;
    replacingRef.current = null;
    interruptedRef.current = false;
    setInterrupted(false);
    setError(null);
    setStatus('recording');
    return true;
  }, [wireRecorder, watchTrack, chunkIntervalMs]);

  // *mediaRecorder* stopped and nobody pressed Stop. A fresh one goes on at
  // once; speech lost meanwhile is told (onGap). When that fails, or fails
  // again before any audio came, the recording is held paused with the alert
  // and Resume, as when the OS takes the microphone.
  const recorderStopped = useCallback(async (mediaRecorder, stream) => {
    if (recorderRef.current !== mediaRecorder || unmountedRef.current
        || replacingRef.current || interruptedRef.current) return;
    if (userStopRef.current) {
      // Stop was pressed after the failure, and no stop event came.
      if (!failedRef.current) return;
      finish(mediaRecorder.mimeType, stream);
      stopResolveRef.current?.();
      stopResolveRef.current = null;
      return;
    }
    if (pausedAtRef.current) {
      // Paused by the person: Resume takes a fresh recorder in any case.
      failedRef.current = null;
      return;
    }
    const failed = failedRef.current || { since: handedRef.current.at, bytes: 0 };
    const { bytes, ms } = handedRef.current;
    const passed = Date.now() - failed.since;
    let lost = 0;
    if (failed.bytes === 0) {
      lost = passed;
    } else if (passed > SILENT_CHUNKS * chunkIntervalMs && bytes > 0) {
      const covered = failed.bytes * (ms / bytes);
      if (covered < passed * RECORDED_SHARE) lost = passed - covered;
    }
    // The shown length counts what was recorded.
    pausedAtRef.current = Date.now() - lost;

    const replacing = {};
    replacingRef.current = replacing;
    const hold = () => {
      // Paused, stopped or reset meanwhile: nothing more to do here.
      if (replacingRef.current !== replacing) return;
      replacingRef.current = null;
      if (streamRef.current) streamRef.current.getTracks().forEach(t => t.stop());
      setStatus('paused');
      markInterrupted('recorder');
    };
    if (replacementsRef.current > 0) {
      hold();
      return;
    }
    replacementsRef.current += 1;
    console.warn('[StreamingRecorder] The recorder stopped by itself — starting a fresh one');
    const timer = setTimeout(hold, REPLACE_WAIT_MS);
    try {
      const goesOn = await recordOn(mediaRecorder, () => replacingRef.current === replacing);
      if (goesOn && onNewStreamRef.current) onNewStreamRef.current(streamRef.current);
      if (goesOn && lost >= TELL_LOST_FROM_MS && onGapRef.current) {
        onGapRef.current(Math.round(lost / 1000));
      }
    } catch (err) {
      console.error('[StreamingRecorder] No fresh recorder:', err);
      setError(err.message || 'Recording error');
      hold();
    } finally {
      clearTimeout(timer);
    }
  }, [chunkIntervalMs, recordOn, markInterrupted, finish]);
  recorderStoppedRef.current = recorderStopped;

  const doResume = useCallback(async (rec) => {
    // Resume while actively recording, or once stopped, is a no-op;
    // otherwise we only get here from a paused recorder or one that stopped
    // by itself.
    if (rec.state === 'recording' || !pausedAtRef.current) return;

    // EVERY resume re-acquires the mic (#245 field-test rounds 3–5). A
    // paused recorder's capture dies silently on iOS — no 'mute', no
    // 'ended' — whenever the OS reclaims the audio session (phone call,
    // lock screen, or just a paused window that ran long enough), and it
    // can re-report the old track as live/unmuted afterwards. Every
    // shortcut that trusted track state resumed into recorded silence:
    // duration ticking, empty transcript. A fresh track cannot be stale;
    // the tiny cost is a subsession split server-side (#124).
    console.log('[StreamingRecorder] Resuming — re-acquiring microphone');
    try {
      replacementsRef.current = 0;
      await recordOn(rec, () => !!pausedAtRef.current);
    } catch (err) {
      // #245 field test: iOS refuses getUserMedia while the page is hidden
      // (screen locked) — a lock-screen play press can't re-acquire the mic
      // directly. Remember the request and complete it when the page becomes
      // visible again, so the recording resumes at unlock without another
      // press. (If getUserMedia HANGS instead of rejecting, the pending
      // promise itself resolves at unlock — both paths converge.)
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        console.log('[StreamingRecorder] Re-acquire blocked while hidden — deferring resume to visibility');
        pendingResumeRef.current = true;
        return;
      }
      // Stay paused — the user can retry resume, or stop and keep
      // everything recorded up to the interruption (already uploaded).
      console.error('[StreamingRecorder] Mic re-acquire failed:', err);
      setError(err.message || 'Could not re-acquire microphone');
      if (onInterruptionRef.current) onInterruptionRef.current('resume');
    }
  }, [recordOn]);

  const resumeRecording = useCallback(async () => {
    const rec = recorderRef.current;
    if (!rec) return;
    // Re-entrancy guard: a lock-screen play press can arrive while a prior
    // re-acquire's getUserMedia is still pending (iOS defers it until the
    // page is visible) — a second concurrent re-acquire would double-start
    // recorders into the same session.
    if (resumingRef.current) return;
    resumingRef.current = true;
    try {
      await doResume(rec);
    } finally {
      resumingRef.current = false;
    }
  }, [doResume]);

  // Complete a lock-screen-requested resume once the page is visible again.
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      if (!pendingResumeRef.current) return;
      pendingResumeRef.current = false;
      console.log('[StreamingRecorder] Page visible — completing deferred resume');
      resumeRecording();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [resumeRecording]);

  const stopNow = useCallback(async () => {
    if (cuttingRef.current) await cuttingRef.current;
    const state = recorderRef.current?.state;
    if (recorderRef.current && (state === 'recording' || state === 'paused')) {
      // If paused, accumulate final pause duration before stopping
      if (state === 'paused' && pausedAtRef.current) {
        totalPausedMsRef.current += Date.now() - pausedAtRef.current;
        pausedAtRef.current = null;
      }
      console.log(`[StreamingRecorder] stopRecording called: chunksRef.length=${chunksRef.current.length}, chunkIndex=${chunkIndexRef.current}`);
      // Returns a promise that resolves when the final ondataavailable handler
      // has completed (including onChunkReady which enqueues the upload).
      // This lets stopStreaming await it instead of guessing with a timeout.
      return new Promise((resolve) => {
        dataAvailableFiredRef.current = false;
        stopResolveRef.current = resolve;
        // Mark this as a USER stop so onstop finalizes normally even when
        // the mic track died mid-session (#88 interruption handling).
        userStopRef.current = true;
        // A stop supersedes any resume still deferred to visibility.
        pendingResumeRef.current = false;
        // stop() fires a final ondataavailable with all remaining data, then onstop.
        // Do NOT call requestData() before stop() — it creates a race condition
        // where the final chunk's ondataavailable may not fire reliably.
        recorderRef.current.stop();
      });
    }
    if (recorderRef.current && pausedAtRef.current) {
      // Held, or between two recorders: there is nothing left to record, and
      // everything it gave is handed over.
      pendingResumeRef.current = false;
      finish(recorderRef.current.mimeType, streamRef.current);
    } else if (recorderRef.current && failedRef.current) {
      // It just failed: its last audio and its stop event are on their way.
      return new Promise((resolve) => {
        dataAvailableFiredRef.current = false;
        stopResolveRef.current = resolve;
        userStopRef.current = true;
      });
    }
    return Promise.resolve();
  }, [finish]);

  // A live conversation stops the recorder, and then the recording that has to
  // answer does: that one waits for the same last sound, or its count of the
  // chunks would miss it, and the server would refuse it. One that has waited
  // stops only the recording it was for, not the next one.
  const stopRecording = useCallback(() => {
    const before = stoppingRef.current;
    const run = runRef.current;
    const stopping = before
      ? before.then(() => (run === runRef.current ? stopNow() : undefined))
      : stopNow();
    stoppingRef.current = stopping;
    return stopping;
  }, [stopNow]);

  // What a live conversation needs of the recording that runs along with it
  // (useStreamingTranscription, `along`).
  const getStream = useCallback(() => streamRef.current, []);
  // The microphone was lost: ask for one again and go on in the same session.
  // Rejects when there is none; the recording then stays as it was.
  const reacquire = useCallback(async () => {
    if (cuttingRef.current) await cuttingRef.current;
    replacementsRef.current = 0;
    if (!await recordOn(recorderRef.current, () => true)) {
      throw new Error('The recording is over');
    }
  }, [recordOn]);
  // What was recorded so far goes out as a chunk, and the recorder is started
  // again: the next chunk is a stream of its own (as after a resume, #124), so
  // that it can be read without the chunks before it. (A piece that a running
  // recorder gives out begins in the middle of a WebM cluster, and without its
  // beginning everything up to the next cluster is lost, up to 15 s.) Resolves
  // to the number of the chunk that comes next.
  const cutRecording = useCallback(() => {
    if (cuttingRef.current) return cuttingRef.current;
    const old = recorderRef.current;
    const stream = streamRef.current;
    if (!old || old.state !== 'recording' || !stream) {
      return Promise.resolve(chunkIndexRef.current);
    }
    let fresh;
    try {
      fresh = new MediaRecorder(stream, { mimeType: mimeTypeRef.current });
      wireRecorder(fresh, stream);
      // Both hear the same for a moment: nothing falls between them.
      fresh.start(chunkIntervalMs);
    } catch (e) {
      // Not cut: a word twice is better than a word lost.
      console.warn('[StreamingRecorder] The recorder could not be started again', e);
      return Promise.resolve(chunkIndexRef.current);
    }
    const cutting = new Promise((resolve) => {
      let timer = null;
      const goOn = () => {
        clearTimeout(timer);
        if (cuttingRef.current === cutting) cuttingRef.current = null;
        if (recorderRef.current === old) {
          recorderRef.current = fresh;
          // A failure of the one that is gone is none of this one's.
          failedRef.current = null;
          if (trackCleanupRef.current) trackCleanupRef.current();
          trackCleanupRef.current = null;
          watchTrack(fresh, stream);
          // The microphone went away in that moment.
          if (fresh.state === 'inactive') fresh.onstop();
        } else {
          // Reset or asked for again meanwhile: this one is nobody's.
          try { fresh.stop(); } catch (e) { /* already over */ }
        }
        resolve(chunkIndexRef.current);
      };
      // Its last sound comes before this (ondataavailable).
      old.onstop = goOn;
      timer = setTimeout(goOn, CUT_WITHIN_MS);
    });
    cuttingRef.current = cutting;
    try { old.stop(); } catch (e) { old.onstop(); }
    return cutting;
  }, [chunkIntervalMs, wireRecorder, watchTrack]);
  // The recording goes on, in silence.
  const setMuted = useCallback((on) => {
    mutedRef.current = on;
    if (streamRef.current) {
      streamRef.current.getAudioTracks().forEach((t) => { t.enabled = !on; });
    }
  }, []);

  // Get the total chunk count including any offset from resumed sessions
  const getTotalChunks = useCallback(() => {
    return chunkIndexRef.current;
  }, []);

  // Get a partial blob from chunks recorded so far (for download during recording)
  const getPartialBlob = useCallback(() => {
    if (chunksRef.current.length === 0) return null;
    return new Blob(chunksRef.current, { type: mimeTypeRef.current || 'audio/webm' });
  }, []);

  return {
    status,
    mediaBlob,
    mediaUrl,
    duration,
    chunkCount,
    error,
    interrupted,
    startRecording,
    stopRecording,
    pauseRecording,
    resumeRecording,
    resetRecording,
    getTotalChunks,
    getPartialBlob,
    getStream,
    cutRecording,
    setMuted,
    reacquire,
    chunkIntervalMs,
  };
}
