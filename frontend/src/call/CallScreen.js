import React, { useRef } from 'react';
import { FaMicrophone, FaMicrophoneSlash } from 'react-icons/fa';
import EcgAnimation from '../components/EcgAnimation';
import LooreTooltip from '../components/LooreTooltip';
import CallLine from './CallLine';
import { SLOW_START_TEXT } from './engine';
import { tailOf } from './words';
import './call.css';

// What happens, in a word (docs/LIVE-CALL.md).
const STATES = {
  starting: 'Starting',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
  muted: 'Muted',
  reconnecting: 'Reconnecting',
  'no-microphone': 'No microphone',
  stopping: 'Stopping',
  'until-stop': 'Listening until you press Stop',
  recording: 'Recording',
  paused: 'Paused',
};
// Said to a screen reader when it changes. Not that Loore thinks or speaks:
// that would be read out over Loore's voice, in every turn.
const NOT_ALOUD = new Set(['thinking', 'speaking']);

const EXPLANATIONS = {
  reconnecting: 'The connection is gone for the moment. Go on speaking: Loore keeps what you '
    + 'say and answers when it is back.',
  'no-microphone': "Loore can't hear you: the microphone was disconnected, or another app is "
    + 'using it. The conversation goes on when it is back.',
  recording: 'Loore answers when you press Stop.',
  slow: SLOW_START_TEXT,
  paused: 'Recording paused: another app took the microphone. Everything up to then is saved.',
};

// How many characters of a long entry are shown: about six lines, the newest.
// What Loore says is shown whole.
const SHOWN = 280;
// A sentence of Loore's longer than this is set smaller.
const LONG_SENTENCE = 260;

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

const stateOf = ({
  phase, alone, view, muted,
}, { isStopping, isPaused }) => {
  if (isStopping || phase === 'stopping') return 'stopping';
  if (phase === 'live') return (view && view.state) || 'listening';
  if (phase === 'starting') return 'starting';
  if (isPaused) return 'paused';
  if (muted) return 'muted';
  return alone === 'until-stop' ? alone : 'recording';
};

/**
 * The Voice page while it records, for an account with the live conversation
 * (docs/LIVE-CALL.md): the words above the sound, what happens and Stop below.
 * The rules of the conversation are in engine.js. When the recording goes on
 * without it, the same screen says so.
 *   live        useLiveCall's
 *   question    what the page asked, until somebody speaks
 *   time        how long it has recorded, as text
 *   children    what the page shows on every screen
 */
export default function CallScreen({
  live, question, time, isStopping: isPressed, isPaused, onStop, onResume, children,
}) {
  const isLive = live.phase !== null;
  // Stop as Loore began to speak: this answer is said to its end, and a second
  // Stop ends that.
  const isLast = isLive && !!(live.view && live.view.last);
  const isStopping = isPressed && !isLast;
  const state = stateOf(live, { isStopping, isPaused });
  const { words, loore, note, blocked } = (isLive && live.view) || {};
  const isSlow = state === 'recording' && live.alone === 'slow';
  const explanation = blocked || EXPLANATIONS[isSlow ? 'slow' : state] || note;
  const aloud = useRef('');
  if (!NOT_ALOUD.has(state)) aloud.current = STATES[state];
  const sentence = useSentenceKey(words ? null : loore);
  const muteName = live.muted ? 'Unmute' : 'Mute';
  return (
    <div className="call" data-state={state}>
      {children}
      <div className="call-above">
        <div className="call-room">
          {!words && !loore && question && <p className="call-title">{question}</p>}
          {words && (
            <div className="call-newest">
              <p className="call-said" data-who="you">
                <span className="sr-only">You: </span>{tailOf(words, SHOWN)}
              </p>
            </div>
          )}
          {!words && loore && (
            <p key={sentence} className="call-said" data-who="loore"
              data-now={state === 'speaking'} data-long={loore.length > LONG_SENTENCE}>
              <span className="sr-only">Loore: </span>{loore}
            </p>
          )}
          {explanation && <p role="alert" className="call-text">{explanation}</p>}
          {blocked && (
            <button type="button" className="call-button" onClick={live.askAgain}>
              Try again
            </button>
          )}
        </div>
      </div>
      <div className="call-sound">
        {isLive && live.wave ? <CallLine wave={live.wave} state={state} />
          : <EcgAnimation active={!isPaused} showScanline={!isPaused} />}
      </div>
      <div className="call-below">
        <p className="call-state" aria-hidden="true">
          {STATES[state]}
          {!isLive && <span className="call-time">{time}</span>}
        </p>
        <span role="status" className="sr-only">{aloud.current}</span>
        <div className="call-foot">
          {isPaused && !isLive && !isStopping ? (
            // As on the page without the conversation: a single Play button.
            <button type="button" className="call-ring" aria-label="Resume recording"
              onClick={onResume}>
              <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <path d="M8 5v14l11-7z" />
              </svg>
            </button>
          ) : (
            <>
              {/* It stands where Record was: the second click of a double click
                  on Record is no Stop. */}
              <button type="button" className="call-ring" aria-label="Stop" aria-busy={isStopping}
                onClick={(event) => { if (!isStopping && event.detail < 2) onStop(); }}>
                {isStopping ? (
                  <svg className="call-spinner" width="20" height="20" viewBox="0 0 20 20"
                    aria-hidden="true">
                    <circle cx="10" cy="10" r="8" fill="none" stroke="currentColor" strokeWidth="2"
                      strokeDasharray="40 20" strokeLinecap="round" />
                  </svg>
                ) : (
                  <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                    <rect x="3" y="3" width="14" height="14" rx="2" />
                  </svg>
                )}
              </button>
              <span className="call-mute">
                <LooreTooltip text={muteName} describe={false} wrap>
                  <button type="button" aria-label={muteName} data-on={live.muted}
                    disabled={isStopping || isLast} onClick={() => live.mute(!live.muted)}>
                    {live.muted ? <FaMicrophoneSlash aria-hidden="true" />
                      : <FaMicrophone aria-hidden="true" />}
                  </button>
                </LooreTooltip>
              </span>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
