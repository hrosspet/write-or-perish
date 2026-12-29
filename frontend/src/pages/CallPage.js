import React, { useEffect, useRef } from 'react';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { FaMicrophone, FaMicrophoneSlash } from 'react-icons/fa';
import EcgAnimation from '../components/EcgAnimation';
import LooreTooltip from '../components/LooreTooltip';
import { useOptionalAudio } from '../contexts/AudioContext';
import { useUser } from '../contexts/UserContext';
import { useCall } from '../hooks/useCall';
import CallLine from '../call/CallLine';
import { closeSound, isExplained } from '../call/press';
import { tailOf } from '../call/words';
import { AI_USAGE_NONE_CODE } from '../utils/aiUsage';
import { EVERYDAY_QUESTION, entryQuestion } from '../utils/entryPrompt';
import '../call/call.css';

// The state of the call in one word (docs/LIVE-CALL.md).
const STATES = {
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
  muted: 'Muted',
  reconnecting: 'Reconnecting',
  'no-microphone': 'No microphone',
  ending: 'Ending',
  ended: 'Ending',
};
// Said to a screen reader when it changes. Not that Loore thinks or speaks:
// that would be read out over Loore's voice, in every turn.
const SAID_ALOUD = new Set(['listening', 'muted', 'reconnecting', 'no-microphone', 'ending']);

const EXPLANATIONS = {
  reconnecting: 'The connection is gone for the moment. Go on speaking: Loore keeps what you '
    + 'say and answers when it is back.',
  'no-microphone': "Loore can't hear you: the microphone was disconnected, or another app is "
    + 'using it. The call goes on when it is back.',
};

// How many characters of a long entry are shown: about six lines, the newest.
// What Loore says is shown whole.
const SHOWN = 280;
// A sentence of Loore's longer than this is set smaller.
const LONG_SENTENCE = 260;

const threadPath = (node) => (node ? `/node/${node}` : null);

const STARTING_TEXT = 'Starting. Your browser may ask for the microphone.';

// The Voice page's round button. Its name is under it, or with `iconOnly` in
// a tooltip.
function Round({
  name, iconOnly = false, children, ...button
}) {
  const round = (
    <button type="button" className="call-round" aria-label={iconOnly ? name : undefined}
      {...button}>
      <span className="call-ring">{children}</span>
      {!iconOnly && <span className="call-name">{name}</span>}
    </button>
  );
  if (!iconOnly) return round;
  // Wrapped: a disabled button gets no hover in some browsers.
  return <LooreTooltip text={name} describe={false} wrap>{round}</LooreTooltip>;
}

// Above the sound: what is said, down to the sound's edge.
const Above = ({ children }) => (
  <div className="call-above"><div className="call-room">{children}</div></div>
);

function Before({ call, onStart, question }) {
  const { problem, phase } = call;
  const starting = phase === 'starting';
  return (
    <>
      <Above>
        {problem ? (
          <>
            <h1 className="call-title">The call hasn&apos;t started</h1>
            <p role="alert" className="call-text">{problem.message}</p>
            {problem.code === AI_USAGE_NONE_CODE && (
              <Link to="/account#ai-usage" className="call-link">Account settings</Link>
            )}
          </>
        ) : (
          <h1 className="call-title">{question}</h1>
        )}
      </Above>
      <div className="call-sound">
        <EcgAnimation active={starting} dim={!starting} showScanline={false} />
      </div>
      <div className="call-below">
        <p role="status" className="call-state call-starting">{starting ? STARTING_TEXT : ''}</p>
        <div className="call-foot">
          <Round name="Start the call" onClick={onStart} disabled={starting}>
            <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <circle cx="12" cy="12" r="8" />
            </svg>
          </Round>
        </div>
      </div>
    </>
  );
}

// Loore's sentence comes in parts. The one that has only grown longer keeps
// its key, so that nothing but a new sentence fades in.
function useSentenceKey(sentence) {
  const last = useRef({ text: '', key: 0 });
  if (sentence) {
    const { text, key } = last.current;
    const same = sentence.startsWith(text) || text.startsWith(sentence);
    last.current = { text: sentence, key: same ? key : key + 1 };
  }
  return last.current.key;
}

function Live({
  call, onMute, onEnd, onAskAgain, question,
}) {
  const view = call.view || { state: 'listening' };
  const {
    state, words, loore, note, muted, blocked,
  } = view;
  const explanation = blocked || EXPLANATIONS[state] || note;
  const aloud = useRef('');
  if (SAID_ALOUD.has(state)) aloud.current = STATES[state];
  const ending = call.phase === 'ending';
  const sentence = useSentenceKey(words ? null : loore);
  return (
    <>
      <Above>
        <h1 className="sr-only">Call with Loore</h1>
        {!words && !loore && !explanation && <p className="call-title">{question}</p>}
        {words && (
          <div className="call-newest">
            <p className="call-said" data-who="you">
              <span className="sr-only">You: </span>{tailOf(words, SHOWN)}
            </p>
          </div>
        )}
        {!words && loore && (
          <p key={sentence} className="call-said" data-who="loore" data-now={state === 'speaking'}
            data-long={loore.length > LONG_SENTENCE}>
            <span className="sr-only">Loore: </span>{loore}
          </p>
        )}
        {explanation && <p role="alert" className="call-text">{explanation}</p>}
      </Above>
      <div className="call-sound"><CallLine wave={call.wave} state={state} /></div>
      <div className="call-below">
        <p className="call-state" aria-hidden="true">{STATES[state]}</p>
        <span role="status" className="sr-only">{aloud.current}</span>
        <div className="call-foot">
          {blocked ? (
            <Round key="again" name="Try again" onClick={onAskAgain} disabled={ending}>
              <FaMicrophone aria-hidden="true" />
            </Round>
          ) : (
            <Round key="mute" iconOnly name={muted ? 'Unmute' : 'Mute'} onClick={() => onMute(!muted)}
              disabled={ending} data-quiet={!muted}>
              {muted ? <FaMicrophoneSlash aria-hidden="true" /> : <FaMicrophone aria-hidden="true" />}
            </Round>
          )}
          <Round iconOnly name="End" onClick={onEnd} disabled={ending}>
            <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
              <rect x="3" y="3" width="14" height="14" rx="2" />
            </svg>
          </Round>
        </div>
      </div>
    </>
  );
}

const OVER_TEXT = {
  quiet: 'The call ended because nobody spoke for three minutes.',
  left: 'The call ended when you left the page.',
};

function Over({ call, onStart }) {
  const {
    reason, message, node, thread, unsaved, trying,
  } = call.over;
  const why = message || OVER_TEXT[reason];
  return (
    <>
      <Above>
        <h1 className="call-title">The call is over</h1>
        <div className="call-text" role="status">
          {why && <p>{why}</p>}
          {unsaved !== null && (
            <p>
              {trying
                ? 'Your last words are not saved yet. Loore keeps trying while this page is open.'
                : 'Your last words could not be saved.'}
              {unsaved && ' To be safe, copy them:'}
            </p>
          )}
          {unsaved && <p className="call-unsaved">{unsaved}</p>}
          {unsaved === null && node && <p>What you both said is in the thread.</p>}
        </div>
      </Above>
      <div className="call-sound">
        <EcgAnimation active={false} dim showScanline={false} />
      </div>
      <div className="call-below">
        <div className="call-foot">
          {thread && <Link to={threadPath(thread)} className="call-button">Open the thread</Link>}
          {!trying && (
            <button type="button" className={thread ? 'call-link' : 'call-button'} onClick={onStart}>
              Start again
            </button>
          )}
        </div>
      </div>
    </>
  );
}

// A live call with Loore: /call, or /call?node=<id> to go on in a thread.
// The look is the Voice page's; where its pulse and its bars are drawn, one
// line is the sound itself. What is said stands above it, what the call does
// and its buttons below. The rules of the conversation are in call/engine.js.
function Call({ nodeId }) {
  const navigate = useNavigate();
  const { user, markHasOwnEntries } = useUser();
  const audio = useOptionalAudio();
  const call = useCall({
    nodeId,
    craftMode: !!user.craft_mode,
    onEntry: markHasOwnEntries,
    onEnded: ({ reason, thread }) => {
      if (reason === 'person') navigate(threadPath(thread) || '/voice', { replace: true });
    },
  });
  const { start, takePress } = call;
  const question = nodeId ? EVERYDAY_QUESTION : entryQuestion(user);

  const begin = (press = null) => {
    // Something may be read aloud by the player of the other pages.
    if (audio) audio.pause();
    start(press);
  };
  const beginRef = useRef(begin);
  beginRef.current = begin;

  // Come from "Start a call": the press was the start, except the first
  // time, when the page waits for its own button.
  useEffect(() => {
    const press = takePress();
    if (!press) return;
    if (isExplained()) beginRef.current(press);
    else closeSound(press);
  }, [takePress]);

  return (
    <div className="call" data-phase={call.phase}>
      {(call.phase === 'before' || call.phase === 'starting') && (
        <Before call={call} question={question} onStart={() => begin()} />
      )}
      {(call.phase === 'live' || call.phase === 'ending') && (
        <Live call={call} question={question} onMute={call.mute} onEnd={call.end}
          onAskAgain={call.askAgain} />
      )}
      {call.phase === 'over' && <Over call={call} onStart={() => begin()} />}
    </div>
  );
}

export default function CallPage() {
  const { user } = useUser();
  const [searchParams] = useSearchParams();
  const nodeId = Number(searchParams.get('node')) || null;
  if (!user || !user.live_call) {
    return <Navigate to={nodeId ? `/voice?parent=${nodeId}` : '/voice'} replace />;
  }
  return <Call key={nodeId || 'new'} nodeId={nodeId} />;
}
