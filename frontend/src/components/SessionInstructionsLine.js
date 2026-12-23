import React, { useState } from 'react';
import { useUser } from '../contexts/UserContext';
import { instructionsName } from '../utils/sessionInstructions';

const lineStyle = {
  display: 'inline-block',
  padding: '10px 0',
  fontFamily: 'var(--sans)',
  fontSize: '0.8rem',
  fontWeight: 300,
  lineHeight: 1.6,
  color: 'var(--text-muted)',
  textDecoration: 'underline',
  textDecorationColor: 'var(--border-hover)',
  textUnderlineOffset: '4px',
  transition: 'color 0.3s ease',
};

/**
 * The instruction text for Loore in a thread, for somebody without craft mode: a
 * link to its entry instead of a card with the text (A.242). The entry has
 * everything the card had: the whole text, Edit and Delete.
 *
 * onOpen(id, event): the page's own way to open an entry. A real address
 * underneath, so a new tab, "Copy link" and the keyboard work.
 */
export default function SessionInstructionsLine({ node, onOpen }) {
  const { user } = useUser() || {};
  const [hovered, setHovered] = useState(false);
  return (
    <div data-testid="session-instructions">
      <a
        href={`/node/${node.id}`}
        onClick={(e) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
          e.preventDefault();
          onOpen(node.id);
        }}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        style={{ ...lineStyle, ...(hovered && { color: 'var(--text-secondary)' }) }}
      >
        {instructionsName(node, user)} for this session
      </a>
    </div>
  );
}
