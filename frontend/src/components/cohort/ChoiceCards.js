import React from 'react';
import { TextIcon, VoiceIcon } from '../ModeIcons';

// The ways on at the end of the letter (InvitationPage; Peter, 2026-12-04:
// "the button's visual should take inspiration from Loore's homepage. The
// buttons should be smaller than the homepage cards, but have the same
// effects and icons as Voice and Text"): small versions of the home page's
// Voice and Text cards, side by side, with their lift, glow and lit top
// line on hover (index.css, .loore-choice-*). "Not for me" is the quieter
// third card.

// Drawn as the Text icon is (42-unit box, 1.4 stroke, round caps): a
// letter sent back, the arrow leaving from its corner. In the text's
// colour (currentColor), not the accent: it is the quieter choice.
export function NotForMeIcon({ size = 42 }) {
  const line = { stroke: 'currentColor', strokeWidth: 1.4, strokeLinecap: 'round', strokeLinejoin: 'round' };
  return (
    <svg width={size} height={size} viewBox="0 0 42 42" fill="none" aria-hidden="true">
      <path d="M8 21 C8 18.8 9.8 17 12 17 L30 17 C32.2 17 34 18.8 34 21 L34 30 C34 32.2 32.2 34 30 34 L12 34 C9.8 34 8 32.2 8 30 Z"
        stroke={line.stroke} strokeWidth={line.strokeWidth} />
      <path d="M9 18.5 L21 26.5 L33 18.5" {...line} />
      <path d="M30 17 V13 C30 11.3 28.7 10 27 10 H13" {...line} />
      <path d="M16.5 6.5 L13 10 L16.5 13.5" {...line} />
    </svg>
  );
}

const ICON_SIZE = 36;

const ICONS = {
  voice: <VoiceIcon size={ICON_SIZE} />,
  text: <TextIcon size={ICON_SIZE} />,
  decline: <NotForMeIcon size={ICON_SIZE} />,
};

/** One card: `kind` is voice, text or decline (the quiet one). */
export function ChoiceCard({ kind, label, onClick, disabled }) {
  return (
    <button type="button" disabled={disabled} onClick={onClick} data-choice={kind}
      className={`loore-choice-card${kind === 'decline' ? ' loore-choice-quiet' : ''}`}>
      <span className="loore-choice-icon">{ICONS[kind]}</span>
      <span className="loore-choice-label">{label}</span>
    </button>
  );
}

/** A row of cards, three to a row (index.css); `fit`: as many columns as
 * cards, so a row of fewer than three stays centred. */
export function ChoiceRow({ children, fit = false }) {
  return (
    <div className={`loore-choice-row${fit ? ' loore-choice-row-fit' : ''}`}>{children}</div>
  );
}
