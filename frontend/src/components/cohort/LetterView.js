import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import MarkdownBody from '../MarkdownBody';
import { NOTE_HREF } from './letterLinks';
import { revealDuration, wordCount } from '../../utils/cohort';

// A first letter (Peter, 2026-12-01), in three parts: the opening (the
// invitation's own, made from the cohort's template), the part written
// for this person from their public tweets, and a private part that only
// the invited account reads once it has accepted the invitation. Signed
// out (or as anyone else), the private part is a fixed placeholder, the
// same for every invitation, so it says nothing about its length.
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

/**
 * A note in the letter (Peter, 2026-12-07): words with a card of their own
 * that lead nowhere. The text writes one as a link to "#note-<name>"; here
 * it becomes a span the keyboard can reach, which LinkPreviews gives the
 * card named <name> in the letter's cards (GET
 * /api/invitation/<code>/previews, its "notes").
 */
export function rehypeNotes() {
  return (tree) => {
    const walk = (node) => {
      (node.children || []).forEach((child) => {
        if (child.type !== 'element') return;
        const href = child.tagName === 'a' && child.properties && child.properties.href;
        if (typeof href === 'string' && href.startsWith(NOTE_HREF)) {
          child.tagName = 'span';
          child.properties = {
            className: ['loore-note'], 'data-note': href.slice(NOTE_HREF.length), tabIndex: 0,
          };
        }
        walk(child);
      });
    };
    walk(tree);
  };
}

// Elements whose text a phrase note leaves alone: a link (a note's too,
// before rehypeNotes turns it into a span) and code.
const NOT_IN = new Set(['a', 'code', 'pre']);

/**
 * A note on words the text does not mark itself (A.218): the first place
 * where `phrase` stands within one piece of text, outside a link or code,
 * becomes a link to "#note-<note>", which rehypeNotes, after it, turns
 * into a note as if the text had written it. Nothing changes when the
 * phrase is not there. The stored text is never changed.
 */
export function rehypePhraseNote({ phrase, note } = {}) {
  return (tree) => {
    if (!phrase || !note) return;
    let done = false;
    const walk = (node) => {
      if (done || !node.children) return;
      for (let i = 0; i < node.children.length && !done; i += 1) {
        const child = node.children[i];
        if (child.type === 'element') {
          if (!NOT_IN.has(child.tagName)) walk(child);
        } else if (child.type === 'text') {
          const at = child.value.indexOf(phrase);
          if (at >= 0) {
            const before = child.value.slice(0, at);
            const after = child.value.slice(at + phrase.length);
            node.children.splice(i, 1,
              ...(before ? [{ type: 'text', value: before }] : []),
              {
                type: 'element', tagName: 'a',
                properties: { href: `${NOTE_HREF}${note}` },
                children: [{ type: 'text', value: phrase }],
              },
              ...(after ? [{ type: 'text', value: after }] : []));
            done = true;
          }
        }
      }
    };
    walk(tree);
  };
}

const NOTE_PLUGINS = [rehypeNotes];
const WORD_PLUGINS = [rehypeNotes, rehypeWordSpans];

// A part's plugins: its phrase note (`phraseNote`: { phrase, note }) first,
// so that rehypeNotes makes it a note and its words are written out with
// the rest.
function pluginsFor(p, running) {
  const base = running ? WORD_PLUGINS : NOTE_PLUGINS;
  return p.phraseNote ? [[rehypePhraseNote, p.phraseNote], ...base] : base;
}

// How long a block (the row of quotes) holds the writing out when it
// appears, in words' time: the row fades in whole, then the text goes on.
const BLOCK_PAUSE_WORDS = 12;

/**
 * Markdown parts written out word by word while `animate` is true; in full
 * otherwise. `part` ("public" or "private") picks the pace. `onDone` runs
 * once the last word shows. A part may be a `node` in place of `text` (the
 * row of quotes): it is not written out, it appears whole, in its place,
 * once the words before it are shown. A part's `phraseNote` ({ phrase,
 * note }) makes the first place of that phrase in its text a note
 * (rehypePhraseNote).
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
    // Words and blocks in the order they stand on the page; a block holds
    // the writing out a moment (empty steps after it).
    const units = container ? Array.from(container.querySelectorAll('.loore-w, [data-reveal-block]')) : [];
    const steps = [];
    units.forEach((el) => {
      steps.push(el);
      if (el.hasAttribute('data-reveal-block')) {
        for (let k = 0; k < BLOCK_PAUSE_WORDS; k += 1) steps.push(null);
      }
    });
    const total = steps.length || wordCount(texts);
    const duration = revealDuration(total, part);
    const start = Date.now();
    let shown = 0;
    const timer = setInterval(() => {
      const elapsed = Date.now() - start;
      const want = elapsed >= duration ? total : Math.ceil((elapsed / duration) * total);
      for (; shown < want && shown < steps.length; shown += 1) {
        if (steps[shown]) steps[shown].style.opacity = '1';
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
      {parts.filter((p) => p.text || p.node).map((p) => (p.node ? (
        <div key={p.key} className={p.className} style={p.style} data-reveal-block="">
          {p.node}
        </div>
      ) : (
        <div key={p.key} className={p.className} style={p.style}>
          {p.title && <h2 style={p.titleStyle}>{p.title}</h2>}
          <MarkdownBody paragraphMargin="0.9em 0"
            rehypePlugins={pluginsFor(p, running)}>
            {p.text}
          </MarkdownBody>
        </div>
      )))}
    </div>
  );
}

// In place of the private part (Peter, 2026-12-04: "it should look like a
// part of the website covered with the sign-in / not for me part"): the
// letter goes on behind the panel, blurred past reading and fading out.
// The text behind is a fixed stand-in, the same for every invitation (the
// private text never reaches the page before sign-in, and its length is
// not told): drawn by CSS (`.loore-cover-p::before`, index.css), so it is
// neither selectable nor found by the browser's search, and hidden from
// screen readers. `children`: the panel lying on it.
export const COVER_PARAGRAPHS = 4;

export function LetterCover({ children }) {
  return (
    <div className={`loore-cover${children ? ' loore-cover-with-panel' : ''}`}>
      <div className="loore-cover-text" aria-hidden="true" data-testid="letter-cover">
        {Array.from({ length: COVER_PARAGRAPHS }, (_, i) => (
          <div key={i} className={`loore-cover-p loore-cover-p${i + 1}`} />
        ))}
      </div>
      {children && <div className="loore-cover-panel">{children}</div>}
    </div>
  );
}
