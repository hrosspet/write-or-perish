import React, { useState, useCallback, useRef, useEffect, useId } from 'react';
import { useLocation, useSearchParams, useNavigate, Link } from 'react-router-dom';
import { FaPlay, FaPause, FaUndo, FaRedo, FaKeyboard } from 'react-icons/fa';
import ClosingTurn from '../call/ClosingTurn';
import { useVoiceSession } from '../hooks/useVoiceSession';
import { useAsyncTaskPolling } from '../hooks/useAsyncTaskPolling';
import { useUser } from '../contexts/UserContext';
import {
  GLEAN_QUESTION, NEWS, WORLD_RISKS, chosenSource, gleanLine, gleanPath,
  gleanSourcesOf, saveGleanSource,
} from '../utils/gleanSources';
import { GleanSourceCell } from '../components/GleanSourceGroup';
import { useInterruptedRecovery } from '../hooks/useInterruptedRecovery';
import RecoveryBanner from '../components/RecoveryBanner';
import EcgAnimation from '../components/EcgAnimation';
import OfflineBanner from '../components/OfflineBanner';
import ProposalInline from '../components/ProposalInline';
import ToolApprovalDialog from '../components/ToolApprovalDialog';
import { useToolApprovals } from '../hooks/useToolApprovals';
import { voiceWaitingLine } from '../utils/toolApprovals';
import { useToast } from '../contexts/ToastContext';
import { isSpendBlocked, notifySpendBlocked, spendCapToastMessage } from '../utils/spendCap';
import { isSubscriptionRequired, notifySubscriptionRequired } from '../utils/subscription';
import { isAiAllowed } from '../utils/aiUsage';
import {
  THREAD_LIMIT_TEXT, THREAD_NOTICE_TEXT, THREAD_TOO_LONG_CODE,
} from '../utils/threadLength';
import {
  GLEAN_DAY_DONE_REFUSAL, REFUSAL_SENTENCES, primeSpeech, sayRefusal,
} from '../utils/spokenRefusal';
import api from '../api';
import { entryQuestion, questionAt, EVERYDAY_QUESTION } from '../utils/entryPrompt';
import { useReflectionSignals } from '../components/cohort/reflectionSignals';
import FirstReflectionClosed, { useFirstReflectionLimit } from '../components/FirstReflectionClosed';
import RecordingNotice from '../components/RecordingNotice';
import CallScreen from '../call/CallScreen';
import { errandOffer } from '../utils/errands';
import { whenShown } from '../utils/whenOpened';

const ErrandOffer = whenShown(() => import('../components/ErrandOffer'));

// Chain-chapter numerals — turns cap at a handful of nodes (tool-round
// budget), so a static list covers it.
const ROMAN = ['I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII'];

function formatDuration(seconds) {
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
}

function WaveformBars({ animated = true }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '3px', height: '32px', justifyContent: 'center' }}>
      {Array.from({ length: 24 }).map((_, i) => (
        <div
          key={i}
          style={{
            width: '2px',
            background: 'var(--accent)',
            borderRadius: '1px',
            opacity: 0.6,
            animation: animated ? `waveBarVoice 1.2s ease-in-out ${i * 0.05}s infinite alternate` : 'none',
            height: animated ? undefined : '4px',
          }}
        />
      ))}
      <style>{`
        @keyframes waveBarVoice {
          0% { height: 4px; }
          100% { height: ${12 + Math.random() * 20}px; }
        }
      `}</style>
    </div>
  );
}

function PulsingDot({ color = 'var(--accent)' }) {
  return (
    <span style={{
      display: 'inline-block',
      width: '8px',
      height: '8px',
      borderRadius: '50%',
      background: color,
      animation: 'pulseDotVoice 1.5s ease-in-out infinite',
    }}>
      <style>{`
        @keyframes pulseDotVoice {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.3; }
        }
      `}</style>
    </span>
  );
}

function Spinner() {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" style={{ animation: 'spinVoice 1s linear infinite' }}>
      <circle cx="10" cy="10" r="8" fill="none" stroke="var(--accent)" strokeWidth="2" strokeDasharray="40 20" strokeLinecap="round" />
      <style>{`
        @keyframes spinVoice {
          from { transform: rotate(0deg); }
          to { transform: rotate(360deg); }
        }
      `}</style>
    </svg>
  );
}

const containerStyle = {
  display: 'flex',
  flexDirection: 'column',
  alignItems: 'center',
  justifyContent: 'center',
  minHeight: 'calc(100vh - 120px)',
  padding: '40px 24px',
  background: 'radial-gradient(ellipse at 50% 40%, rgba(196,149,106,0.06) 0%, transparent 70%)',
  position: 'relative',
};

// The Glean button under the record button (#435): a labeled pill, so
// it never reads as a second record button.
// What the Glean button does, for screen readers, by source.
const GLEAN_WHAT = {
  people: "Find today's tweets worth your time, from what you have said so far",
  [NEWS]: "Find today's news worth your time, from what you have said so far",
  [WORLD_RISKS]: "Find what in the Sentinel monitor's latest digest is worth your time, "
    + 'from what you have said so far',
};
// A news or World risks glean refused before any model call: nothing in
// the source yet, or the thread has read all of it.
const OTHER_SOURCE_REFUSALS = [
  'news_glean_empty', 'news_glean_done', 'world_risks_empty', 'world_risks_done',
];

const gleanButtonStyle = (enabled) => ({
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  gap: '8px',
  minWidth: '150px',
  minHeight: '44px',
  padding: '10px 24px',
  borderRadius: '999px',
  border: '1px solid var(--accent)',
  background: 'var(--accent-subtle)',
  color: 'var(--accent)',
  fontFamily: 'var(--sans)',
  fontSize: '0.95rem',
  fontWeight: 400,
  cursor: enabled ? 'pointer' : 'default',
  opacity: enabled ? 1 : 0.5,
});

// Its source arrow, the pill's right end (with more than one source).
const gleanCaretStyle = (enabled) => ({
  minHeight: '44px',
  padding: '0 20px 0 4px',
  borderRadius: '0 999px 999px 0',
  border: '1px solid var(--accent)',
  background: 'var(--accent-subtle)',
  cursor: enabled ? 'pointer' : 'default',
  opacity: enabled ? 1 : 0.5,
});

// Under the disabled record button while a change the AI proposed waits
// for the user's approval (the thread page's waiting line, centred).
const waitingLineStyle = {
  marginTop: '16px',
  maxWidth: '320px',
  background: 'none',
  border: 'none',
  padding: '4px 8px',
  cursor: 'pointer',
  fontFamily: 'var(--sans)',
  fontSize: '0.85rem',
  fontWeight: 300,
  lineHeight: 1.5,
  color: 'var(--accent)',
  textAlign: 'center',
};

// Shown instead of the record button when AI usage keeps the account (a
// fresh thread) or the thread Voice would continue away from AI. Voice mode
// sends what is said to a model to get a reply, so it does not record
// there. Same text as the server's refusal (backend/utils/llm_nodes.py) and
// the iPhone app.
export const VOICE_NEEDS_AI_TEXT = {
  account: "Voice mode needs AI to listen and reply. Your Default AI usage "
    + "is set to None, so Loore keeps your entries away from AI. You can "
    + "change it in Account settings.",
  thread: "Voice mode needs AI to listen and reply. AI usage in this thread "
    + "is set to None, so Loore keeps it away from AI. You can change it "
    + "when you edit the thread's entries, and the default for new entries "
    + "in Account settings.",
};

const needsAiLinkStyle = {
  fontFamily: 'var(--sans)',
  fontSize: '0.9rem',
  fontWeight: 300,
  color: 'var(--accent)',
  textDecoration: 'none',
  borderBottom: '1px solid var(--border)',
  paddingBottom: '2px',
};

// The way on from a thread too long for another reply (#648): a new thread
// (*onNewThread*: a fresh Voice session), and back to this one.
function ThreadLimitActions({ threadId, onNewThread }) {
  return (
    <div style={{ display: 'flex', gap: '24px', flexWrap: 'wrap', justifyContent: 'center', alignItems: 'center' }}>
      <button
        type="button"
        onClick={onNewThread}
        style={{
          padding: '10px 24px',
          background: 'transparent',
          border: '1px solid var(--accent)',
          borderRadius: '6px',
          color: 'var(--accent)',
          fontFamily: 'var(--sans)',
          fontSize: '0.85rem',
          cursor: 'pointer',
        }}
      >
        Start a new thread
      </button>
      {threadId && (
        <Link to={`/node/${threadId}`} style={needsAiLinkStyle}>
          Back to the thread
        </Link>
      )}
    </div>
  );
}

// Shown instead of the record button when the thread Voice would continue
// is too long for another reply (#648): every reply reads the whole
// thread. The way on is a new thread (*onNewThread*: a fresh Voice
// session). Same text as the server's refusal and the iPhone app.
// *footer*: shown under the buttons (a change still waiting's line).
export function VoiceThreadTooLong({
  threadId, onNewThread, message, footer = null, above = null,
}) {
  return (
    <div style={containerStyle}>
      {above}
      <p style={{
        fontFamily: 'var(--serif)',
        fontStyle: 'italic',
        fontSize: 'clamp(1.2rem, 2.5vw, 1.6rem)',
        fontWeight: 300,
        color: 'var(--text-muted)',
        margin: '0 0 32px 0',
        textAlign: 'center',
      }}>
        This thread is too long
      </p>
      <EcgAnimation active={false} dim={true} showScanline={false} />
      <p style={{
        fontFamily: 'var(--sans)',
        fontSize: '0.95rem',
        fontWeight: 300,
        color: 'var(--text-secondary)',
        lineHeight: 1.7,
        maxWidth: '380px',
        margin: '0 0 28px 0',
        textAlign: 'center',
      }}>
        {message || THREAD_LIMIT_TEXT}
      </p>
      <ThreadLimitActions threadId={threadId} onNewThread={onNewThread} />
      {footer}
    </div>
  );
}

export function VoiceNeedsAi({
  scope, threadId, onNewThread, limitMessage, footer = null, above = null,
}) {
  if (scope === 'too_long') {
    return (
      <VoiceThreadTooLong
        threadId={threadId} onNewThread={onNewThread} message={limitMessage}
        footer={footer} above={above}
      />
    );
  }
  return (
    <div style={containerStyle}>
      <p style={{
        fontFamily: 'var(--serif)',
        fontStyle: 'italic',
        fontSize: 'clamp(1.2rem, 2.5vw, 1.6rem)',
        fontWeight: 300,
        color: 'var(--text-muted)',
        margin: '0 0 32px 0',
        textAlign: 'center',
      }}>
        Voice mode needs AI
      </p>
      <EcgAnimation active={false} dim={true} showScanline={false} />
      <p style={{
        fontFamily: 'var(--sans)',
        fontSize: '0.95rem',
        fontWeight: 300,
        color: 'var(--text-secondary)',
        lineHeight: 1.7,
        maxWidth: '380px',
        margin: '0 0 28px 0',
        textAlign: 'center',
      }}>
        {VOICE_NEEDS_AI_TEXT[scope] || VOICE_NEEDS_AI_TEXT.account}
      </p>
      <div style={{ display: 'flex', gap: '24px', flexWrap: 'wrap', justifyContent: 'center' }}>
        {scope === 'thread' && threadId && (
          <Link to={`/node/${threadId}`} style={needsAiLinkStyle}>
            Back to the thread
          </Link>
        )}
        <Link to="/account#ai-usage" style={needsAiLinkStyle}>
          Account settings
        </Link>
      </div>
      {footer}
    </div>
  );
}

// Said on the banner of an interrupted recording where Voice mode is
// blocked and finishing it gets no reply: continuing reopens the mic only
// to finish that recording, and finalize saves it as an entry without a
// reply (backend VOICE_REPLY_SKIPPED_AI_USAGE, shown as a toast after).
export const FINISH_WITHOUT_REPLY_TEXT = "AI usage is set to None, so Loore "
  + "won't reply. If you continue, your recording is saved as an entry when "
  + "you finish.";
// ...and where the thread is too long for another reply (#648).
export const FINISH_TOO_LONG_TEXT = "This thread is too long for another AI "
  + "reply, so Loore won't reply. If you continue, your recording is saved as "
  + "an entry when you finish.";

// GET /voice/availability for the thread *parent* continues (none: the
// account's Default AI usage decides): `refusal` null when Voice may record
// there and reply, else what blocks it: the scope that keeps it away from
// AI ('account' | 'thread'), or 'too_long' when the thread is too long for
// another reply (#648). `threadLength` "notice" when it is getting long.
// Rejects when the server cannot be asked.
function fetchVoiceAvailability(parent) {
  return api.get('/voice/availability', parent != null ? { params: { parent } } : {})
    .then((res) => {
      const data = res.data || {};
      if (data.allowed !== false) {
        return { refusal: null, threadLength: data.thread_length || null };
      }
      if (data.code === THREAD_TOO_LONG_CODE) {
        return {
          refusal: 'too_long', threadLength: 'limit', message: data.error || null,
        };
      }
      return {
        refusal: data.scope === 'thread' ? 'thread' : 'account',
        threadLength: null,
      };
    });
}

function fetchVoiceRefusal(parent) {
  return fetchVoiceAvailability(parent).then((r) => r.refusal);
}

// Voice mode records only where a reply may follow: a fresh thread when the
// account's Default AI usage lets AI read it, a continued one (?parent= /
// ?resume=) when the server says the thread does (GET /voice/availability,
// the rule streaming init applies). A refusal while recording starts (a
// setting changed elsewhere) leads to the same message.
//
// An interrupted recording is still offered where Voice mode is blocked:
// this page is the web's only place to finish or discard one (Voice or
// dictation), so the check runs here and its banner comes before the block,
// as in the iPhone app.
export default function VoicePage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { user, refreshAccountDefaults } = useUser();
  const threadId = searchParams.get('parent') || searchParams.get('resume');
  // undefined while the server is asked; null: record; else the scope.
  const [refusal, setRefusal] = useState(threadId ? undefined : null);
  // "notice" when the thread is getting long (#648): a line on the screen.
  const [threadNotice, setThreadNotice] = useState(null);
  // The server's text for the limit (the thread's length, or an entry or
  // what it quotes too large), when it sent one.
  const [limitMessage, setLimitMessage] = useState(null);
  // A new thread (#648) starts a fresh session: its key changes.
  const [sessionKey, setSessionKey] = useState(0);
  const recovery = useInterruptedRecovery();
  // Continue was chosen on an interrupted recording while blocked: the
  // session stays mounted to finish it, and its ready phase shows the block.
  const [finishing, setFinishing] = useState(false);

  useEffect(() => {
    if (!threadId) {
      setRefusal(null);
      setThreadNotice(null);
      return undefined;
    }
    let cancelled = false;
    setRefusal(undefined);
    fetchVoiceAvailability(threadId)
      .then(({ refusal: scope, threadLength, message }) => {
        if (cancelled) return;
        setRefusal(scope);
        setThreadNotice(threadLength === 'notice' ? 'notice' : null);
        setLimitMessage(message || null);
      })
      .catch(() => {
        // Offline, or a server without the route: record as before; the
        // server still refuses a turn it may not reply to (init's 403
        // brings this message back).
        if (!cancelled) setRefusal(null);
      });
    return () => { cancelled = true; };
  }, [threadId]);

  // The thread is too long for another reply: Voice goes on in a new one,
  // a fresh session without a parent.
  const startNewThread = useCallback(() => {
    setRefusal(null);
    setThreadNotice(null);
    setLimitMessage(null);
    setFinishing(false);
    setSessionKey((k) => k + 1);
    navigate('/voice', { replace: true });
  }, [navigate]);

  // A new conversation goes by the account's AI usage, which can have changed
  // on another device (A.254).
  useEffect(() => {
    if (!threadId) refreshAccountDefaults?.();
  }, [threadId, refreshAccountDefaults]);

  const accountRefuses = !threadId && !!user && !isAiAllowed(user.default_ai_usage);
  const shown = accountRefuses ? 'account' : refusal;
  // The account can turn to None while a conversation is open here. The session
  // stays then, or its recording would be lost: its ready phase shows the block.
  const sessionOpenRef = useRef(false);
  const staysOpen = accountRefuses && !refusal && sessionOpenRef.current;
  if (shown === undefined || (shown && !recovery.checked)) {
    return <div style={containerStyle} />;
  }
  if (shown && !recovery.interruptedDraft && !finishing && !staysOpen) {
    return (
      <VoiceNeedsAi
        scope={shown} threadId={threadId} onNewThread={startNewThread}
        limitMessage={limitMessage}
      />
    );
  }
  sessionOpenRef.current = true;
  return (
    <VoiceSession
      key={`${sessionKey}:${threadId || ''}`}
      recovery={recovery}
      blocked={shown || null}
      threadId={threadId}
      threadNotice={threadNotice}
      onThreadNotice={setThreadNotice}
      limitMessage={limitMessage}
      onLimitMessage={setLimitMessage}
      onAiUsageRefused={(scope, message) => {
        if (scope === 'too_long' && message) setLimitMessage(message);
        setRefusal(scope);
      }}
      onFinishInterrupted={() => setFinishing(true)}
      onNewThread={startNewThread}
    />
  );
}

// Whether finishing *draft* (an interrupted recording) gets a reply, asked
// only where Voice mode is blocked so the banner can say what Continue leads
// to. Finalize applies the Voice rule to the thread the recording continues:
// the draft's own parent, else the page's (useVoiceSession keeps it), else
// the account's Default AI usage. undefined while asking (or no draft);
// null: a reply follows; else the scope that keeps it away from AI.
function useFinishRefusal(draft, pageParentId) {
  const parent = draft ? (draft.parent_id ?? pageParentId ?? null) : null;
  const [finishRefusal, setFinishRefusal] = useState(undefined);
  useEffect(() => {
    setFinishRefusal(undefined);
    if (!draft) return undefined;
    let cancelled = false;
    fetchVoiceRefusal(parent)
      .then((scope) => {
        if (!cancelled) setFinishRefusal(scope);
      })
      .catch(() => {
        // Unknown: no note. Finalize still refuses a reply AI usage keeps
        // out, and says so in its toast.
        if (!cancelled) setFinishRefusal(null);
      });
    return () => { cancelled = true; };
  }, [draft, parent]);
  return finishRefusal;
}

// *blocked*: the scope VoicePage blocks Voice mode for (null when it may
// record). The session is mounted while blocked only to finish an
// interrupted recording; its ready phase then shows the block, never the
// record button, and a ?resume= reply is not played.
function VoiceSession({
  recovery, blocked, threadId, threadNotice, onThreadNotice,
  limitMessage, onLimitMessage,
  onAiUsageRefused, onFinishInterrupted, onNewThread,
}) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const resumeId = searchParams.get('resume');
  const parentId = searchParams.get('parent');
  // Opened by a press on the person's own Home page (OWN_HOME_V1,
  // src/ownHome): its question stands on the screen until it is answered,
  // and recording starts by itself, once. The history entry forgets it at
  // once, so Back or a reload never switches the microphone on.
  const location = useLocation();
  const [fromOwnHome] = useState(
    location.state?.record ? { question: location.state.question || null } : null);
  const startByItselfRef = useRef(!!location.state?.record);
  useEffect(() => {
    if (location.state?.record) {
      navigate(`${location.pathname}${location.search}`, { replace: true, state: null });
    }
  }, [location, navigate]);

  const {
    interruptedDraft, checked: recoveryChecked, checkInterrupted, problem: recoveryProblem,
    handleDiscard, leaveThere, clearInterrupted, setAtStart,
  } = recovery;
  const finishRefusal = useFinishRefusal(blocked ? interruptedDraft : null, parentId);

  const [toolCallsMeta, setToolCallsMeta] = useState(null);
  const [llmContent, setLlmContent] = useState(null);
  const { addToast } = useToast();
  const setThreadParentIdRef = useRef(null);
  const lastLlmNodeIdRef = useRef(null);

  const { user, setUser, markHasOwnEntries } = useUser();
  const selectedModel = user?.preferred_model || null;
  // First letters (#849): the first reflection's limit, asked when the
  // screen opens on a thread and again after each reply (useFirstReflectionLimit).
  const [reflectionKey, setReflectionKey] = useState(threadId);
  const reflectionClosed = useFirstReflectionLimit(user, !!threadId, reflectionKey);
  // A fresh session asks the welcome question until the user's first entry
  // (#391); a continued thread keeps the everyday one.
  // Under an uninvited person's first question, until they answer it:
  // nothing, since Loore says it aloud first; in writing without its audio,
  // and where the screen was opened without playing it (from the thread).
  const questionUnder = (nodeId) => {
    const first = questionAt(user, nodeId);
    if (first) return first.spoken && resumeId ? null : first.text;
    return EVERYDAY_QUESTION;
  };

  // Glean (#435): a session opened from the Glean card (or continuing a
  // thread started there) shows a Glean button under the record button
  // once the thread has a recorded message. A glean is a live call; the
  // page waits for it ("Gleaning") and then opens the gleaning in text
  // mode. It is never read aloud.
  // It gleans the user's chosen source (NEWS_GLEAN_V1): People (the
  // tweets) unless they chose another; named on the button when they
  // have more than one.
  const gleanSources = gleanSourcesOf(user);
  const gleanSource = chosenSource(user, gleanSources);
  const gleanMode = searchParams.get('glean') === '1' && gleanSources.length > 0;
  // A continued thread has its messages already; a fresh one gets its
  // first when the server saves the recording.
  const [hasMessage, setHasMessage] = useState(!!threadId);
  // The last saved entry had no transcribed text (#513): no reply, so Glean
  // says why instead of waiting.
  const [lastEntryNoText, setLastEntryNoText] = useState(false);
  // The node a glean starts under: the last finished reply (or the node
  // the session opened on), or the turn's failed reply. Null while a
  // turn's reply is still coming.
  const [gleanAnchor, setGleanAnchor] = useState(
    !resumeId && parentId ? Number(parentId) : null);
  const [gleanStarting, setGleanStarting] = useState(false);
  const [gleanNodeId, setGleanNodeId] = useState(null);
  const gleanDescId = useId();
  const getThreadParentIdRef = useRef(null);
  // The reply that just finished took the thread to its limit (#648). The
  // session stays mounted, so its audio, the approval announcement after it
  // and a waiting change's dialog play out (a change waiting is decided
  // first); Continue gives way to the limit, and the ready screen shows
  // the block. (Unmounting here stopped the player mid-reply.)
  const [limitReached, setLimitReached] = useState(false);
  // A finished reply's `thread_length` and its text (llm-status, #648).
  const applyThreadLength = (threadLength, message) => {
    if (threadLength === undefined) return; // a server without it
    if (onThreadNotice) onThreadNotice(threadLength === 'notice' ? 'notice' : null);
    if (threadLength === 'limit') {
      if (onLimitMessage) onLimitMessage(message || null);
      setLimitReached(true);
    }
  };
  // What closes Voice mode here: the page's refusal, or the limit this
  // session's last reply reached.
  const blockedHere = blocked || (limitReached ? 'too_long' : null);

  // The AI's calls in this thread that wait for the user's approval
  // (Peter, 2026-11-12): no new turn starts until each is approved or
  // rejected. Looked up when the screen opens on a thread and after each
  // reply; the dialog opens by itself once the reply has been heard (its
  // audio ends saying a change waits), and the record button is disabled
  // meanwhile, with a line that opens it.
  const approvals = useToolApprovals();
  const waitingCount = approvals.pending.length;
  const recordBlocked = waitingCount > 0;
  // The thread's latest node: where the waiting calls are looked up, and
  // the thread page "Open the thread" leads to.
  const threadTip = () => lastLlmNodeIdRef.current
    ?? getThreadParentIdRef.current?.()
    ?? (threadId ? Number(threadId) : null);
  const refreshApprovals = approvals.refresh;
  useEffect(() => {
    if (threadId) refreshApprovals(Number(threadId), { open: false });
  }, [threadId, refreshApprovals]);

  const {
    phase, isStopping, hasError, isOnline, streaming, audio, handleStart, handleStop,
    handleContinue, handleResumeSession, handleCancelProcessing, setThreadParentId,
    handleResumeRecording, getThreadParentId, refuseForUsageLimit, replyNodeId, liveCall,
    closing,
  } = useVoiceSession({
    apiEndpoint: '/voice',
    ttsTitle: 'Voice',
    initialLlmNodeId: resumeId && !blocked ? Number(resumeId) : null,
    initialParentId: parentId ? Number(parentId) : null,
    model: selectedModel,
    aiUsage: user?.default_ai_usage || 'none',
    entry: gleanMode ? 'glean' : null,
    onAiUsageRefused,
    // The server saved the recording as an entry (#391). This does not wait
    // for the reply: if it fails or is skipped the entry still exists.
    onEntrySaved: (info) => {
      markHasOwnEntries();
      setHasMessage(true);
      setLastEntryNoText(!!info?.noText);
      // A new turn: Glean waits for its reply, so the glean reads it too.
      setGleanAnchor(null);
      // Saved without a reply: one reason is a change waiting here.
      if (info?.warning) refreshApprovals(threadTip(), { open: false });
    },
    onLLMComplete: (nodeId, content) => {
      lastLlmNodeIdRef.current = nodeId;
      // First letters (#849): the first reflection's limit is asked again
      // after each reply (the one that closes it ends it).
      setReflectionKey(nodeId);
      // Calls this reply made that wait for the user's approval.
      refreshApprovals(nodeId, { open: false });
      setGleanAnchor(getThreadParentIdRef.current?.() ?? nodeId);
      setLlmContent(content);
      // ProposalInline handles its own parsing + apply-status derivation
      // from tool_calls_meta. We just feed it the raw content + meta.
      api.get(`/nodes/${nodeId}/llm-status`).then(res => {
        if (res.data.tool_calls_meta) {
          setToolCallsMeta(res.data.tool_calls_meta);
        }
        // The thread grew with this turn (#648): the notice once it is
        // getting long, the limit (in place of the record button, once the
        // reply has played) when it has no room for another reply.
        applyThreadLength(res.data.thread_length,
          res.data.thread_length_message);
      }).catch(() => { /* non-fatal */ });
    },
    // The reply failed: no reply is coming, so Glean stops waiting for it.
    // The glean starts under the failed reply, which the server turns
    // into its parent, as for the Glean button under a failed reply in
    // text mode: it reads the user's message, never the failure.
    onLLMFailed: (nodeId) => setGleanAnchor(nodeId),
    // The user cancelled the reply: none is coming, so Glean starts under
    // their message instead of waiting for it (#514).
    onCancelled: (userNodeId) => setGleanAnchor(userNodeId),
    // The server refused a recording: a change waits here (one this page
    // had not seen, e.g. made on another device).
    onApprovalPending: () => refreshApprovals(threadTip(), { open: true }),
    // Every recording is a live conversation (LIVE_CALL_V1,
    // docs/LIVE-CALL.md). Stop's answer comes as after any recording.
    live: !!user?.live_call,
    craftMode: !!user?.craft_mode,
    onLiveNode: (nodeId) => { lastLlmNodeIdRef.current = nodeId; },
    onLiveOver: ({ node }) => {
      if (!node) return;
      setReflectionKey(node);
      setGleanAnchor(node);
    },
    onInterruptedLeft: checkInterrupted,
  });

  setThreadParentIdRef.current = setThreadParentId;
  getThreadParentIdRef.current = getThreadParentId;

  // First letters: in an invited person's private reflection only, the
  // reading record's "recording started" and "reply heard to its end".
  useReflectionSignals({ nodeId: threadId, phase, heardCount: audio.queueFinishedCount });

  const voiceReset = useCallback(() => {
    setLlmContent(null);
    setToolCallsMeta(null);
  }, []);

  // The glean runs live at the provider; this page waits for it and then
  // opens it in text mode (finished or failed: the thread page shows
  // either). Never handed to the voice session, so it is never spoken.
  const {
    status: gleanStatus, data: gleanData, error: gleanPollError,
  } = useAsyncTaskPolling(
    gleanNodeId ? `/nodes/${gleanNodeId}/llm-status` : null,
    { enabled: !!gleanNodeId, interval: 2000 },
  );
  // A poll that gives up (errors, or the 30-minute cap) opens the thread
  // page too, which keeps watching the glean: the Voice screen never
  // stays on "Gleaning" with its buttons disabled.
  useEffect(() => {
    if (!gleanNodeId) return;
    if (gleanStatus === 'failed'
        && gleanData?.error_code === GLEAN_DAY_DONE_REFUSAL) {
      // The thread has gleaned all of today's tweets (#717): refused
      // before any model call. Said aloud like the other refusals and
      // shown, and the Voice screen stays: there is no gleaning to open.
      sayRefusal(GLEAN_DAY_DONE_REFUSAL);
      addToast(gleanData.error || REFUSAL_SENTENCES[GLEAN_DAY_DONE_REFUSAL],
        8000);
      setGleanNodeId(null);
      return;
    }
    if (gleanStatus === 'failed' && OTHER_SOURCE_REFUSALS.includes(gleanData?.error_code)) {
      // A news or World risks glean with nothing (more) to read: refused
      // before any model call, shown, and the Voice screen stays.
      addToast(gleanData.error || 'Nothing new to glean there yet.', 8000);
      setGleanNodeId(null);
      return;
    }
    if (gleanPollError
        || ['completed', 'failed', 'cancelled'].includes(gleanStatus)) {
      navigate(`/node/${gleanNodeId}`);
    }
  }, [gleanNodeId, gleanStatus, gleanData, gleanPollError, navigate, addToast]);

  const gleaning = gleanStarting || !!gleanNodeId;
  const gleanReady = !!gleanAnchor && !gleaning && isOnline;
  const handleGlean = () => {
    if (!gleanReady) return;
    if (isSpendBlocked()) {
      notifySpendBlocked();
      addToast(spendCapToastMessage('glean'), 8000);
      return;
    }
    if (isSubscriptionRequired()) {
      notifySubscriptionRequired();
      return;
    }
    // The voice reply stops, its queue too (the player is global, so a
    // paused queue would follow the user to the gleaning's page).
    audio.stop();
    // Inside the tap, so a refusal can be said when it comes (#717).
    primeSpeech();
    setGleanStarting(true);
    api.post(gleanPath(gleanSource, gleanAnchor), {})
      .then((res) => {
        setGleanNodeId(res.data.llm_node_id || null);
        if (!res.data.llm_node_id && res.data.prompt_node_id) {
          navigate(`/node/${res.data.prompt_node_id}`);
        }
      })
      .catch((err) => {
        if (err?.response?.status !== 402) {
          addToast(err?.response?.data?.error || 'Could not start the glean.', 6000);
        }
      })
      .finally(() => setGleanStarting(false));
  };
  // Under the record button, once the thread has a recorded message. No
  // tooltip on the voice screen (Peter, 2026-10-14): the button is named
  // by its label, and screen readers still get the description (as the
  // app's VoiceOver hint), from text that is not shown. With several
  // sources its arrow opens the list of them, as on the thread page.
  const gleanButton = gleanMode && hasMessage ? (
    <>
      <GleanSourceCell
        sources={gleanSources}
        source={gleanSource}
        onSourceChange={(key) => saveGleanSource(key, setUser)}
        onGlean={handleGlean}
        busy={!gleanReady}
        buttonProps={{ 'aria-busy': gleaning, 'aria-describedby': gleanDescId }}
        buttonStyle={gleanButtonStyle(gleanReady)}
        caretStyle={gleanCaretStyle(gleanReady)}
        caretColor="var(--accent)"
        nameStyle={{ marginTop: '22px' }}
      >
        {gleaning ? (<><Spinner /><span>Gleaning</span></>) : null}
      </GleanSourceCell>
      <span id={gleanDescId} className="sr-only">
        {gleanAnchor || gleaning ? GLEAN_WHAT[gleanSource] || GLEAN_WHAT.people
          : lastEntryNoText ? "Glean needs a transcribed message. This one has no text."
          : "Glean waits for Loore's reply to your last message"}
      </span>
    </>
  ) : null;

  const displayTime = audio.cumulativeTime || 0;
  const displayDuration = audio.totalDuration || 0;
  // Chain-node chapters recorded by useVoiceSession as each node's audio
  // joins the queue (empty for single-node turns). Starts come from the
  // shared AudioContext resolver, which derives them from the LIVE
  // per-chunk durations — see chapterStartTime in AudioContext.
  const chapterStart = audio.chapterStartTime;
  const chapters = audio.currentAudio?.chapters || [];

  const formatTime = (seconds) => {
    if (isNaN(seconds) || !isFinite(seconds)) return '0:00';
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, '0')}`;
  };

  const handleSeek = (e) => {
    if (!displayDuration || displayDuration <= 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const percentage = Math.max(0, Math.min(1, x / rect.width));
    const newTime = percentage * displayDuration;
    if (isFinite(newTime)) {
      audio.seekToCumulativeTime(newTime);
    }
  };

  // Rendered in every phase so the user can escape to Text Mode. Anchored
  // to the top of the container (position: absolute) so it scrolls with
  // content instead of overlaying notes on small screens.
  // It continues the conversation on its thread page: the turn's reply
  // from the moment the server names it, while it is still written and
  // spoken (#367: speech starts before the text is done, and
  // onLLMComplete waits for the text; that page shows it as it is
  // written); else the thread's latest node. Only a conversation with
  // nothing saved yet opens a fresh Text Mode (2026-12-15: Text Mode
  // right after a reply was heard opened a fresh one).
  const textModeButton = (
    <button
      key="text-mode-btn"
      onClick={() => {
        const target = replyNodeId ?? threadTip();
        navigate(target ? `/node/${target}` : '/textmode');
      }}
      title="Continue in Text Mode"
      style={{
        position: 'absolute',
        top: '12px',
        right: '20px',
        background: 'none',
        border: '1px solid var(--border)',
        borderRadius: '6px',
        padding: '6px 12px',
        color: 'var(--text-muted)',
        fontFamily: 'var(--sans)',
        fontSize: '0.78rem',
        fontWeight: 300,
        cursor: 'pointer',
        display: 'inline-flex',
        alignItems: 'center',
        gap: '6px',
        zIndex: 50,
      }}
    >
      <FaKeyboard size={11} />
      <span>Text Mode</span>
    </button>
  );

  const controlButtonStyle = (active = true) => ({
    background: 'none',
    border: 'none',
    color: active ? 'var(--accent)' : 'var(--text-muted)',
    cursor: active ? 'pointer' : 'default',
    fontSize: '18px',
    padding: '8px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    transition: 'opacity 0.2s',
  });

  useEffect(() => { setAtStart(phase === 'ready'); }, [phase, setAtStart]);

  // Pause audio while recovery banner is visible
  const showRecovery = interruptedDraft && phase !== 'recording';
  const playAfterDismissRef = useRef(false);
  useEffect(() => {
    if (showRecovery && audio.isPlaying) {
      audio.pause();
    }
    if (!showRecovery && playAfterDismissRef.current) {
      playAfterDismissRef.current = false;
      audio.play();
    }
  }, [showRecovery, audio]);

  // The reply has been heard to its end, or nothing plays: the dialog of a
  // waiting change opens by itself now ("right after the reply"). The
  // player counts each queue that played to its end; the count when the
  // turn began is kept here. A reply paused partway doesn't count; the line
  // under the record button opens the dialog then.
  const finishedAtTurnStartRef = useRef(audio.queueFinishedCount);
  useEffect(() => {
    if (phase === 'processing' || phase === 'recording') {
      finishedAtTurnStartRef.current = audio.queueFinishedCount;
    }
    // Only a new phase starts a turn: the count is read, not watched.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase]);
  const replyHeard = !showRecovery && (phase === 'ready' || (phase === 'playback'
    && !audio.generatingTTS
    && (!audio.currentAudio
      || audio.queueFinishedCount > finishedAtTurnStartRef.current)));
  const setApprovalsOpen = approvals.setOpen;
  useEffect(() => {
    if (recordBlocked && replyHeard) setApprovalsOpen(true);
  }, [recordBlocked, replyHeard, setApprovalsOpen]);

  // The thread page's dialog, without "Later": deciding is the way on in
  // Voice mode. "Open the thread" leaves for the thread page, where it
  // works as everywhere else.
  const approvalDialog = (
    <ToolApprovalDialog
      voice
      open={approvals.open && approvals.groups.length > 0}
      items={approvals.groups[0]}
      busy={approvals.busy}
      errors={approvals.errors}
      onDecide={approvals.decide}
      onClose={() => {}}
      onOpenThread={() => {
        const tip = threadTip();
        navigate(tip ? `/node/${tip}` : '/textmode');
      }}
    />
  );
  const waitingLine = recordBlocked ? (
    <button
      type="button"
      onClick={() => setApprovalsOpen(true)}
      style={waitingLineStyle}
    >
      {voiceWaitingLine(waitingCount)}{' · Review'}
    </button>
  ) : null;
  const canRecord = isOnline && !gleaning && !recordBlocked;
  // Loore's closing turn after a live conversation: beside Record while it is
  // made, and its words when they are there.
  const isClosing = !!closing && (closing.line || !!closing.text);
  const closingTurn = isClosing ? <ClosingTurn closing={closing} /> : null;

  const startRecording = () => {
    // Block before any recording starts — a long recording stopped
    // only at the end would be lost work (issue #85).
    if (isSpendBlocked()) {
      notifySpendBlocked();
      addToast(spendCapToastMessage('record'), 8000);
      // ...and says it (#651): the user may not be looking.
      refuseForUsageLimit();
      return;
    }
    // Payments on, no AI replies (#438): Voice mode is paused.
    if (isSubscriptionRequired()) {
      notifySubscriptionRequired();
      return;
    }
    // It leaves the closing turn to itself, too.
    if (isClosing) handleContinue(voiceReset);
    else handleStart();
  };
  // The press was on their Home page: this screen is its answer.
  useEffect(() => {
    if (!startByItselfRef.current || phase !== 'ready' || !recoveryChecked) return;
    startByItselfRef.current = false;
    if (canRecord && !blockedHere && !interruptedDraft) startRecording();
  });
  const recordTitle = recordBlocked
    ? 'Approve or reject the waiting change first' : undefined;

  if (!recoveryChecked) {
    return <div style={containerStyle}>{textModeButton}</div>;
  }

  if (showRecovery) {
    // The reply goes on playing once nothing is offered any more.
    const dismiss = (how) => {
      if (phase === 'playback') playAfterDismissRef.current = true;
      how();
    };
    return (
      <div style={containerStyle}>
        {!blocked && textModeButton}
        <RecoveryBanner
          draft={interruptedDraft}
          note={blocked && finishRefusal
            ? (finishRefusal === 'too_long' ? FINISH_TOO_LONG_TEXT
              : FINISH_WITHOUT_REPLY_TEXT)
            : null}
          problem={recoveryProblem}
          onContinue={() => {
            // No spend-cap check: resuming finishes a recording that has
            // already started, which is always allowed (#341). Where Voice
            // mode is blocked, the same holds: this reopens the mic only for
            // that recording, and finalize decides whether a reply follows.
            const {
              session_id, id, chunk_count, parent_id, streaming_mime_type,
              recorded_seconds, live_elsewhere,
            } = interruptedDraft;
            if (blocked && onFinishInterrupted) onFinishInterrupted();
            playAfterDismissRef.current = false;
            clearInterrupted();
            handleResumeSession({
              sessionId: session_id,
              draftId: id,
              chunkCount: chunk_count,
              parentId: parent_id,
              mimeType: streaming_mime_type,
              recordedSeconds: recorded_seconds,
              takeOver: live_elsewhere,
            });
          }}
          onDiscard={() => dismiss(handleDiscard)}
          onLeave={() => dismiss(leaveThere)}
        >
          <EcgAnimation active={false} dim={true} showScanline={false} />
        </RecoveryBanner>
      </div>
    );
  }

  // Blocked: no fresh turn. Shown after an interrupted recording was
  // finished or could not be resumed, or once a reply took the thread to
  // its limit. A change still waiting keeps its line and dialog here: it is
  // decided first.
  // First letters (#849): before the free period starts, Voice opens only
  // on the first reflection (the server refuses any other thread). Once its
  // limit is reached, and the reply that closed it has played, the record
  // button gives way to a button that opens the dialog; the conversation is
  // read on its page.
  if (reflectionClosed && phase === 'ready') {
    return (
      <div style={containerStyle}>
        {closingTurn}
        <FirstReflectionClosed
          readPath={`/node/${getThreadParentId?.() || threadId}`}
          style={{ margin: '0 auto' }}
        />
      </div>
    );
  }

  if (blockedHere && phase === 'ready') {
    return (
      <>
        <VoiceNeedsAi
          scope={blockedHere}
          threadId={getThreadParentId?.() || threadId}
          onNewThread={onNewThread}
          limitMessage={limitMessage}
          footer={waitingLine}
          above={closingTurn}
        />
        {approvalDialog}
      </>
    );
  }

  // --- READY / RECORDING STATE ---
  if (phase === 'ready' || phase === 'recording') {
    // The thread's newest message: the page's own ids are of its opening.
    // Glean asks its own question until the thread has a message.
    const gleanAsks = gleanMode && !hasMessage;
    let question = entryQuestion(user);
    if (gleanAsks) question = GLEAN_QUESTION;
    else if (fromOwnHome?.question && !lastLlmNodeIdRef.current) question = fromOwnHome.question;
    else if (threadId) question = questionUnder(getThreadParentId?.() || threadId);
    if (phase === 'recording' && user?.live_call) {
      return (
        <CallScreen
          live={liveCall}
          question={question}
          time={formatDuration(streaming.duration || 0)}
          isStopping={isStopping}
          isPaused={streaming.isPaused}
          onStop={handleStop}
          onResume={handleResumeRecording}
        >
          {textModeButton}
        </CallScreen>
      );
    }
    return (
      <div style={containerStyle}>
        {textModeButton}
        {phase === 'ready' && closingTurn}
        {question && !(phase === 'ready' && isClosing) && <p style={{
          fontFamily: 'var(--serif)',
          fontStyle: 'italic',
          fontSize: 'clamp(1.2rem, 2.5vw, 1.6rem)',
          fontWeight: 300,
          color: 'var(--text-muted)',
          marginBottom: gleanAsks ? '10px' : '40px',
          maxWidth: '640px',
          textAlign: 'center',
        }}>
          {question}
        </p>}
        {gleanAsks && (
          <p style={{
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
            fontWeight: 300,
            color: 'var(--text-muted)',
            lineHeight: 1.6,
            margin: '0 0 40px 0',
            maxWidth: '560px',
            textAlign: 'center',
          }}>
            {gleanLine(gleanSource)}
          </p>
        )}

        <EcgAnimation
          key={phase}
          active={phase === 'recording' && !streaming.isPaused}
          dim={phase === 'ready'}
          showScanline={phase === 'recording' && !streaming.isPaused}
        />

        {phase === 'recording' && (
          <WaveformBars animated={!isStopping && !streaming.isPaused} />
        )}

        {phase === 'recording' && (
          <p style={{
            fontFamily: 'var(--sans)',
            fontSize: '1.2rem',
            fontWeight: 300,
            color: 'var(--text-secondary)',
            margin: '16px 0 32px 0',
            letterSpacing: '0.1em',
          }}>
            {formatDuration(streaming.duration || 0)}
            {streaming.isPaused && ' · paused'}
          </p>
        )}

        {phase === 'recording' && streaming.isInterrupted && (
          <p style={{
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
            fontWeight: 300,
            color: 'var(--error)',
            margin: '0 0 24px 0',
            maxWidth: '320px',
            lineHeight: 1.5,
          }}>
            {streaming.interruptionLine || 'Recording paused — another app took the microphone. '
              + 'Everything up to the interruption is saved.'}
          </p>
        )}

        {phase === 'recording' && streaming.notice && (
          <p role="status" style={{
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
            fontWeight: 300,
            color: 'var(--accent)',
            margin: '0 0 24px 0',
            maxWidth: '320px',
            lineHeight: 1.5,
            textAlign: 'center',
          }}>
            <RecordingNotice notice={streaming.notice} />
          </p>
        )}

        {phase === 'ready' && <OfflineBanner />}

        {phase === 'ready' && threadNotice === 'notice' && (
          <p role="status" style={{
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
            fontWeight: 300,
            color: 'var(--text-muted)',
            lineHeight: 1.6,
            maxWidth: '380px',
            margin: '0 0 20px 0',
            textAlign: 'center',
          }}>
            {THREAD_NOTICE_TEXT}
          </p>
        )}

        {hasError && phase === 'ready' && (
          <div style={{ marginBottom: '16px' }}>
            <PulsingDot color="var(--error)" />
          </div>
        )}

        {phase === 'ready' && (
          <button
            onClick={startRecording}
            disabled={!canRecord}
            title={recordTitle}
            aria-label="Record"
            style={{
              width: '72px', height: '72px', borderRadius: '50%',
              border: `2px solid ${isOnline ? 'var(--accent)' : 'var(--text-muted)'}`,
              background: 'transparent',
              cursor: canRecord ? 'pointer' : 'not-allowed',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              transition: 'all 0.2s ease',
              opacity: canRecord ? 1 : 0.4,
            }}
          >
            <svg width="24" height="24" viewBox="0 0 24 24" fill={isOnline ? 'var(--accent)' : 'var(--text-muted)'}>
              <circle cx="12" cy="12" r="8" />
            </svg>
          </button>
        )}

        {phase === 'ready' && waitingLine}

        {phase === 'ready' && isClosing && (
          <ProposalInline
            size="roomy"
            content={llmContent}
            nodeId={lastLlmNodeIdRef.current}
            toolCallsMeta={toolCallsMeta}
            onContentChange={setLlmContent}
            onError={(msg, ms) => addToast(msg, ms)}
          />
        )}

        {phase === 'ready' && gleanButton}

        {phase === 'recording' && (
          streaming.isPaused && !isStopping ? (
            // Paused (mic interruption or lock-screen pause): a single Play
            // button. Stopping is play-then-stop — one state, one action.
            <button
              onClick={handleResumeRecording}
              title="Resume recording"
              style={{
                width: '72px', height: '72px', borderRadius: '50%',
                border: '2px solid var(--accent)',
                background: 'transparent',
                cursor: 'pointer',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                transition: 'all 0.2s ease',
              }}
            >
              <svg width="24" height="24" viewBox="0 0 24 24" fill="var(--accent)">
                <path d="M8 5v14l11-7z" />
              </svg>
            </button>
          ) : (
            <button
              onClick={() => { if (!isStopping) handleStop(); }}
              style={{
                width: '72px', height: '72px', borderRadius: '50%',
                border: '2px solid var(--accent)',
                background: 'transparent',
                cursor: 'pointer',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                transition: 'all 0.2s ease',
                opacity: isStopping ? 0.5 : 1,
              }}
            >
              {isStopping ? (
                <Spinner />
              ) : (
                <svg width="20" height="20" viewBox="0 0 20 20" fill="var(--accent)">
                  <rect x="3" y="3" width="14" height="14" rx="2" />
                </svg>
              )}
            </button>
          )
        )}
        {approvalDialog}
      </div>
    );
  }

  // --- PROCESSING STATE ---
  if (phase === 'processing') {
    return (
      <div style={containerStyle}>
        {textModeButton}
        <EcgAnimation active={true} showScanline={false} />
        <PulsingDot />
        <p style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.9rem',
          fontWeight: 300,
          color: 'var(--text-muted)',
          marginTop: '16px',
        }}>
          Thinking...
        </p>
        <button
          onClick={() => handleCancelProcessing(voiceReset)}
          style={{
            background: 'none',
            border: 'none',
            color: 'var(--text-muted)',
            cursor: 'pointer',
            fontSize: '0.8rem',
            fontFamily: 'var(--sans)',
            marginTop: '32px',
            opacity: 0.5,
            transition: 'opacity 0.2s',
            padding: '8px 16px',
          }}
          onMouseEnter={(e) => e.target.style.opacity = '0.8'}
          onMouseLeave={(e) => e.target.style.opacity = '0.5'}
        >
          ✕
        </button>
      </div>
    );
  }

  // --- PLAYBACK STATE ---

  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      minHeight: 'calc(100vh - 120px)',
      padding: '40px 24px',
      background: 'radial-gradient(ellipse at 50% 40%, rgba(196,149,106,0.06) 0%, transparent 70%)',
      position: 'relative',
    }}>
      {textModeButton}
      {closingTurn}
      <EcgAnimation
        active={audio.isPlaying}
        dim={!audio.isPlaying}
        showScanline={false}
      />

      <div style={{ marginBottom: '24px' }}>
        <WaveformBars animated={audio.isPlaying} />
      </div>

      {/* Audio controls */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '16px', marginBottom: '16px' }}>
        <button onClick={() => audio.skipBackward()} title="Skip back 10s" style={controlButtonStyle()}>
          <FaUndo />
        </button>

        {audio.isPlaying ? (
          <button
            onClick={() => audio.pause()}
            style={{
              ...controlButtonStyle(),
              width: '48px', height: '48px',
              borderRadius: '50%',
              border: '2px solid var(--accent)',
              fontSize: '20px',
            }}
          >
            <FaPause />
          </button>
        ) : (
          <button
            onClick={() => {
              if (audio.totalDuration > 0 && audio.cumulativeTime >= audio.totalDuration - 0.5) {
                audio.seekToCumulativeTime(0);
                setTimeout(() => audio.play(), 50);
              } else {
                audio.play();
              }
            }}
            style={{
              ...controlButtonStyle(),
              width: '48px', height: '48px',
              borderRadius: '50%',
              border: '2px solid var(--accent)',
              fontSize: '20px',
            }}
          >
            <FaPlay style={{ marginLeft: '2px' }} />
          </button>
        )}

        <button onClick={() => audio.skipForward()} title="Skip forward 10s" style={controlButtonStyle()}>
          <FaRedo />
        </button>
      </div>

      {/* Progress bar */}
      <div style={{ width: '100%', maxWidth: '300px', marginBottom: '8px' }}>
        <div
          onClick={handleSeek}
          style={{
            width: '100%', height: '6px',
            backgroundColor: 'var(--bg-card, rgba(255,255,255,0.05))',
            borderRadius: '3px', cursor: 'pointer',
            position: 'relative', overflow: 'hidden',
          }}
        >
          <div style={{
            height: '100%',
            width: `${displayDuration > 0 ? (displayTime / displayDuration) * 100 : 0}%`,
            backgroundColor: 'var(--accent)',
            borderRadius: '3px',
            transition: 'width 0.1s linear',
          }} />
          {/* Chapter boundary ticks (chain nodes) */}
          {displayDuration > 0 && chapters.length > 1 && chapters.slice(1).map((ch, i) => (
            <div
              key={i}
              style={{
                position: 'absolute',
                left: `${(chapterStart(ch) / displayDuration) * 100}%`,
                top: 0, width: '1px', height: '100%',
                background: 'var(--bg-deep, #000)',
                boxShadow: '0.5px 0 0 var(--accent)',
                opacity: 0.9,
                pointerEvents: 'none',
              }}
            />
          ))}
        </div>
        <div style={{
          display: 'flex', justifyContent: 'space-between',
          marginTop: '4px', color: 'var(--text-muted)',
          fontSize: '0.75rem', fontFamily: 'var(--sans)', fontWeight: 300,
        }}>
          <span>{formatTime(displayTime)}</span>
          <span>
            {formatTime(displayDuration)}
            {audio.generatingTTS && (
              <span style={{
                fontSize: '9px', color: 'var(--accent)',
                marginLeft: '4px', animation: 'pulseDotVoice 1.5s ease-in-out infinite',
              }}>●</span>
            )}
          </span>
        </div>
      </div>

      {/* Chapters — one movement per chain node, like sections of a piece.
          Roman numeral in serif italic, first words in sans; the movement
          under the playhead is lit. Tap to jump (and resume if paused). */}
      {chapters.length > 1 && (
        <div style={{
          display: 'flex', flexDirection: 'column', alignItems: 'center',
          gap: '3px', maxWidth: '420px', margin: '2px 0 10px',
        }}>
          {chapters.map((ch, i) => {
            const next = chapters[i + 1];
            const start = chapterStart(ch);
            const isActive = displayTime >= start
              && (!next || displayTime < chapterStart(next));
            return (
              <button
                key={i}
                onClick={() => {
                  audio.seekToCumulativeTime(start);
                  if (!audio.isPlaying) {
                    setTimeout(() => audio.play(), 50);
                  }
                }}
                title={ch.title}
                style={{
                  background: 'none', border: 'none', cursor: 'pointer',
                  display: 'inline-flex', alignItems: 'baseline', gap: '8px',
                  padding: '2px 0',
                  opacity: isActive ? 1 : 0.5,
                  transition: 'opacity 0.3s ease',
                }}
              >
                <span style={{
                  fontFamily: 'var(--sans)', fontWeight: 300,
                  fontSize: '0.72rem', letterSpacing: '0.02em',
                  lineHeight: 1,
                  color: isActive ? 'var(--accent)' : 'var(--text-muted)',
                }}>
                  {ROMAN[i] || i + 1}
                </span>
                <span style={{
                  fontFamily: 'var(--sans)', fontWeight: 300,
                  fontSize: '0.72rem', letterSpacing: '0.02em',
                  color: isActive ? 'var(--text-secondary)' : 'var(--text-muted)',
                  maxWidth: '280px', whiteSpace: 'nowrap',
                  overflow: 'hidden', textOverflow: 'ellipsis',
                }}>
                  {ch.title}
                </span>
              </button>
            );
          })}
        </div>
      )}

      <ProposalInline
        size="roomy"
        content={llmContent}
        nodeId={lastLlmNodeIdRef.current}
        toolCallsMeta={toolCallsMeta}
        onContentChange={setLlmContent}
        onError={(msg, ms) => addToast(msg, ms)}
      />
      {errandOffer(toolCallsMeta) && (
        <ErrandOffer
          nodeId={lastLlmNodeIdRef.current}
          content={llmContent}
          toolCallsMeta={toolCallsMeta}
          stay
        />
      )}

      <div style={{ height: '32px' }} />

      <OfflineBanner style={{ marginBottom: '8px' }} />

      {blockedHere === 'too_long' ? (
        // This reply took the thread to its limit (#648): no Continue (and
        // no Glean, an AI reply too); the reply stays playable above.
        <>
          <p style={{
            fontFamily: 'var(--sans)',
            fontSize: '0.9rem',
            fontWeight: 300,
            color: 'var(--text-secondary)',
            lineHeight: 1.7,
            maxWidth: '380px',
            margin: '0 0 20px 0',
            textAlign: 'center',
          }}>
            {limitMessage || THREAD_LIMIT_TEXT}
          </p>
          <ThreadLimitActions
            threadId={getThreadParentId?.() || threadId}
            onNewThread={onNewThread}
          />
        </>
      ) : (
      /* Record button to continue */
      <button
        onClick={() => {
          if (isSpendBlocked()) {
            notifySpendBlocked();
            addToast(spendCapToastMessage('record'), 8000);
            // ...and says it (#651), the reply paused first.
            refuseForUsageLimit();
            return;
          }
          if (isSubscriptionRequired()) {
            notifySubscriptionRequired();
            return;
          }
          handleContinue(voiceReset);
        }}
        disabled={!canRecord}
        title={recordTitle || (isOnline ? 'Continue' : "You're offline")}
        aria-label="Continue"
        style={{
          width: '56px', height: '56px', borderRadius: '50%',
          border: `2px solid ${isOnline ? 'var(--accent)' : 'var(--text-muted)'}`,
          background: 'transparent',
          cursor: canRecord ? 'pointer' : 'not-allowed',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          transition: 'all 0.2s ease',
          opacity: canRecord ? 0.7 : 0.3,
        }}
        onMouseEnter={(e) => { if (canRecord) e.currentTarget.style.opacity = '1'; }}
        onMouseLeave={(e) => { if (canRecord) e.currentTarget.style.opacity = '0.7'; }}
      >
        <svg width="20" height="20" viewBox="0 0 24 24" fill={isOnline ? 'var(--accent)' : 'var(--text-muted)'}>
          <circle cx="12" cy="12" r="8" />
        </svg>
      </button>
      )}

      {waitingLine}

      {blockedHere === 'too_long' ? null : gleanButton}
      {approvalDialog}
    </div>
  );
}
