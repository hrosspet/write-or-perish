import React, { useEffect, useRef } from 'react';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom';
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

// How many characters of a long entry are shown: about six lines.
const SHOWN = 280;

const threadPath = (node) => (node ? `/node/${node}` : null);

function Before({ call, onStart, question }) {
  const { problem, phase } = call;
  const starting = phase === 'starting';
  return (
    <>
      <div className="call-words">
        <h1 className="call-title">{problem ? "The call hasn't started" : question}</h1>
        {problem ? (
          <p role="alert" className="call-text">{problem.message}</p>
        ) : (
          <div className="call-text">
            <p>Speak as you would on the phone. When you pause, Loore answers aloud.</p>
            <p>You can speak over it at any time: it stops and listens.</p>
            <p>Headphones work best. What you both say is saved as a thread.</p>
          </div>
        )}
        {problem && problem.code === AI_USAGE_NONE_CODE && (
          <Link to="/account#ai-usage" className="call-link">Account settings</Link>
        )}
      </div>
      <div className="call-foot">
        <span role="status" className="call-state">
          {starting ? 'Starting. Your browser may ask for the microphone.' : ''}
        </span>
        <button type="button" className="call-button call-start" onClick={onStart} disabled={starting}>
          Start the call
        </button>
      </div>
    </>
  );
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
  return (
    <>
      <div className="call-words">
        <h1 className="sr-only">Call with Loore</h1>
        {!words && !loore && !explanation && <p className="call-title">{question}</p>}
        {words && (
          <p className="call-said" data-who="you">
            <span className="sr-only">You: </span>{tailOf(words, SHOWN)}
          </p>
        )}
        {!words && loore && (
          <p className="call-said" data-who="loore" data-now={state === 'speaking'}>
            <span className="sr-only">Loore: </span>{tailOf(loore, 2 * SHOWN)}
          </p>
        )}
        {explanation && <p role="alert" className="call-text">{explanation}</p>}
      </div>
      <div className="call-foot">
        <span className="call-state" data-state={state} aria-hidden="true">{STATES[state]}</span>
        <span role="status" className="sr-only">{aloud.current}</span>
        {blocked ? (
          <button type="button" className="call-button" onClick={onAskAgain} disabled={ending}>
            Try again
          </button>
        ) : (
          <button type="button" className="call-button" onClick={() => onMute(!muted)} disabled={ending}>
            {muted ? 'Unmute' : 'Mute'}
          </button>
        )}
        <button type="button" className="call-button" onClick={onEnd} disabled={ending}>End</button>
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
      <div className="call-words">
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
      </div>
      <div className="call-foot">
        <span className="call-state" />
        {thread && <Link to={threadPath(thread)} className="call-button">Open the thread</Link>}
        {!trying && (
          <button type="button" className="call-button" onClick={onStart}>Start again</button>
        )}
      </div>
    </>
  );
}

// A live call with Loore: /call, or /call?node=<id> to go on in a thread.
// One line is the sound itself, under it the words; everything else is
// quiet. The rules of the conversation are in call/engine.js.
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
  // time, when a call is explained first.
  useEffect(() => {
    const press = takePress();
    if (!press) return;
    if (isExplained()) beginRef.current(press);
    else closeSound(press);
  }, [takePress]);

  return (
    <div className="call" data-phase={call.phase}>
      <CallLine wave={call.wave} />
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
