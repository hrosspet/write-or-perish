import React from 'react';

/**
 * An answer of Loore's that the person spoke over in a live conversation
 * (docs/LIVE-CALL.md, "An answer that was spoken over"). What was said stands
 * as any answer does. Below it the rest, which was never part of the
 * conversation: a line that says so, then the text, dimmer and a little
 * indented, whole. A screen reader meets it as a region with that line's name.
 *
 * Props:
 *   parts: the entry's `interrupted` from the server: { said, line, rest },
 *     both texts proper Markdown of their own; said is '' when the person
 *     spoke before Loore did
 *   render: (markdown) => the element that shows it
 */
const InterruptedAnswer = ({ parts, render }) => (
  <>
    {parts.said && render(parts.said)}
    <section
      className="never-said"
      aria-label={parts.line.replace(/:$/, '')}
    >
      <p className="never-said-line">{parts.line}</p>
      {render(parts.rest)}
    </section>
  </>
);

/** What a card shows of it: only what was said, or that nothing was. */
export const saidOnly = (parts) =>
  parts.said || `${parts.line.split('. ')[0].replace(/[.:]$/, '')}.`;

export default InterruptedAnswer;
