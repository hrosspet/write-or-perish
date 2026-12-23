import React from 'react';
import { whoReads } from '../utils/whoReads';

/**
 * One quiet line that says who can read what is about to be saved
 * (utils/whoReads), the public sentence a little stronger than the private
 * one. Nothing while there is nothing certain to say.
 */
export default function WhoReadsLine({ id, style, ...what }) {
  const text = whoReads(what);
  if (!text) return null;
  return (
    <p
      id={id}
      data-testid="entry-privacy-line"
      style={{
        fontFamily: 'var(--sans)',
        fontWeight: 300,
        fontSize: '0.85rem',
        lineHeight: 1.5,
        color: what.privacy === 'public' ? 'var(--text-secondary)' : 'var(--text-muted)',
        margin: '8px 0 0',
        ...style,
      }}
    >
      {text}
    </p>
  );
}
