import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import MarkdownBody from '../MarkdownBody';
import { revealDuration, wordCount } from '../../utils/cohort';

// The first cohort's letter (round 3; Peter, 2026-12-01), in three parts:
// the part everyone invited reads (the cohort's text), the part written
// for this person from their public tweets, and a private part that only
// the invited account reads once it has accepted the invitation. Signed
// out (or as anyone else), the private part is a fixed placeholder: the
// same bars for every invitation, so it says nothing about its length.
//
// The first time a part is opened on a device it is written out word by
// word, as a model's reply is (`animate`); every word is laid out from the
// start and only shown in turn, so nothing moves and a screen reader reads
// the whole text at once. Nothing skips it: it runs to its end and then
// calls `onDone`.

// How often the words shown are brought up to date (ms).
const REVEAL_TICK_MS = 50;

/**
 * Wraps every word of the text in a span (rehype), so that the words can
 * be shown one by one. A code block or inline code is one unit.
 */
export function rehypeWordSpans() {
  return (tree) => {
    const walk = (node) => {
      if (!node.children) return;
      node.children = node.children.flatMap((child) => {
        if (child.type === 'element' && (child.tagName === 'pre' || child.tagName === 'code')) {
          const cls = (child.properties && child.properties.className) || [];
          child.properties = { ...(child.properties || {}), className: [...cls, 'loore-w'] };
          return [child];
        }
        if (child.type === 'text') {
          return child.value.split(/(\s+)/).filter(Boolean).map((piece) => (/^\s+$/.test(piece)
            ? { type: 'text', value: piece }
            : {
              type: 'element', tagName: 'span',
              properties: { className: ['loore-w'] },
              children: [{ type: 'text', value: piece }],
            }));
        }
        walk(child);
        return [child];
      });
    };
    walk(tree);
  };
}

const WORD_PLUGINS = [rehypeWordSpans];

/**
 * Markdown parts written out word by word while `animate` is true; in full
 * otherwise. `part` ("public" or "private") picks the pace. `onDone` runs
 * once the last word shows.
 */
export function RevealMarkdown({ parts, animate, part = 'public', onDone, testId }) {
  const ref = useRef(null);
  const [running, setRunning] = useState(animate);
  const done = useRef(onDone);
  done.current = onDone;
  const texts = parts.map((p) => p.text || '').join('\n');

  useLayoutEffect(() => { setRunning(animate); }, [animate]);

  useEffect(() => {
    if (!running) return undefined;
    const container = ref.current;
    const spans = container ? Array.from(container.querySelectorAll('.loore-w')) : [];
    const total = spans.length || wordCount(texts);
    const duration = revealDuration(total, part);
    const start = Date.now();
    let shown = 0;
    const timer = setInterval(() => {
      const elapsed = Date.now() - start;
      const want = elapsed >= duration ? total : Math.ceil((elapsed / duration) * total);
      for (; shown < want && shown < spans.length; shown += 1) {
        spans[shown].style.opacity = '1';
      }
      if (elapsed >= duration) {
        clearInterval(timer);
        setRunning(false);
        if (done.current) done.current();
      }
    }, REVEAL_TICK_MS);
    return () => clearInterval(timer);
  }, [running, texts, part]);

  return (
    <div ref={ref} className={running ? 'loore-reveal' : undefined}
      data-testid={testId} data-revealing={running ? 'true' : 'false'}>
      {parts.filter((p) => p.text).map((p) => (
        <div key={p.key} className={p.className} style={p.style}>
          {p.title && <h2 style={p.titleStyle}>{p.title}</h2>}
          <MarkdownBody paragraphMargin="0.9em 0"
            rehypePlugins={running ? WORD_PLUGINS : undefined}>
            {p.text}
          </MarkdownBody>
        </div>
      ))}
    </div>
  );
}

// The placeholder in place of the private part: fixed bars, the same for
// every invitation (widths in %, heuristic), hidden from screen readers
// (the sentence under it says what it is).
export const COVER_BARS = [100, 94, 97, 88, 100, 91, 62];

export function LetterCover() {
  return (
    <div aria-hidden="true" data-testid="letter-cover" style={{
      display: 'flex', flexDirection: 'column', gap: '0.75em', margin: '1.4em 0 0',
    }}>
      {COVER_BARS.map((width, i) => (
        <span key={i} style={{
          display: 'block', height: '0.95em', width: `${width}%`,
          borderRadius: '3px', background: 'var(--border-hover)', opacity: 0.55,
        }} />
      ))}
    </div>
  );
}
