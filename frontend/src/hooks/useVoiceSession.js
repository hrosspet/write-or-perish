import { useState, useCallback, useRef, useEffect } from 'react';
import { useStreamingTranscription } from './useStreamingTranscription';
import { useLongRecordingWarning } from './useLongRecordingWarning';
import { useAsyncTaskPolling } from './useAsyncTaskPolling';
import { useLlmTaskWarnings } from './useLlmTaskWarnings';
import { useTTSStreamSSE } from './useSSE';
import { useLiveCall } from './useLiveCall';
import { createClosing } from '../call/closing';
import { useAudio } from '../contexts/AudioContext';
import { useMediaSession } from './useMediaSession';
import { useOnlineStatus } from './useOnlineStatus';
import { useToast } from '../contexts/ToastContext';
import api from '../api';
import * as voiceTiming from '../utils/voiceTiming';
import { isAiUsageRefusedError, aiUsageRefusalScope } from '../utils/aiUsage';
import { isSubscriptionRequiredError } from '../utils/subscription';
import {
  THREAD_TOO_LONG_CODE, isThreadTooLong, primeSpeech,
  soundThenSay, stopSpeaking,
} from '../utils/threadLength';
import { isApprovalPendingError } from '../utils/toolApprovals';
import {
  AI_USAGE_REFUSAL, APPROVAL_REFUSAL, LENGTH_REFUSAL, REFUSAL_SENTENCES,
  SPEND_CAP_REFUSAL, isAccessEndedRefusal,
} from '../utils/spokenRefusal';
import { isSpendCapError } from '../utils/spendCap';
import { onPageReturn } from '../utils/pageReturn';
import { playErrorSound } from '../utils/errorSound';
import isIOS from '../utils/isIOS';

// iOS devices can't autoplay audio regardless of warmup, and playing silent audio
// while the mic stream is active crashes Bluetooth headphones on multi-device setups.
// (utils/isIOS)

// #242 REST recovery pacing. iOS Safari suspends/kills in-flight XHRs and
// EventSources when the app backgrounds or the screen locks — often without
// firing any error event — so every step of the post-LLM delivery layer
// (the /tts POST, the SSE chunk stream) can be silently lost. The reconcile
// loop below checks REST truth at this cadence while a turn is undelivered.
const TTS_RECOVERY_POLL_MS = 7000;
// How long an armed /tts POST may stay silent (no 200/202 outcome, no SSE
// activity) before we assume the request was lost and re-fire it.
const TTS_TRIGGER_WATCHDOG_MS = 20000;
// INTRODUCED CONSTANT: how long a node that /tts-status reports completed
// is given to finish arriving by SSE before the stream counts as dead.
// The SSE reads the database once a second, so it can be that far behind
// /tts-status; closing it then lost the last chunk and all_complete. 3 s
// is that second plus network slack; not measured. Not applied when the
// page returns to the foreground: that is when iOS has most likely killed
// the stream, and a reconnect to a live one is harmless (it replays).
const TTS_SSE_CATCH_UP_MS = 3000;
// INTRODUCED CONSTANT: how long the end of a turn's audio waits for the
// answer on the approval announcement (Peter, 2026-11-12) before the queue
// ends without it. The answer is asked as soon as the reply is written, so
// it is usually in before the reply has been heard; only a clip being made
// for the first time, or a slow network, takes this long. Not measured.
const ANNOUNCEMENT_WAIT_MS = 5000;

// INTRODUCED CONSTANT: Record stands where Stop was, and is there again at once.
// The second tap of a double tap on Stop comes within this time of the first.
const RECORD_AFTER_STOP_MS = 600;

// Said when a live conversation ended by itself (docs/LIVE-CALL.md).
export const NOBODY_SPOKE_TEXT = 'Loore stopped listening because nobody had '
  + 'spoken for three minutes.';

// A refused turn's sentence, now (#651; see sayTurnRefusal in the hook):
// the error sound first only for the thread's length, as #648 built it.
const sayRefusalNow = (code) => soundThenSay(REFUSAL_SENTENCES[code],
  code === LENGTH_REFUSAL ? playErrorSound : null);

const absoluteUrl = (url) => (url.startsWith('http')
  ? url
  : `${process.env.REACT_APP_BACKEND_URL || ''}${url}`);

// Chapter title of a node whose audio starts before its text is complete
// (#367: spoken while written); replaced with the real one when it's done.
const STREAMED_CHAPTER_PLACEHOLDER = '…';

// Chapter label for a chain node: the node text's first words, cleaned of
// markdown furniture, cut at a word boundary.
const CHAPTER_TITLE_MAX = 44;
function chapterTitleFromContent(content) {
  const clean = (content || '')
    .replace(/[#*_`>[\]]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!clean) return null;
  if (clean.length <= CHAPTER_TITLE_MAX) return clean;
  const cut = clean.slice(0, CHAPTER_TITLE_MAX);
  return `${cut.slice(0, cut.lastIndexOf(' ') > 20 ? cut.lastIndexOf(' ') : CHAPTER_TITLE_MAX)}…`;
}

/**
 * Hook for voice conversation workflow.
 *
 * Manages the full cycle: recording → transcription → LLM → TTS playback.
 * VoicePage provides UI and workflow-specific logic via callbacks.
 *
 * @param {Object} options
 * @param {string} options.apiEndpoint - API path to post transcripts to ('/voice')
 * @param {string} options.ttsTitle - Label for the audio player
 * @param {Function} options.onLLMComplete - Called with (nodeId, content) when LLM response is ready
 * @param {Function} [options.onLLMFailed] - Called with (nodeId) once when the turn's reply failed: no reply is coming for this turn
 * @param {Function} [options.onCancelled] - Called when the user cancels a reply in progress, with the id of their message node (null if unknown): no reply is coming under it
 * @param {Function} [options.onEntrySaved] - Called once the server has confirmed it saved the user's recording as an entry, whether or not a reply follows (the reply can fail or be skipped)
 * @param {number|null} options.initialLlmNodeId - Resume in processing phase, polling this LLM node
 * @param {number|null} options.initialParentId - Resume in ready phase with thread parent pre-set
 * @param {string|null} [options.entry] - 'glean' when the session was opened from the Glean card (#435): the thread the first recording starts is marked as a Glean thread
 * @param {Function} [options.onApprovalPending] - Called when the server refused a Voice turn because a change the AI proposed in the thread waits for the user's approval: no recording started
 * @param {boolean} [options.live] - Every recording is a live conversation (LIVE_CALL_V1, docs/LIVE-CALL.md): Loore answers in the pauses, and Stop is answered as it always was. Where it can't be, the recording is today's
 * @param {boolean} [options.craftMode] - Its timings are shown in the console
 * @param {Function} [options.onLiveNode] - Called with the thread's newest node during a live conversation
 * @param {Function} [options.onLiveOver] - Called with { reason, node } when it ended without an answer to wait for
 * @param {Function} [options.onInterruptedLeft] - Called when something said is only in an interrupted recording, which can be offered now
 */
export function useVoiceSession({ apiEndpoint, ttsTitle = 'Audio', onLLMComplete, onLLMFailed = null, initialLlmNodeId = null, initialParentId = null, model = null, aiUsage = 'none', onAiUsageRefused = null, onEntrySaved = null, onCancelled = null, entry = null, onApprovalPending = null, live = false, craftMode = false, onLiveNode = null, onLiveOver = null, onInterruptedLeft = null }) {
  const audio = useAudio();
  const isOnline = useOnlineStatus();
  const [phase, setPhase] = useState(initialLlmNodeId ? 'processing' : 'ready');
  const [llmNodeId, setLlmNodeId] = useState(initialLlmNodeId);
  // Text Mode (VoicePage) opens the turn's reply, never one that failed or
  // was refused, nor the last turn's once a new recording starts: hidden
  // then until the server names the next reply (review of PR 931).
  const [replyHidden, setReplyHidden] = useState(false);
  useEffect(() => { setReplyHidden(false); }, [llmNodeId]);
  const [isStopping, setIsStopping] = useState(false);
  const [hasError, setHasError] = useState(false);
  const transcriptRef = useRef('');
  const threadParentIdRef = useRef(initialParentId);
  const lastUserNodeIdRef = useRef(null);
  const initialResumeRef = useRef(initialLlmNodeId != null);
  const { addToast } = useToast();

  // Loore's closing turn after a live conversation (call/closing.js): the page
  // is ready again meanwhile, and *closing* is what it shows of the turn. Its
  // node is polled and spoken by what follows a reply here, without the waiting.
  const closingRef = useRef(null);
  const [closing, setClosing] = useState(null);
  const tellClosing = useCallback((event) => {
    if (!closingRef.current) return;
    closingRef.current.handle(event);
    setClosing(closingRef.current.view());
  }, []);
  const leaveClosing = () => {
    tellClosing({ type: 'record' });
    closingRef.current = null;
    setClosing(null);
  };
  const isPlayed = () => !closingRef.current || closingRef.current.view().plays;
  const noRecordUntilRef = useRef(0);
  const handleContinueRef = useRef(null);

  // Keep URL params in sync so a page refresh resumes correctly
  useEffect(() => {
    // A reload doesn't wait for a closing turn: it goes on under it.
    if (llmNodeId && closingRef.current) return;
    const url = new URL(window.location);
    if (llmNodeId) {
      url.searchParams.set('resume', String(llmNodeId));
      // Use the future threadParentId value: for initial resume it stays as
      // initialParentId; for subsequent turns it will become llmNodeId.
      const parentForUrl = initialResumeRef.current
        ? threadParentIdRef.current
        : llmNodeId;
      if (parentForUrl != null) {
        url.searchParams.set('parent', String(parentForUrl));
      }
    } else {
      url.searchParams.delete('resume');
      if (threadParentIdRef.current != null) {
        url.searchParams.set('parent', String(threadParentIdRef.current));
      } else {
        url.searchParams.delete('parent');
      }
    }
    window.history.replaceState({}, '', url);
  }, [llmNodeId]);

  // Warn before leaving the page while recording is active.
  // beforeunload handles browser refresh/close; useBlocker handles SPA navigation.
  useEffect(() => {
    if (phase !== 'recording') return;
    const handleBeforeUnload = (e) => {
      e.preventDefault();
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [phase]);

  // NOTE: SPA navigation during recording is not blocked. useBlocker/usePrompt
  // require createBrowserRouter (data router) but the app uses <BrowserRouter>.
  // beforeunload above covers browser refresh/close/external navigation.

  // TTS state
  const ttsTriggeredForNodeRef = useRef(null);
  const [ttsGenerating, setTtsGenerating] = useState(false);
  const firstChunkRef = useRef(true);
  // Replies spoken while they are written (#367). A streamed node's TTS
  // starts before the node completes, so the turn's completion bookkeeping
  // (thread parent, page callback) runs once per node apart from the TTS
  // trigger. queueLengthRef counts the chunks in the turn's audio queue so
  // a streamed node's chapter — added with a placeholder title at its
  // first chunk — can be retitled when the node is done.
  const completionHandledForNodeRef = useRef(null);
  const queueLengthRef = useRef(0);
  const provisionalChapterRef = useRef({});
  // #242 recovery bookkeeping. When the /tts POST fired for the current
  // node (watchdog reference point); which node got audio via SSE chunks
  // (a REST full-file delivery would duplicate it); which node got audio
  // via the full-file path (late SSE chunks for it must be dropped).
  const ttsAttemptAtRef = useRef(null);
  const sseDeliveredForNodeRef = useRef(null);
  const restDeliveredForNodeRef = useRef(null);
  // The reply that Continue or Cancel left. The press can come between a
  // drawing of the page and its effects, which then still know that reply:
  // they asked for its speech again, and it was played from its beginning
  // over the new recording.
  const leftNodeRef = useRef(null);
  const llmNodeIdRef = useRef(null);
  llmNodeIdRef.current = llmNodeId;
  // Bumped by the recovery watchdog to re-run the TTS-trigger effect after
  // it re-arms ttsTriggeredForNodeRef (llm-status polling has already
  // stopped on 'completed', so no other dep will change).
  const [ttsRetriggerNonce, setTtsRetriggerNonce] = useState(0);
  // Within-turn tool chain (#158 Slice 4, voice). When the backend runs
  // the within-turn tool loop for voice, a turn produces an interim node
  // (e.g. "on it…") linked to a continuation node that holds the answer.
  // We play the whole chain as ONE continuous audio queue: each node's TTS
  // chunks are appended in order and `audio.generatingTTS` stays true
  // across the boundary so the queue waits (not stops) if it drains before
  // the next node's chunks arrive. The backend dispatches each node's TTS
  // at that node's own finalization, so the interim is playable while the
  // continuation call is still generating — if the interim finishes
  // playing before the continuation's audio arrives, the UI drops back to
  // "Thinking..." (see the drain effect below) and returns to playback
  // when the first continuation chunk lands. All refs stay inert for
  // single-node turns (continuation_node_id is null), keeping that path
  // byte-identical.
  const pendingContinuationRef = useRef(null);
  const continuingChainRef = useRef(false);
  // True from advancing to the continuation node until its FIRST audio
  // chunk arrives — the window where a playback drain means "the rest of
  // the answer isn't ready yet" rather than "buffering mid-node".
  const awaitingNextNodeRef = useRef(false);
  // Latest advanceChain (defined after ttsSSE, which its body needs);
  // ref-called from the SSE callbacks above its definition.
  const advanceChainRef = useRef(null);
  // Chapter title for the NEXT node whose audio lands in the queue —
  // set at TTS-trigger time from the node's text, consumed once by
  // whichever path delivers that node's first audio. Chain playback
  // shows one chapter per node (like .md section chapters).
  const nextChapterTitleRef = useRef(null);
  const takeChapterTitle = () => {
    const t = nextChapterTitleRef.current;
    nextChapterTitleRef.current = null;
    return t;
  };

  // Silent audio loop for iOS lock-screen controls during recording.
  // Playing audio is required for Media Session API to activate on iOS.
  const silentAudioRef = useRef(null);

  const startSilentAudio = useCallback(() => {
    if (!isIOS) return;
    try {
      // Generate an infinite silent audio stream via Web Audio API.
      // Using a stream (no finite duration) prevents iOS from showing
      // a cycling progress bar on the lock screen.
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const oscillator = ctx.createOscillator();
      const gain = ctx.createGain();
      const dest = ctx.createMediaStreamDestination();
      gain.gain.value = 0;
      oscillator.connect(gain);
      gain.connect(dest);
      oscillator.start();

      const el = new Audio();
      el.srcObject = dest.stream;
      el.play().catch(() => {});
      silentAudioRef.current = { el, ctx, oscillator };
    } catch (_) { /* audio not available */ }
  }, []);

  const stopSilentAudio = useCallback(() => {
    if (silentAudioRef.current) {
      const { el, ctx, oscillator } = silentAudioRef.current;
      el.pause();
      el.srcObject = null;
      try { oscillator.stop(); } catch (_) {}
      ctx.close().catch(() => {});
      silentAudioRef.current = null;
    }
  }, []);

  // Stable ref for onLLMComplete to avoid effect re-runs
  const onLLMCompleteRef = useRef(onLLMComplete);
  useEffect(() => {
    onLLMCompleteRef.current = onLLMComplete;
  }, [onLLMComplete]);
  // The turn's reply failed: the page stops waiting for it (#435: Glean).
  const onLLMFailedRef = useRef(onLLMFailed);
  useEffect(() => {
    onLLMFailedRef.current = onLLMFailed;
  }, [onLLMFailed]);
  // The server refused the turn because AI usage keeps the account or the
  // thread away from AI ('account' | 'thread'): the page explains instead
  // of offering the record button again.
  const onAiUsageRefusedRef = useRef(onAiUsageRefused);
  useEffect(() => {
    onAiUsageRefusedRef.current = onAiUsageRefused;
  }, [onAiUsageRefused]);
  // The server confirmed the recording is saved as an entry (#391): the
  // page learns that without waiting for a reply, which can fail or be
  // skipped after the entry exists.
  const onEntrySavedRef = useRef(onEntrySaved);
  useEffect(() => {
    onEntrySavedRef.current = onEntrySaved;
  }, [onEntrySaved]);
  const onCancelledRef = useRef(onCancelled);
  useEffect(() => {
    onCancelledRef.current = onCancelled;
  }, [onCancelled]);
  // The server refused the turn: a change the AI proposed in this thread
  // waits for the user's approval (Peter, 2026-11-12). The page shows it.
  const onApprovalPendingRef = useRef(onApprovalPending);
  useEffect(() => {
    onApprovalPendingRef.current = onApprovalPending;
  }, [onApprovalPending]);

  // A voice turn that fails plays the error sound, so a user who isn't
  // looking at the screen (driving) knows the reply stopped (Peter,
  // 2026-10-13): the reply could not start, its text failed, its TTS was
  // marked 'failed', or POST /tts was refused. With part of the reply in
  // the queue, the sound waits until that audio has played: the queue then
  // drains (waiting for chunks that won't come) or ends. Once per reply
  // node: one return to the page can fire more than one REST check, and
  // the text and the audio of one reply can both fail.
  // turnRef is bumped when the user starts, continues, resumes or cancels
  // a turn, or leaves the page: a failure noticed for an earlier turn, or
  // a sound still waiting for its queue, makes no sound then.
  const turnRef = useRef(0);
  // The turn whose audio is in the queue (set when its first audio lands).
  const audioTurnRef = useRef(null);
  const failureSoundedForNodeRef = useRef(null);
  // { turn, finishedCount }: an error sound waiting for the queued audio.
  const errorSoundAfterQueueRef = useRef(null);
  const latestAudioRef = useRef(audio);
  latestAudioRef.current = audio;

  // The approval announcement (Peter, 2026-11-12: "the announcement should
  // be TTSed as a separate chunk and appended to the queue. So that when
  // it's not pending, it's not voiced out anymore"). When the turn's final
  // node is written, the server is asked whether that reply's changes wait
  // (GET /voice/approval-announcement); its clip then joins the same queue
  // after the reply's last chunk. The queue waits for the answer
  // (generatingTTS stays on), at most ANNOUNCEMENT_WAIT_MS.
  const announcementAskRef = useRef({ nodeId: null, promise: null });
  const askAnnouncement = useCallback((nodeId) => {
    if (announcementAskRef.current.nodeId === nodeId) {
      return announcementAskRef.current.promise;
    }
    const promise = Promise.resolve()
      .then(() => api.get('/voice/approval-announcement', { params: { node: nodeId } }))
      .then((res) => (res && res.data && res.data.url ? res.data : null))
      .catch(() => null);
    announcementAskRef.current = { nodeId, promise };
    return promise;
  }, []);
  // Nothing more of the reply is coming: add the announcement if it is
  // due, then let the queue end. *alone*: nothing of this turn is in the
  // queue (a reply that is all proposal card), so the clip starts a queue.
  const endTurnAudio = useCallback(async (nodeId, { alone = false } = {}) => {
    const turn = turnRef.current;
    const announcement = await Promise.race([
      askAnnouncement(nodeId),
      new Promise((resolve) => { setTimeout(() => resolve(null), ANNOUNCEMENT_WAIT_MS); }),
    ]);
    // The user started, cancelled or left the turn meanwhile.
    if (turn !== turnRef.current) return;
    const queue = latestAudioRef.current;
    if (announcement) {
      const url = absoluteUrl(announcement.url);
      await queue.appendAnnouncement(url, announcement.duration, nodeId,
        alone ? { alone: { title: ttsTitle, url, chapters: [] } } : {});
    }
    queue.setGeneratingTTS(false);
  }, [askAnnouncement, ttsTitle]);
  // nodeId: the reply node, or null when the reply never started.
  const soundReplyFailure = useCallback((nodeId, turn) => {
    if (turn !== turnRef.current) return;
    if (nodeId != null) {
      if (failureSoundedForNodeRef.current === nodeId) return;
      failureSoundedForNodeRef.current = nodeId;
    }
    const queue = latestAudioRef.current;
    if (audioTurnRef.current === turn && queue.generatingTTS && !queue.waitingForChunks) {
      errorSoundAfterQueueRef.current = { turn, finishedCount: queue.queueFinishedCount };
    } else {
      playErrorSound();
    }
  }, []);
  useEffect(() => {
    const waiting = errorSoundAfterQueueRef.current;
    if (!waiting || waiting.turn !== turnRef.current) return;
    if (audio.waitingForChunks || audio.queueFinishedCount !== waiting.finishedCount) {
      errorSoundAfterQueueRef.current = null;
      playErrorSound();
    }
  }, [audio.waitingForChunks, audio.queueFinishedCount]);

  // A refused turn says why aloud (#651; the thread's length first, #648):
  // the user may not be looking. The refusal's sentence (utils/spokenRefusal:
  // Loore's voice from its cached clip, the browser's own speech where that
  // can't play). *code*: the server's code for the refusal; one without a
  // sentence says nothing. A refusal is not a failure, so no error sound
  // (as for AI usage before, 2026-10-13), except before the thread's length,
  // as #648 built it, so a browser that says nothing outside a gesture
  // still gives a sign. Never over this turn's reply: with part of it still
  // to play, the sentence waits until that audio has played (as the error
  // sound of a failed reply does); a new turn meanwhile drops it. A new
  // recording stops it (stopSpeaking).
  const refusalAfterQueueRef = useRef(null);
  const sayTurnRefusal = useCallback((code) => {
    if (!REFUSAL_SENTENCES[code]) return;
    const queue = latestAudioRef.current;
    const turn = turnRef.current;
    if (audioTurnRef.current === turn && queue.generatingTTS && !queue.waitingForChunks) {
      refusalAfterQueueRef.current = { turn, finishedCount: queue.queueFinishedCount, code };
      return;
    }
    sayRefusalNow(code);
  }, []);
  useEffect(() => {
    const waiting = refusalAfterQueueRef.current;
    if (!waiting || waiting.turn !== turnRef.current) return;
    if (audio.waitingForChunks || audio.queueFinishedCount !== waiting.finishedCount) {
      refusalAfterQueueRef.current = null;
      sayRefusalNow(waiting.code);
    }
  }, [audio.waitingForChunks, audio.queueFinishedCount]);
  // The thread is too long for another reply (#648): a refused record
  // press, a recording whose reply was skipped, or a reply refused before
  // its first call. Said aloud as above; the page then shows the limit
  // ('too_long', with the server's *message* when it sent one) and the way
  // to a new thread.
  const refuseForThreadLength = useCallback((message) => {
    sayTurnRefusal(LENGTH_REFUSAL);
    if (onAiUsageRefusedRef.current) {
      onAiUsageRefusedRef.current('too_long', message || null);
    }
  }, [sayTurnRefusal]);
  // A Record or Continue press the page refused for the monthly usage limit
  // it already knew of (#341), said aloud as a refusal from the server is.
  // Called inside the press, so the browser may speak later; a reply still
  // playing is paused first, so the two never overlap.
  const refuseForUsageLimit = useCallback(() => {
    primeSpeech();
    const queue = latestAudioRef.current;
    if (queue.isPlaying) queue.pause();
    sayRefusalNow(SPEND_CAP_REFUSAL);
  }, []);
  // The refusal a start's error stands for (useStreamingTranscription's
  // flags); the thread's length is said with its screen (below).
  const startRefusalCode = (err) => {
    if (err?.spendCapped) return SPEND_CAP_REFUSAL;
    if (err?.aiUsageRefused) return AI_USAGE_REFUSAL;
    if (err?.approvalPending) return APPROVAL_REFUSAL;
    return null;
  };
  // The refusal an answer of the server stands for: its `code`, or the
  // 402's `error`.
  const responseRefusalCode = (err) => {
    const data = err?.response?.data;
    return data ? (data.code || data.error || null) : null;
  };

  // Streaming transcription
  // Derive label from apiEndpoint: '/voice' → 'Voice'
  const workflowLabel = apiEndpoint ? apiEndpoint.replace('/', '').charAt(0).toUpperCase() + apiEndpoint.replace('/', '').slice(1) : null;
  // handleStop (defined below), for a recording the server takes no more of.
  const handleStopRef = useRef(null);
  const streaming = useStreamingTranscription({
    privacyLevel: 'private',
    aiUsage,
    label: workflowLabel,
    onTranscriptUpdate: (text) => {
      transcriptRef.current = text;
    },
    // Past what one recording may hold: the turn goes on as after Stop,
    // finalized with the chunks the server took (utils/recordingLimits).
    onLimitReached: () => handleStopRef.current?.(),
    onError: (err) => {
      // Surface (1) startup failures (getUserMedia/MediaRecorder ctor) and
      // (2) fatal upload failures (server rejected chunk 0 with
      // init_parse_failed — recorder was reset, session is dead).
      // Non-fatal upload failures (transient network) preserve prior silent
      // retry-queue behavior so they don't interrupt an in-progress recording.
      if (!err?.startup && !err?.fatal) return;
      // A refused start says why aloud (#651): the usage limit, AI usage, a
      // waiting change. The thread's length is said with its screen below.
      sayTurnRefusal(startRefusalCode(err));

      // Refused by the monthly spend cap before the mic opened (#341). The
      // recorder already showed a toast; return to ready, not an error.
      if (err?.spendCapped || err?.subscriptionRequired) {
        stopSilentAudio();
        setIsStopping(false);
        setPhase('ready');
        return;
      }
      // Refused because AI usage is 'none' on the account or the thread:
      // no recording started. The page shows why.
      if (err?.aiUsageRefused) {
        stopSilentAudio();
        setIsStopping(false);
        setPhase('ready');
        if (onAiUsageRefusedRef.current) {
          onAiUsageRefusedRef.current(err.aiUsageScope || 'account');
        }
        return;
      }
      // Refused because a change waits for the user's approval in this
      // thread: no recording started. The page shows the change. (The
      // server answers this before the thread's length: the change needs
      // a decision first, and the next Record press asks the length.)
      if (err?.approvalPending) {
        stopSilentAudio();
        setIsStopping(false);
        setPhase('ready');
        if (onApprovalPendingRef.current) onApprovalPendingRef.current();
        return;
      }
      // Refused because the thread is too long for another reply (#648):
      // no recording started.
      if (err?.threadTooLong) {
        stopSilentAudio();
        setIsStopping(false);
        setPhase('ready');
        refuseForThreadLength(err?.response?.data?.error);
        return;
      }

      const name = err?.name || err?.error?.name;
      let message;
      if (err?.fatal) {
        // Use the fatal-error message verbatim — it's already user-facing.
        message = err.message;
      } else if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
        message = "Microphone access is blocked. On Android, update this browser app's microphone permission in your phone's Settings. On iPhone or desktop, re-grant microphone access for this site via the browser's site-permissions menu (tap the address-bar icon). Then reload and try again.";
      } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        message = "No microphone was found on this device.";
      } else if (name === 'NotReadableError' || name === 'TrackStartError') {
        message = "The microphone is in use by another app. Close other apps using it (calls, voice memos, video meetings) and try again.";
      } else if (name === 'SecurityError') {
        message = "Microphone access was blocked by browser security settings.";
      } else if (name === 'NotSupportedError') {
        message = err?.message || "Your browser does not support the required audio format. Please try Chrome or update your operating system.";
      } else if (err?.message) {
        message = `Could not start recording: ${err.message}`;
      } else {
        message = "Could not start recording. Please try again.";
      }
      addToast(message, 8000);
      stopSilentAudio();
      setIsStopping(false);
      setHasError(true);
      setPhase('ready');
    },
    onComplete: async (data) => {
      const turn = turnRef.current;
      if (data.closing) {
        // First, because it holds Glean back until the conversation is over.
        if (onEntrySavedRef.current) {
          onEntrySavedRef.current(data.warning ? {
            noText: (data.content || '').trimStart().startsWith('*Note:'), warning: true,
          } : undefined);
        }
        closeConversation({
          replyId: data.llmNodeId, placeId: data.userNodeId || threadParentIdRef.current, aloud: data.aloud,
          tools: data.tools,
        });
        // Something was kept without its words.
        if (data.warning) addToast(data.warning, 8000);
        return;
      }
      // This turn's message node is not known yet: a cancel must not
      // anchor on the previous turn's.
      lastUserNodeIdRef.current = null;
      setIsStopping(false);
      setPhase('processing');
      // Clear any stale audio from previous pages (e.g. SpeakerIcon in Log)
      // so it can't play if new TTS chunks fail to arrive.
      audio.stop();
      const finalTranscript = data.content || transcriptRef.current;
      // (After a live conversation there may be an answer without new words,
      // or an entry that got none.)
      const isSaved = !!finalTranscript.trim() || !!data.userNodeId;
      if (!isSaved && !data.llmNodeId && !data.warning) {
        setPhase('ready');
        return;
      }

      // Server-side validation rejected the request (e.g. misconfigured
      // {user_export}). No LLM node was created — surface the toast and
      // return to ready so the user can re-record without seeing a stub
      // failed response. Only the reply was skipped: the server saved the
      // recording as an entry before it decided that (_skip_voice_reply).
      if (data.warning) {
        // #513: a recording with no transcribed text is saved as a failure
        // note only (the server's "*Note: ..." line); Glean has nothing to read.
        // (After a live conversation there may be no entry: no sound came, or
        // a change that Loore has promised is refused.)
        if (isSaved && onEntrySavedRef.current) {
          onEntrySavedRef.current({
            noText: finalTranscript.trimStart().startsWith('*Note:'),
            warning: true,
          });
        }
        addToast(data.warning, 8000);
        setPhase('ready');
        // The thread grew past the limit with this recording (#648).
        if (data.warningCode === THREAD_TOO_LONG_CODE) refuseForThreadLength();
        // Any other refusal (the usage limit, AI usage, a waiting change,
        // access that ended while it was recorded, #438) is said too
        // (#651); a warning that is not one has no code.
        else sayTurnRefusal(data.warningCode);
        return;
      }

      // Server-side LLM chain: if the finalize task already created the LLM
      // node, skip the frontend POST and use the server-provided node ID.
      if (data.llmNodeId) {
        console.log('[VoiceSession] Server-side LLM chain: llmNodeId=', data.llmNodeId);
        // The user's node was created before the reply's placeholder.
        // Its id is what a cancel anchors on (the reply may never come).
        lastUserNodeIdRef.current = data.userNodeId || null;
        if (onEntrySavedRef.current) onEntrySavedRef.current();
        voiceTiming.setTurnNode(data.llmNodeId);
        voiceTiming.mark('llm_node_known');
        setLlmNodeId(data.llmNodeId);
        return;
      }

      // Fallback: trigger LLM via frontend POST (non-streaming or legacy path)
      try {
        const payload = { content: finalTranscript };
        if (model) {
          payload.model = model;
        }
        if (aiUsage) {
          payload.ai_usage = aiUsage;
        }
        if (threadParentIdRef.current) {
          payload.parent_id = threadParentIdRef.current;
        } else if (entry) {
          payload.entry = entry;
        }
        if (data.sessionId) {
          payload.session_id = data.sessionId;
        }
        const res = await api.post(apiEndpoint, payload);
        console.log('[VoiceSession] API response:', { llm_node_id: res.data.llm_node_id, user_node_id: res.data.user_node_id, parent_id: payload.parent_id });
        setLlmNodeId(res.data.llm_node_id);
        lastUserNodeIdRef.current = res.data.user_node_id;
        if (onEntrySavedRef.current) onEntrySavedRef.current();
      } catch (err) {
        console.error(`${apiEndpoint} API error:`, err);
        // A refusal says why aloud (#651); the thread's length is said with
        // its screen below.
        if (!isThreadTooLong(err)) sayTurnRefusal(responseRefusalCode(err));
        // The monthly usage limit (#341): refused, not failed, so no failure
        // sound and no red dot; the server's text says when it resets (it
        // used to show the bare code).
        if (isSpendCapError(err)) {
          addToast(err.response.data.message || REFUSAL_SENTENCES[SPEND_CAP_REFUSAL], 8000);
          setPhase('ready');
          return;
        }
        // AI usage keeps the thread away from AI: the page explains (a
        // blocked state with its own screen, not a failure: no sound).
        if (isAiUsageRefusedError(err) && onAiUsageRefusedRef.current) {
          setPhase('ready');
          onAiUsageRefusedRef.current(aiUsageRefusalScope(err));
          return;
        }
        // Payments on, no AI replies (#438): the banner (raised by the api
        // interceptor) says why and links to Settings; no failure toast
        // with the raw code. When the access ended while this turn was
        // recorded, the server kept the turn (`user_node_id`) and its
        // `code` was said above.
        if (isSubscriptionRequiredError(err)) {
          if (err.response.data.user_node_id) {
            lastUserNodeIdRef.current = err.response.data.user_node_id;
            if (onEntrySavedRef.current) onEntrySavedRef.current();
          }
          setPhase('ready');
          return;
        }
        // A change waits for the user's approval in this thread: the page
        // shows it (not a failure: no sound). Asked by the server before
        // the thread's length.
        if (isApprovalPendingError(err)) {
          addToast(err.response.data.error, 8000);
          setPhase('ready');
          if (onApprovalPendingRef.current) onApprovalPendingRef.current();
          return;
        }
        // Too long for another reply (#648): said, and shown, not failed.
        if (isThreadTooLong(err)) {
          if (err?.response?.data?.user_node_id) {
            lastUserNodeIdRef.current = err.response.data.user_node_id;
            if (onEntrySavedRef.current) onEntrySavedRef.current();
          }
          setPhase('ready');
          refuseForThreadLength(err?.response?.data?.error);
          return;
        }
        // The reply could not start.
        soundReplyFailure(null, turn);
        // Server returned a structured validation error (400) — surface
        // the message as a toast so the user knows what to fix.
        const apiErr = err?.response?.data?.error;
        if (apiErr) {
          addToast(apiErr, 8000);
          setPhase('ready');
          return;
        }
        setHasError(true);
        setPhase('ready');
      }
    },
  });

  // A recording that is a live conversation (docs/LIVE-CALL.md).
  const liveHandlersRef = useRef({});
  const liveCall = useLiveCall({
    recorder: streaming.along,
    craftMode,
    onNode: (node) => liveHandlersRef.current.onNode(node),
    onOver: (how) => liveHandlersRef.current.onOver(how),
    onLeft: () => { if (onInterruptedLeft) onInterruptedLeft(); },
    onGone: () => liveHandlersRef.current.onGone(),
  });
  const isLive = liveCall.phase !== null;
  const { reset: resetLiveCall } = liveCall;
  useEffect(() => {
    if (phase !== 'recording') resetLiveCall();
  }, [phase, resetLiveCall]);

  // #320 / #243: the same 59-minute chime + toast text mode has. Voice
  // mode had no warning at all, so a long voice turn walked into the
  // ~60-minute cliff silently. Armed in each record-press gesture below.
  const { armAlertContext } = useLongRecordingWarning(
    streaming.duration || 0, phase === 'recording' && !isLive);
  // Called in the record-press gesture, after startSilentAudio(): on iOS
  // the chime reuses the silent-audio context that gesture just started
  // instead of opening a second one next to the live mic; elsewhere the
  // hook creates its own.
  const armLongRecordingAlert = useCallback(() => {
    armAlertContext(silentAudioRef.current?.ctx || null);
  }, [armAlertContext]);

  // Poll LLM completion (don't gate on phase — the 15s safety-net timeout
  // changes phase to 'playback' which would kill polling before slow LLM
  // responses arrive; polling self-stops on completed/failed status, and
  // is disabled when llmNodeId is cleared on cancel/continue)
  const { data: llmData, status: llmStatus, error: llmError } = useAsyncTaskPolling(
    llmNodeId ? `/nodes/${llmNodeId}/llm-status` : null,
    {
      enabled: !!llmNodeId,
      interval: 1500,
      // Loore had nothing to say, and its node went away.
      onGone: closing ? () => endClosing({ type: 'gone' }) : null,
    }
  );
  // Before the effects below, which ask it.
  useEffect(() => {
    if (!closingRef.current || !llmNodeId) return;
    if (llmData && llmData.node_id === llmNodeId) {
      if (llmStatus === 'failed') return; // below
      tellClosing({
        type: 'status',
        status: llmStatus,
        content: llmData.content || null,
        aloud: llmData.aloud,
        meta: llmData.tool_calls_meta || null,
      });
      // It has no words after all: no speech is waited for.
      if (!closingRef.current.view().plays) {
        setTtsGenerating(false);
        latestAudioRef.current.setGeneratingTTS(false);
      }
    } else if (llmError) tellClosing({ type: 'lost' });
  }, [llmNodeId, llmData, llmStatus, llmError, tellClosing]);
  // Node whose failure was already handled: the effect below re-runs on
  // unrelated dep changes while the status stays 'failed'.
  const failureToastedForNodeRef = useRef(null);

  // Surface server-side warnings (e.g. typoed {user_export} keys) as toasts
  useLlmTaskWarnings(llmData, llmStatus);

  // TTS SSE subscription. A return to the page reconnects it (#374): a
  // reply spoken while it is written (#367) opens this stream before the
  // user locks the phone, and iOS can kill it without an error event, so
  // the page sat on "Thinking..." until the whole reply was synthesized
  // (the REST recovery below waits for that). The fresh stream sends the
  // chunks made so far and goes on with the rest.
  const ttsSSE = useTTSStreamSSE(llmNodeId, {
    enabled: ttsGenerating,
    reconnectOnReturn: true,
    onChunkReady: async (data) => {
      const turn = turnRef.current;
      console.log('[VoiceSession] TTS chunk ready:', { audio_url: data.audio_url, chunk_index: data.chunk_index, firstChunk: firstChunkRef.current });
      // #242: this node's audio already landed whole via REST recovery —
      // a late-waking SSE stream must not append it again. (Same-URL
      // appends are also caught by the queue invariant, but multi-chunk
      // nodes have chunk URLs that differ from the full-file URL.)
      if (restDeliveredForNodeRef.current === llmNodeId) return;
      sseDeliveredForNodeRef.current = llmNodeId;
      audioTurnRef.current = turnRef.current;
      awaitingNextNodeRef.current = false;
      if (firstChunkRef.current) {
        firstChunkRef.current = false;
        voiceTiming.mark('chunk_ready', llmNodeId);
        stopSilentAudio(); // Real audio takes over
        const chapterTitle = takeChapterTitle();
        if (chapterTitle === STREAMED_CHAPTER_PLACEHOLDER) {
          provisionalChapterRef.current[llmNodeId] = 0;
        }
        queueLengthRef.current = 1;
        // Await so duration state is set before we show the playback UI.
        // loadAudioQueue also starts preloading the audio for instant play.
        await audio.loadAudioQueue(
          [data.audio_url],
          {
            title: ttsTitle,
            url: data.audio_url,
            chapters: chapterTitle
              ? [{ title: chapterTitle, start_time: 0, chunk_index: 0 }] : [],
          },
          [data.duration],
          { onPlaying: voiceTiming.markPlaying }
        );
        if (turn !== turnRef.current) return; // left while it was loading
        audio.setGeneratingTTS(true);
        // Show playback UI as soon as first chunk arrives.
        // Autoplay may or may not work (iOS blocks it); the playback UI
        // has a play button the user can tap if autoplay was blocked.
        setPhase('playback');
      } else {
        const chapterTitle = takeChapterTitle();
        if (chapterTitle === STREAMED_CHAPTER_PLACEHOLDER) {
          provisionalChapterRef.current[llmNodeId] = queueLengthRef.current;
        }
        queueLengthRef.current += 1;
        audio.appendChunkToQueue(data.audio_url, data.duration, chapterTitle);
        // A continuation's first chunk can arrive while the UI dropped
        // back to "Thinking..." (interim playback drained before the
        // answer's audio was ready) — return to the playback UI.
        // Autoplay of the appended chunk is handled by the audio queue
        // (drain-waiting resume); on iOS the play button is there.
        setPhase('playback');
      }
    },
    onAllComplete: (data) => {
      // #367: a node spoken while it was written gets its chapter title
      // now that its text is complete.
      const provisional = provisionalChapterRef.current[llmNodeId];
      if (provisional != null) {
        delete provisionalChapterRef.current[llmNodeId];
        const title = chapterTitleFromContent(data?.preview);
        if (title) audio.renameChapter(provisional, title);
      }
      // The stream names the next node itself (null: none): a streamed
      // node's TTS can finish before the llm-status poll has seen the node
      // complete.
      const nextId = data && 'continuation_node_id' in data
        ? data.continuation_node_id
        : pendingContinuationRef.current;
      if (nextId != null) {
        // Within-turn chain (Slice 4): the current node's TTS is fully
        // generated; advance to the continuation and append its TTS to the
        // SAME audio queue so playback flows seamlessly.
        advanceChainRef.current(nextId);
        return;
      }
      continuingChainRef.current = false;
      setTtsGenerating(false);
      if (closingRef.current) {
        // Its words are said; what its tools do is not.
        audio.setGeneratingTTS(false);
        return;
      }
      // The queue ends once the announcement is in (or not due).
      endTurnAudio(llmNodeId, { alone: firstChunkRef.current });
      // The turn ended with nothing (more) to play — e.g. a final answer
      // that is all proposal card: leave "Thinking...".
      if (firstChunkRef.current || awaitingNextNodeRef.current) {
        awaitingNextNodeRef.current = false;
        stopSilentAudio();
        setPhase('playback');
      }
    },
  });

  // Advance the within-turn chain to the continuation node: poll its
  // llm-status, and when completed its TTS-trigger appends to the SAME
  // audio queue. Keep audio.generatingTTS TRUE so the queue waits — not
  // stops — if it drains before the continuation's chunks arrive. Disable
  // the local ttsGenerating (SSE) momentarily; the continuation's
  // TTS-trigger re-enables it AFTER its /tts POST, avoiding the
  // connect-before-pending race.
  const advanceChain = useCallback((nextId) => {
    pendingContinuationRef.current = null;
    continuingChainRef.current = true;
    awaitingNextNodeRef.current = true;
    // Deliberately NOT clearing ttsTriggeredForNodeRef here: it still
    // holds the JUST-TTS'd node's id, which keeps the trigger effect from
    // re-firing for that node in any render between now and the llmNodeId
    // update landing (re-firing hit the already-generated 200 path and
    // appended the same audio to the queue a second time). The
    // continuation triggers fine — its id differs from the stored one.
    ttsSSE.reset();
    setTtsGenerating(false);
    audio.setGeneratingTTS(true);
    setLlmNodeId(nextId);
  }, [ttsSSE, audio]);
  advanceChainRef.current = advanceChain;

  // Nothing more will join this turn's audio: the reply's text or audio
  // failed (the iPhone app's finishGenerating). Audio already queued plays
  // to its end instead of waiting for chunks, and a chain ends where it
  // is. Left on after a failed continuation (#507), the queue waited once
  // the interim's audio ran out, the page went back to "Thinking...", the
  // recovery watchdog asked for the failed audio again, and the next
  // recording's audio joined this turn's queue.
  const finishGenerating = useCallback(() => {
    pendingContinuationRef.current = null;
    continuingChainRef.current = false;
    awaitingNextNodeRef.current = false;
    setTtsGenerating(false);
    latestAudioRef.current.setGeneratingTTS(false);
  }, []);

  // Deliver a node's fully-generated TTS from its final URL (no SSE).
  // Shared by the POST /tts 200 path and the #242 REST recovery: loads or
  // appends queue-style and advances the chain exactly like the chunked
  // path, so a rescue is indistinguishable from a normal delivery.
  const deliverFullTts = useCallback((rawUrl) => {
    const ttsUrl = rawUrl.startsWith('http')
      ? rawUrl
      : `${process.env.REACT_APP_BACKEND_URL || ''}${rawUrl}`;
    restDeliveredForNodeRef.current = llmNodeId;
    audioTurnRef.current = turnRef.current;
    stopSilentAudio();
    if (continuingChainRef.current) {
      // Mid-chain: append this node's full audio to the live queue.
      // Flip to playback only once the append resolved (it preloads
      // the duration first) — a simultaneous chain-advance below
      // could otherwise flip to "Thinking..." after us and strand
      // the UI there while the appended audio plays.
      awaitingNextNodeRef.current = false;
      queueLengthRef.current += 1;
      const turn = turnRef.current;
      audio.appendChunkToQueue(ttsUrl, null, takeChapterTitle())
        .then(() => { if (turn === turnRef.current) setPhase('playback'); });
    } else {
      firstChunkRef.current = false;
      queueLengthRef.current = 1;
      const chapterTitle = takeChapterTitle();
      audio.loadAudioQueue([ttsUrl], {
        title: ttsTitle,
        url: ttsUrl,
        chapters: chapterTitle
          ? [{ title: chapterTitle, start_time: 0, chunk_index: 0 }] : [],
      });
      setPhase('playback');
    }
    const nextId = pendingContinuationRef.current;
    if (nextId != null) {
      advanceChain(nextId);
    } else {
      continuingChainRef.current = false;
      // The queue ends once the announcement is in (or not due).
      if (closingRef.current) audio.setGeneratingTTS(false);
      else endTurnAudio(llmNodeId);
    }
  }, [llmNodeId, audio, ttsTitle, stopSilentAudio, advanceChain, endTurnAudio]);

  // Interim playback finished but the continuation's audio isn't ready yet
  // (the answer is still generating) — drop back to "Thinking..." until
  // its first chunk arrives (onChunkReady flips back to playback).
  // llmNodeId is a dep because the drain can precede the chain advance
  // (last chunk finishes playing before all_complete arrives): the advance
  // changes llmNodeId, re-running this check with awaitingNextNode now set.
  useEffect(() => {
    if (audio.waitingForChunks && awaitingNextNodeRef.current) {
      setPhase('processing');
    }
  }, [audio.waitingForChunks, llmNodeId]);

  // When an LLM node completes, trigger TTS (and, for the FINAL node of the
  // turn, notify the page). With the voice retrieval loop on (Slice 4) a turn
  // can be a chain (interim "looking that up" node → continuation answer);
  // each node's TTS is triggered in turn and onAllComplete advances the chain.
  // #367: a voice reply spoken while it is written. The server says so
  // (tts_streaming: its TTS started with the reply, not after it — the
  // status alone can't tell, the server chain marks every voice
  // placeholder's TTS 'pending' up front), so attach to the chunk stream
  // now; the completion effect below then only does the turn's bookkeeping.
  useEffect(() => {
    if (!llmNodeId || !llmData || llmData.node_id !== llmNodeId) return;
    if (leftNodeRef.current === llmNodeId) return;
    if (['completed', 'failed', 'cancelled'].includes(llmStatus)) return;
    if (!llmData.tts_streaming || !isPlayed()) return;
    if (ttsTriggeredForNodeRef.current === llmNodeId) return;
    console.log('[VoiceSession] TTS attach while the reply streams:', { llmNodeId });
    voiceTiming.mark('tts_attach');
    ttsTriggeredForNodeRef.current = llmNodeId;
    firstChunkRef.current = !continuingChainRef.current;
    nextChapterTitleRef.current = STREAMED_CHAPTER_PLACEHOLDER;
    ttsAttemptAtRef.current = Date.now();
    setTtsGenerating(true);
  }, [llmNodeId, llmData, llmStatus]);

  useEffect(() => {
    if (!llmNodeId || leftNodeRef.current === llmNodeId) return;
    // NOTE: deliberately not gated on llmData.content being non-empty — a
    // completed node with EMPTY content must still resolve the phase (the
    // skip-TTS branch below), otherwise the turn hangs on "Thinking...".
    if (llmStatus === 'completed' && llmData && llmData.node_id === llmNodeId) {
      const continuationId = llmData.continuation_node_id ?? null;
      // Once per node, whether its TTS started before completion or not.
      const firstCompletion = completionHandledForNodeRef.current !== llmNodeId;
      completionHandledForNodeRef.current = llmNodeId;
      // Remember the continuation so the chain advances to it once this
      // node's audio is delivered — by the SSE's all_complete or by the
      // #242 REST recovery (deliverFullTts), streamed or not.
      pendingContinuationRef.current = continuationId;

      // Thread bookkeeping + page callback belong to the FINAL node only: the
      // next turn parents off the answer (not an interim retrieval step), and
      // interim text carries no proposals to parse.
      if (firstCompletion && continuationId == null) {
        // Asked now, so the answer is in when the reply's audio ends.
        if (!closingRef.current) askAnnouncement(llmNodeId);
        const wasInitialResume = initialResumeRef.current;
        if (initialResumeRef.current) {
          initialResumeRef.current = false;
          // Keep threadParentIdRef from initialParentId for the resumed playback
        } else {
          threadParentIdRef.current = llmNodeId;
        }

        // Sync URL parent after threadParentIdRef update
        const url = new URL(window.location);
        if (threadParentIdRef.current != null) {
          url.searchParams.set('parent', String(threadParentIdRef.current));
        }
        window.history.replaceState({}, '', url);

        // Let the page handle workflow-specific logic (e.g. parsing, auto-apply)
        if (onLLMCompleteRef.current) {
          onLLMCompleteRef.current(llmNodeId, llmData.content || '', wasInitialResume);
        }
      }

      // Only read: Record was pressed, or there is nothing to say.
      if (!isPlayed()) return;

      // Streamed (#367): the TTS stream is attached already. If its first
      // audio hasn't landed yet, it gets the real chapter title now.
      if (ttsTriggeredForNodeRef.current === llmNodeId) {
        if (nextChapterTitleRef.current === STREAMED_CHAPTER_PLACEHOLDER) {
          nextChapterTitleRef.current = chapterTitleFromContent(llmData.content);
        }
        return;
      }
      console.log('[VoiceSession] TTS trigger:', { llmNodeId, pollNodeId: llmData.node_id, continuationId, contentPreview: llmData.content?.substring(0, 50) });
      ttsTriggeredForNodeRef.current = llmNodeId;
      // Chapter label for this node, consumed when its first audio lands.
      nextChapterTitleRef.current = chapterTitleFromContent(llmData.content);

      // If LLM returned no text (tool-only response), skip TTS entirely.
      // Interim nodes always carry fallback text, so an empty node is a
      // final answer — end any chain so the audio queue can finish.
      if (!llmData.content || !llmData.content.trim()) {
        stopSilentAudio();
        const alone = !continuingChainRef.current;
        continuingChainRef.current = false;
        // Ends the queue once the announcement is in (or not due).
        audio.setGeneratingTTS(true);
        endTurnAudio(llmNodeId, { alone });
        setPhase('playback');
        return;
      }

      // Continuing a chain appends to the existing queue; a fresh turn starts
      // a new one. Single-node turns are byte-identical (continuingChain is
      // false → firstChunk true, exactly as before).
      firstChunkRef.current = !continuingChainRef.current;
      // Watchdog reference point (#242): if this POST is silently lost to
      // an iOS suspension (no response EVER — not even an error), the
      // recovery loop below re-arms and re-fires after
      // TTS_TRIGGER_WATCHDOG_MS. The endpoint is idempotent (200 if
      // already generated, 202-no-reenqueue if in progress).
      ttsAttemptAtRef.current = Date.now();
      const turn = turnRef.current;
      // Await the TTS POST before enabling SSE to avoid the race where
      // the EventSource connects before tts_task_status is set to 'pending'.
      api.post(`/nodes/${llmNodeId}/tts`).then((res) => {
        if (turn !== turnRef.current) return; // the reply was left meanwhile
        if (res.status === 200 && res.data.tts_url) {
          // TTS was already fully generated — no SSE. Deliver queue-style
          // so a chain can still append/advance (loadAudio broke the chain
          // here: the continuation was never picked up). Skip if the
          // recovery loop already delivered while this POST was in flight.
          if (restDeliveredForNodeRef.current !== llmNodeId) {
            deliverFullTts(res.data.tts_url);
          }
        } else {
          // TTS generation started (202) — enable SSE now that backend is ready
          setTtsGenerating(true);
        }
      }).catch((err) => {
        console.error('TTS trigger error:', err);
        if (!err.response) {
          // Network-level loss (#242): the request died without an HTTP
          // response — on iOS typically an XHR killed by app suspension.
          // The turn is still deliverable (the server-side POST is
          // idempotent), so stay on "Thinking..." and let the recovery
          // watchdog re-fire instead of kicking the user back to ready.
          ttsTriggeredForNodeRef.current = null;
          return;
        }
        // A refusal that arrives after the user continued, cancelled or
        // left belongs to a turn that is over: it must not end the new
        // turn's recording or chain (the app's replyFailed guards the
        // same way).
        if (turn !== turnRef.current) return;
        if (closingRef.current) {
          // Its words are on the page.
          finishGenerating();
          return;
        }
        soundReplyFailure(llmNodeId, turn);
        setReplyHidden(true);
        setHasError(true);
        finishGenerating();
        setPhase('ready');
      });
    } else if (llmStatus === 'failed' && llmData && llmData.node_id === llmNodeId) {
      // Once per node, and only for the node the status is about: this
      // effect runs again on most renders, and the render that sets the
      // next reply node still carries the last one's 'failed'. Run again,
      // it reset a new recording's phase to 'ready' (no stop button), or
      // took the last reply's failure for the next one's.
      if (failureToastedForNodeRef.current === llmNodeId) return;
      failureToastedForNodeRef.current = llmNodeId;
      // Failed or refused: Text Mode no longer opens it.
      setReplyHidden(true);
      if (closingRef.current) {
        endClosing({ type: 'status', status: 'failed' });
        return;
      }
      // Refused before any call for the thread's length (#648): said
      // aloud instead of the error sound, and the screen shows the limit
      // with the way to a new thread.
      if (llmData.error_code === THREAD_TOO_LONG_CODE) {
        if (onLLMFailedRef.current) onLLMFailedRef.current(llmNodeId);
        finishGenerating();
        setPhase('ready');
        refuseForThreadLength(llmError);
        return;
      }
      // Refused before any call because the account's access ended after
      // this turn's recording was saved (#438): the server's text says so,
      // and its sentence is said instead of the error sound (a refusal,
      // not a failure: no red dot).
      if (isAccessEndedRefusal(llmData.error_code)) {
        addToast(llmError || REFUSAL_SENTENCES[llmData.error_code], 8000);
        if (onLLMFailedRef.current) onLLMFailedRef.current(llmNodeId);
        finishGenerating();
        setPhase('ready');
        sayTurnRefusal(llmData.error_code);
        return;
      }
      // The red dot alone didn't say why; the server's error is written
      // for the user (e.g. "break the request into smaller steps").
      addToast(llmError || 'Response generation failed', 8000);
      // No reply is coming for this turn: the page stops waiting for one.
      if (onLLMFailedRef.current) onLLMFailedRef.current(llmNodeId);
      // Audio of this reply already queued plays to its end (generatingTTS
      // goes off below), and the sound follows it.
      soundReplyFailure(llmNodeId, turnRef.current);
      // A TTS stream attached while the reply was written (#367) won't
      // complete for a failed node: close it.
      finishGenerating();
      setHasError(true);
      setPhase('ready');
    }
    // ttsRetriggerNonce is deliberately an "unused" dep: the recovery
    // watchdog bumps it to re-run this effect after re-arming the trigger
    // (llm-status polling already stopped on 'completed', so no other dep
    // changes).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [llmStatus, llmData, llmNodeId, audio, ttsTitle, stopSilentAudio, advanceChain, deliverFullTts, ttsRetriggerNonce, soundReplyFailure, finishGenerating, refuseForThreadLength, sayTurnRefusal, askAnnouncement, endTurnAudio]);

  // Safety net: TTS is being generated (POST /tts returned 202) but no
  // chunk arrived within 60s — SSE is probably dead; transition to
  // playback anyway. The normal path transitions via onChunkReady above.
  // Deliberately NOT armed while the LLM itself is still generating: long
  // turns legitimately think for minutes and the llm-status polling
  // handles failures — flipping to a dead player mid-generation was worse
  // than honest "Thinking...". A reply spoken while it is written (#367)
  // attaches its SSE before that, so the net also waits for the node's
  // completion, not only for ttsGenerating.
  useEffect(() => {
    if (phase === 'processing' && ttsGenerating && llmStatus === 'completed') {
      const timer = setTimeout(() => setPhase('playback'), 60000);
      return () => clearTimeout(timer);
    }
  }, [phase, ttsGenerating, llmStatus]);

  // REST recovery loop (#242). iOS Safari suspends/kills in-flight XHRs
  // and EventSources when the app backgrounds or the screen locks — often
  // WITHOUT firing any error event — so each step of the post-LLM delivery
  // layer can silently vanish: the one-shot /tts POST, and the SSE chunk
  // stream. The transcription layer has had a REST fallback for exactly
  // this since March (see useStreamingTranscription's finalizing poll);
  // this is the equivalent for the TTS side. While the turn is
  // undelivered, reconcile against REST truth every TTS_RECOVERY_POLL_MS,
  // and immediately on foreground:
  //  - trigger watchdog: LLM completed but the /tts POST produced no
  //    outcome (no 200/202, no SSE activity) within
  //    TTS_TRIGGER_WATCHDOG_MS → re-arm and re-run the trigger effect.
  //  - dead-SSE fallback: SSE enabled but the server has said TTS
  //    completed for TTS_SSE_CATCH_UP_MS → deliver the full file via
  //    REST; if SSE chunks for this node were already queued, force an
  //    SSE reconnect instead (the stream replays every chunk, then
  //    all_complete; received-index + queue-URL dedup make the replay
  //    safe).
  // Latest values for the reconcile closure. The effect below must depend
  // only on the primitives that define "undelivered turn" (phase,
  // ttsGenerating, llmNodeId; soundReplyFailure and finishGenerating never
  // change) — llm-status polling re-renders every 1.5s and
  // ttsSSE/deliverFullTts get fresh identities each render, which as deps
  // would reset the interval before it ever fired.
  const llmStatusRef = useRef(llmStatus);
  llmStatusRef.current = llmStatus;
  const deliverFullTtsRef = useRef(deliverFullTts);
  deliverFullTtsRef.current = deliverFullTts;
  const ttsSSERef = useRef(ttsSSE);
  ttsSSERef.current = ttsSSE;

  useEffect(() => {
    if (!llmNodeId) return;
    if (phase !== 'processing' && !ttsGenerating) return;

    let cancelled = false;
    const turn = turnRef.current;
    // When /tts-status first said this node's TTS completed while the SSE
    // was still open (see TTS_SSE_CATCH_UP_MS).
    let completedSeenAt = null;
    let catchUpTimer = null;

    // foreground: called because the user returned to the page (shown
    // again, restored from the back/forward cache, back online).
    const reconcile = async ({ foreground = false } = {}) => {
      if (cancelled) return;
      if (
        phase === 'processing' &&
        !ttsGenerating &&
        llmStatusRef.current === 'completed' &&
        restDeliveredForNodeRef.current !== llmNodeId &&
        ttsAttemptAtRef.current != null &&
        Date.now() - ttsAttemptAtRef.current > TTS_TRIGGER_WATCHDOG_MS
      ) {
        console.warn('[VoiceSession] TTS watchdog: /tts trigger lost, re-firing for node', llmNodeId);
        ttsTriggeredForNodeRef.current = null;
        ttsAttemptAtRef.current = Date.now();
        setTtsRetriggerNonce((n) => n + 1);
        return;
      }
      if (ttsGenerating) {
        try {
          const res = await api.get(`/nodes/${llmNodeId}/tts-status`, { timeout: 10000 });
          if (cancelled || turn !== turnRef.current) return;
          if (res.data.status === 'completed' && res.data.node?.audio_tts_url) {
            if (completedSeenAt == null) completedSeenAt = Date.now();
            const waited = Date.now() - completedSeenAt;
            if (!foreground && waited < TTS_SSE_CATCH_UP_MS) {
              // The stream may still be delivering the last chunks. Look
              // again once it has had the time; all_complete arriving
              // meanwhile ends this effect and the timer with it.
              clearTimeout(catchUpTimer);
              catchUpTimer = setTimeout(reconcile, TTS_SSE_CATCH_UP_MS - waited);
              return;
            }
            if (sseDeliveredForNodeRef.current === llmNodeId) {
              // Part of this node's audio already arrived via SSE — a
              // full-file load would duplicate it. Reconnect and let the
              // replayed stream fill the gap (and fire all_complete,
              // which advances the chain). On a return to the page the
              // stream has just been reconnected (reconnectOnReturn).
              if (!foreground) {
                console.warn('[VoiceSession] TTS SSE stalled mid-stream — reconnecting for node', llmNodeId);
                ttsSSERef.current.reconnect();
              }
            } else if (restDeliveredForNodeRef.current !== llmNodeId) {
              console.warn('[VoiceSession] TTS SSE silent but generation complete — REST delivery for node', llmNodeId);
              setTtsGenerating(false);
              deliverFullTtsRef.current(res.data.node.audio_tts_url);
            }
          } else if (res.data.status === 'failed' && closingRef.current) {
            finishGenerating();
          } else if (res.data.status === 'failed') {
            soundReplyFailure(llmNodeId, turn);
            setReplyHidden(true);
            setHasError(true);
            finishGenerating();
            setPhase('ready');
          }
        } catch (_) {
          // Transient — retry on the next tick.
        }
      }
    };

    const intervalId = setInterval(reconcile, TTS_RECOVERY_POLL_MS);
    const stopListening = onPageReturn(() => reconcile({ foreground: true }));
    return () => {
      cancelled = true;
      clearInterval(intervalId);
      clearTimeout(catchUpTimer);
      stopListening();
    };
  }, [phase, ttsGenerating, llmNodeId, soundReplyFailure, finishGenerating]);

  // Clear error indicator after a few seconds
  useEffect(() => {
    if (hasError) {
      const timer = setTimeout(() => setHasError(false), 3000);
      return () => clearTimeout(timer);
    }
  }, [hasError]);

  // Called in the press. The same press asks for a live conversation, which
  // listens to the recording once there is one; without it (or where it can't
  // start) the recording is all there is.
  const startRecording = useCallback(() => {
    const nodeId = threadParentIdRef.current;
    const sound = live ? liveCall.press(nodeId) : null;
    if (!sound) {
      streaming.startStreaming(nodeId);
      return;
    }
    entryNotedRef.current = false;
    if (audio.isPlaying) audio.pause();
    streaming.startStreaming(nodeId, { audio: sound, live: true }).then((records) => {
      if (records) liveCall.open({ nodeId, entry: nodeId ? null : entry });
      else liveCall.reset();
    });
  }, [streaming, live, liveCall, audio, entry]);

  const handleStart = useCallback(() => {
    if (Date.now() < noRecordUntilRef.current) return;
    if (closingRef.current) {
      handleContinueRef.current();
      return;
    }
    turnRef.current += 1;
    // The last turn's reply (a failed one too) is not this turn's.
    setReplyHidden(true);
    // A refusal's sentence (#648) never goes into the new recording; the
    // tap also lets WebKit speak a later one outside a gesture.
    stopSpeaking();
    primeSpeech();
    setPhase('recording');
    setHasError(false);
    startSilentAudio(); // User gesture context — activates iOS lock screen controls
    armLongRecordingAlert();
    startRecording();
  }, [startRecording, startSilentAudio, armLongRecordingAlert]);

  const finalizeRecording = useCallback(({ gaveWay = false } = {}) => {
    // Pass workflow params so the server can kick off LLM + TTS without
    // waiting for the frontend to foreground.
    const extraParams = {};
    if (threadParentIdRef.current) extraParams.parent_id = threadParentIdRef.current;
    else if (entry) extraParams.entry = entry;
    if (model) extraParams.model = model;
    // The page has said that Loore answers after Stop.
    if (gaveWay) extraParams.gave_way = true;
    // Keep silent audio playing until stopStreaming completes — on iOS it's the
    // only thing preventing the OS from suspending JS while the final chunk
    // upload and finalize request are in flight.
    streaming.stopStreaming(extraParams).finally(() => {
      voiceTiming.mark('finalize_acked');
      stopSilentAudio();
    });
  }, [streaming, stopSilentAudio, model, entry]);

  const stoppedAtRef = useRef(0);
  const handleStop = useCallback(() => {
    voiceTiming.startTurn();
    setIsStopping(true);
    // Unlock audio on desktop Safari/Chrome during user gesture.
    // Skip on iOS — autoplay is blocked there regardless, and the silent audio
    // playback conflicts with active Bluetooth mic streams (crashes headphones).
    if (!isIOS) audio.warmup();
    // A live conversation sends what has no answer yet, and says how it goes
    // on (onOver, below).
    stoppedAtRef.current = Date.now();
    if (liveCall.stop()) return;
    if (live) streaming.along.goOn({ stopped: true });
    finalizeRecording({ gaveWay: live });
  }, [audio, live, liveCall, streaming, finalizeRecording]);
  handleStopRef.current = handleStop;

  // ── How a live conversation goes on on this page ─────────────────────
  const entryNotedRef = useRef(false);
  // The next turn hangs under *node*; a reload goes on there.
  const goOnUnder = (node) => {
    threadParentIdRef.current = node ?? null;
    const url = new URL(window.location);
    if (node != null) url.searchParams.set('parent', String(node));
    else url.searchParams.delete('parent');
    url.searchParams.delete('resume');
    window.history.replaceState({}, '', url);
  };
  // There is no answer to what was said last: said and shown as after a
  // recording (onComplete above).
  const refuseLiveTurn = ({ code, message }) => {
    if (code === LENGTH_REFUSAL) {
      refuseForThreadLength(message);
      return;
    }
    sayTurnRefusal(code);
    if (code === AI_USAGE_REFUSAL) {
      if (onAiUsageRefusedRef.current) onAiUsageRefusedRef.current('thread');
      return;
    }
    const text = message || REFUSAL_SENTENCES[code];
    // Those two have a banner and a dialog of their own (api.js).
    if (text && !['subscription_required', 'free_period_not_started'].includes(code)) {
      addToast(text, 8000);
    }
    if (code === APPROVAL_REFUSAL && onApprovalPendingRef.current) onApprovalPendingRef.current();
  };
  // The conversation is over, and Loore closes it (call/closing.js). Without a
  // *replyId* there is nothing (more) to say.
  const closeConversation = ({
    replyId, placeId, aloud, tools,
  }) => {
    voiceTiming.endTurn();
    audio.stop();
    stopSilentAudio();
    setIsStopping(false);
    setPhase('ready');
    noRecordUntilRef.current = stoppedAtRef.current + RECORD_AFTER_STOP_MS;
    if (!replyId) {
      if (placeId) goOnUnder(placeId);
      if (onLiveOver) onLiveOver({ reason: 'closed', node: placeId || null });
      return;
    }
    closingRef.current = createClosing({
      replyId, placeId, aloud, tools,
    });
    setClosing(closingRef.current.view());
    goOnUnder(replyId);
    setLlmNodeId(replyId);
  };
  // It is over without a word: the thread goes on where it stood.
  const endClosing = (event) => {
    tellClosing(event);
    const { parent } = closingRef.current.view();
    closingRef.current = null;
    setClosing(null);
    finishGenerating();
    leftNodeRef.current = llmNodeIdRef.current;
    setLlmNodeId(null);
    goOnUnder(parent);
    if (onLiveOver) onLiveOver({ reason: 'closed', node: parent });
  };
  liveHandlersRef.current = {
    onNode: (node) => {
      goOnUnder(node);
      if (!entryNotedRef.current && onEntrySavedRef.current) onEntrySavedRef.current();
      entryNotedRef.current = true;
      if (onLiveNode) onLiveNode(node);
    },
    onOver: (how) => {
      if (how.reason === 'recording') {
        const stopped = how.why === 'finalize';
        goOnUnder(how.parentId);
        streaming.along.goOn({ stopped });
        if (stopped) {
          // Also when nobody pressed Stop: three minutes without a word.
          setIsStopping(true);
          finalizeRecording();
        }
        return;
      }
      streaming.along.over();
      stopSilentAudio();
      setIsStopping(false);
      if (how.node) goOnUnder(how.node);
      if (how.closing) {
        if (how.entryId && onEntrySavedRef.current) onEntrySavedRef.current();
        closeConversation({
          replyId: how.replyId, placeId: how.node, aloud: how.aloud, tools: how.tools,
        });
        if (how.why === 'quiet') addToast(NOBODY_SPOKE_TEXT, 8000);
        return;
      }
      if (how.reason === 'answered') {
        // As after a recording: the usual reply is on its way.
        lastUserNodeIdRef.current = how.entryId || how.node || null;
        setPhase('processing');
        audio.stop();
        if (onEntrySavedRef.current) onEntrySavedRef.current();
        voiceTiming.setTurnNode(how.replyId);
        voiceTiming.mark('llm_node_known');
        setLlmNodeId(how.replyId);
        return;
      }
      setPhase('ready');
      noRecordUntilRef.current = stoppedAtRef.current + RECORD_AFTER_STOP_MS;
      if (how.reason === 'refused') {
        if (how.entryId && onEntrySavedRef.current) onEntrySavedRef.current({ warning: true });
        refuseLiveTurn(how);
      } else if (how.reason === 'quiet') {
        addToast(NOBODY_SPOKE_TEXT, 8000);
      }
      // Loore's closing turn was left out: a change waits in this thread.
      if (how.reason !== 'refused' && how.code === APPROVAL_REFUSAL
          && onApprovalPendingRef.current) onApprovalPendingRef.current();
      if (onLiveOver) onLiveOver({ reason: how.reason, node: how.node || null });
    },
    onGone: () => {
      stopSilentAudio();
      streaming.cancelStreaming();
      setIsStopping(false);
      setPhase('ready');
      if (onInterruptedLeft) onInterruptedLeft();
    },
  };

  const handleContinue = useCallback((extraReset) => {
    if (Date.now() < noRecordUntilRef.current) return;
    turnRef.current += 1;
    leaveClosing();
    voiceTiming.endTurn();
    audio.stop();
    ttsSSE.disconnect();
    ttsSSE.reset();
    leftNodeRef.current = llmNodeIdRef.current;
    setLlmNodeId(null);
    ttsTriggeredForNodeRef.current = null;
    completionHandledForNodeRef.current = null;
    queueLengthRef.current = 0;
    provisionalChapterRef.current = {};
    ttsAttemptAtRef.current = null;
    sseDeliveredForNodeRef.current = null;
    restDeliveredForNodeRef.current = null;
    // Keep threadParentIdRef — continues the conversation thread

    setTtsGenerating(false);
    firstChunkRef.current = true;
    // New turn → fresh audio queue; drop any in-flight retrieval chain.
    pendingContinuationRef.current = null;
    continuingChainRef.current = false;
    awaitingNextNodeRef.current = false;
    nextChapterTitleRef.current = null;
    transcriptRef.current = '';
    setHasError(false);
    if (extraReset) extraReset();
    streaming.cancelStreaming();
    stopSpeaking();
    primeSpeech();
    // Go straight to recording — skip the ready phase
    setPhase('recording');
    startSilentAudio(); // User gesture context
    armLongRecordingAlert();
    startRecording();
    // leaveClosing uses only refs and setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audio, ttsSSE, streaming, startRecording, startSilentAudio, armLongRecordingAlert]);

  handleContinueRef.current = handleContinue;

  const setThreadParentId = useCallback((id) => {
    threadParentIdRef.current = id;
    const url = new URL(window.location);
    url.searchParams.set('parent', String(id));
    window.history.replaceState({}, '', url);
  }, []);

  // The node the next turn hangs under: the last finished reply, else
  // the thread node the session opened on. A glean (#435) starts there.
  const getThreadParentId = useCallback(() => threadParentIdRef.current, []);

  const handleCancelProcessing = useCallback((extraReset) => {
    // Parent next recording to the user node (not the LLM node).
    // The cancelled LLM response completes async as a dead-end sibling.
    if (lastUserNodeIdRef.current) {
      threadParentIdRef.current = lastUserNodeIdRef.current;
      if (onCancelledRef.current) onCancelledRef.current(lastUserNodeIdRef.current);
    }
    turnRef.current += 1;
    voiceTiming.endTurn();
    stopSilentAudio();
    audio.stop();
    ttsSSE.disconnect();
    ttsSSE.reset();
    setPhase('ready');
    leftNodeRef.current = llmNodeIdRef.current;
    setLlmNodeId(null);
    ttsTriggeredForNodeRef.current = null;
    completionHandledForNodeRef.current = null;
    queueLengthRef.current = 0;
    provisionalChapterRef.current = {};
    ttsAttemptAtRef.current = null;
    sseDeliveredForNodeRef.current = null;
    restDeliveredForNodeRef.current = null;
    setTtsGenerating(false);
    firstChunkRef.current = true;
    // New turn → fresh audio queue; drop any in-flight retrieval chain.
    pendingContinuationRef.current = null;
    continuingChainRef.current = false;
    awaitingNextNodeRef.current = false;
    nextChapterTitleRef.current = null;
    transcriptRef.current = '';
    if (extraReset) extraReset();
    streaming.cancelStreaming();
  }, [audio, ttsSSE, streaming, stopSilentAudio]);

  // Resume an interrupted session (continue recording from where it left off).
  // mimeType is the family-only mime ('audio/webm' or 'audio/mp4') from the
  // /drafts/interrupted payload — required so the recorder records in the
  // same family chunk 0 was uploaded with (otherwise the server rejects with
  // mime_mismatch).
  const handleResumeSession = useCallback(({ sessionId, draftId, chunkCount, parentId: draftParentId, mimeType }) => {
    turnRef.current += 1;
    if (closingRef.current) {
      leaveClosing();
      audio.stop();
      ttsSSE.disconnect();
      setTtsGenerating(false);
      leftNodeRef.current = llmNodeIdRef.current;
      setLlmNodeId(null);
    }
    // Restore thread context so finalization uses the correct parent
    if (draftParentId != null) {
      threadParentIdRef.current = draftParentId;
      // Update URL to reflect the thread context
      const url = new URL(window.location);
      url.searchParams.set('parent', String(draftParentId));
      url.searchParams.delete('resume');
      window.history.replaceState({}, '', url);
    }
    stopSpeaking();
    setPhase('recording');
    setHasError(false);
    startSilentAudio();
    armLongRecordingAlert();
    streaming.resumeStreaming(sessionId, draftId, chunkCount, mimeType);
    // leaveClosing uses only refs and setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [streaming, startSilentAudio, armLongRecordingAlert, audio, ttsSSE]);

  const { mute: muteLiveCall } = liveCall;
  const handlePauseRecording = useCallback(() => {
    if (isLive) { muteLiveCall(true); return; }
    streaming.pauseRecording();
  }, [streaming, isLive, muteLiveCall]);

  const handleResumeRecording = useCallback(() => {
    if (isLive) { muteLiveCall(false); return; }
    // Restart the silent keepalive inside the user-gesture context (lock
    // screen play press) so the lock screen flips back to "playing".
    const el = silentAudioRef.current?.el;
    if (el) el.play().catch(() => {});
    streaming.resumeRecording();
  }, [streaming, isLive, muteLiveCall]);

  // Pause the silent keepalive ONLY during a mic interruption. iOS
  // lock-screen controls follow the audio ELEMENT's actual state, not the
  // declared MediaSession playbackState — a still-playing keepalive made
  // the lock screen show a Pause button during an interruption, hiding the
  // play/resume affordance (#245 field test). During an interruption the
  // OS holds the audio session anyway, so there is nothing to keep alive.
  //
  // A plain user pause must NOT pause the keepalive: it is what preserves
  // the page's audio session on iOS, and tearing it down killed the
  // capture side — resume() then "recorded" silence (duration ticking, no
  // words; #245 field test round 4, regression from round 2).
  useEffect(() => {
    const el = silentAudioRef.current?.el;
    if (!el || phase !== 'recording') return;
    if (streaming.isInterrupted) {
      el.pause();
    } else if (!streaming.isPaused) {
      el.play().catch(() => {});
    }
  }, [streaming.isInterrupted, streaming.isPaused, phase]);

  // iOS lock screen controls
  useMediaSession({
    phase,
    isPaused: isLive ? liveCall.muted : streaming.isPaused,
    duration: streaming.duration,
    handlePauseRecording,
    handleResumeRecording,
    handleStop,
    handleCancelProcessing,
    ttsTitle,
  });

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      turnRef.current += 1;
      // A refusal's sentence goes with the screen (#651), its clip and its
      // wait for the browser's speech too, as on the iPhone.
      stopSpeaking();
      stopSilentAudio();
      audio.stop();
      ttsSSE.disconnect();
      streaming.cancelStreaming();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return {
    phase,
    isStopping,
    isPaused: streaming.isPaused,
    hasError,
    isOnline,
    // The turn's reply node once the server has named it: while it is
    // still written and spoken too (#367), when onLLMComplete hasn't run.
    // Null once it failed or was refused, and from the next Record.
    // Nor a closing turn that has no word yet: it may go away.
    replyNodeId: replyHidden || (closing && !closing.text) ? null : llmNodeId,
    closing,
    llmData,
    streaming,
    liveCall,
    audio,
    ttsGenerating,
    handleStart,
    handleStop,
    handlePauseRecording,
    handleResumeRecording,
    handleContinue,
    handleResumeSession,
    handleCancelProcessing,
    setThreadParentId,
    getThreadParentId,
    refuseForUsageLimit,
  };
}
