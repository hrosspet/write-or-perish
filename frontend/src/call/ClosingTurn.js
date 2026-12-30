import React from 'react';
import MarkdownBody from '../components/MarkdownBody';
import { stripProposalSections } from '../components/ProposalInline';
import { NOTING_TEXT } from './closing';
import './call.css';

/**
 * Loore's closing turn on the Voice page (docs/LIVE-CALL.md): its words, and
 * until all is done the line that says so. Its proposals are cards of their
 * own.
 *   closing   the view of call/closing.js
 */
export default function ClosingTurn({ closing }) {
  const words = closing.text ? stripProposalSections(closing.text) : null;
  return (
    <div className="call-closing">
      {words && (
        <div className="call-said" data-who="loore">
          <span className="sr-only">Loore: </span>
          <MarkdownBody paragraphMargin="0.4em 0">{words}</MarkdownBody>
        </div>
      )}
      <p role="status" className="call-noting">{closing.line ? NOTING_TEXT : ''}</p>
    </div>
  );
}
