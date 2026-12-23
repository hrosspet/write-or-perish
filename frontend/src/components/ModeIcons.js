import React from 'react';

// The icons of the home page's Voice and Text cards (HomePage), shared
// with the ways on at the end of a first letter (ChoiceCards),
// so that the two stay the same drawing. `size` in px.

export function VoiceIcon({ size = 42 }) {
  return (
    <img src="/loore-logo-transparent.svg" alt="" aria-hidden="true"
      style={{ height: `${size}px`, width: 'auto' }} />
  );
}

export function TextIcon({ size = 42 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 42 42" fill="none" aria-hidden="true">
      <path d="M8 12 C8 9.8 9.8 8 12 8 L30 8 C32.2 8 34 9.8 34 12 L34 24 C34 26.2 32.2 28 30 28 L16 28 L10 33 L10 28 L12 28 C9.8 28 8 26.2 8 24 Z"
        stroke="var(--accent)" strokeWidth="1.4" fill="none" />
      <line x1="14" y1="15" x2="28" y2="15" stroke="var(--accent)" strokeWidth="1.4" strokeLinecap="round" />
      <line x1="14" y1="20" x2="23" y2="20" stroke="var(--accent)" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}
