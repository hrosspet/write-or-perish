import React from 'react';

const ELSEWHERE_TITLE = 'You have a recording open in another tab or on another device.';
const ELSEWHERE_NOTE = 'Continue it here, and it stops there.';

/**
 * Recovery banner shown when an interrupted voice recording is detected,
 * or one that another tab or device still holds (`draft.live_elsewhere`,
 * A.247): the person may go on with it here, or leave it there, which
 * deletes nothing.
 *
 * @param {Object} props
 * @param {Object} props.draft - The recording as the server lists it. Its `note`
 *   (what a recording made for audio that came late is) stands below the title.
 * @param {Function} props.onContinue - Called when user clicks "Continue recording"
 * @param {Function} props.onDiscard - Called when user clicks "Discard"
 * @param {Function} props.onLeave - Called when user clicks "Leave it there"
 * @param {string} [props.continueLabel] - Label of the first button (default "Continue recording")
 * @param {string} [props.note] - Optional line between the title and the buttons (what continuing leads to)
 * @param {string} [props.problem] - Why the last press did not work
 * @param {React.ReactNode} props.children - Optional content to render above the banner (e.g. animation)
 */
export default function RecoveryBanner({
  draft, onContinue, onDiscard, onLeave, note, problem, continueLabel, children,
}) {
  const elsewhere = draft.live_elsewhere;
  const title = elsewhere ? ELSEWHERE_TITLE : `Unfinished ${draft.label || 'Voice'} recording`;
  const text = [draft.note, elsewhere && ELSEWHERE_NOTE, note].filter(Boolean).join(' ');

  return (
    <>
      {children}

      <p style={{
        fontFamily: 'var(--serif)',
        fontStyle: 'italic',
        fontSize: 'clamp(1rem, 2vw, 1.3rem)',
        fontWeight: 300,
        color: 'var(--text-secondary)',
        marginBottom: text || problem ? '16px' : '32px',
        textAlign: 'center',
      }}>
        {title}
      </p>

      {text && (
        <p style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.9rem',
          fontWeight: 300,
          color: 'var(--text-secondary)',
          lineHeight: 1.7,
          maxWidth: '380px',
          margin: '0 0 28px 0',
          textAlign: 'center',
        }}>
          {text}
        </p>
      )}

      {problem && (
        <p role="alert" style={{
          fontFamily: 'var(--sans)',
          fontSize: '0.9rem',
          color: 'var(--accent)',
          maxWidth: '380px',
          margin: '0 0 28px 0',
          textAlign: 'center',
        }}>
          {problem}
        </p>
      )}

      <div style={{ display: 'flex', gap: '16px' }}>
        <button
          type="button"
          onClick={onContinue}
          style={{
            padding: '10px 24px',
            background: 'transparent',
            border: '1px solid var(--accent)',
            borderRadius: '6px',
            color: 'var(--accent)',
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
            cursor: 'pointer',
            transition: 'all 0.2s',
          }}
        >
          {elsewhere ? 'Continue here' : continueLabel || 'Continue recording'}
        </button>
        <button
          type="button"
          onClick={elsewhere ? onLeave : onDiscard}
          style={{
            padding: '10px 24px',
            background: 'transparent',
            border: '1px solid var(--border)',
            borderRadius: '6px',
            color: 'var(--text-muted)',
            fontFamily: 'var(--sans)',
            fontSize: '0.85rem',
            cursor: 'pointer',
            transition: 'all 0.2s',
          }}
        >
          {elsewhere ? 'Leave it there' : 'Discard'}
        </button>
      </div>
    </>
  );
}
