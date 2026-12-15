import { useCallback, useEffect, useRef } from 'react';
import { previewKey } from './letterLinks';

// The letter page's part of the reading record (first letters, COHORT_V1;
// docs/experiments/FIRST-LETTERS.md, "The reading record"; Peter,
// 2026-12-07). What the server cannot see happens here: a preview card
// shown, a link clicked, a note opened, the testimonial cards seen and how
// many of all, the furthest part of the letter reached, how long the page
// was visible, the card pressed at the end, and once per page load the
// device as one word ("phone" or "computer") and the host of the site the
// reader came from.
//
// What it never does: send anything the reader typed, an identifier of
// the browser or the person, or store anything in the browser (no cookie,
// no storage key): a visit is one page load, and the server tells visits
// apart by time. The events go in small batches to POST
// /api/invitation/<code>/events (navigator.sendBeacon or fetch with
// keepalive as the page goes away). Every failure is silent and nothing
// waits on it: the letter never depends on it.

const API_BASE = process.env.REACT_APP_API_URL || '/api';

// ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ────────────
// How long events wait to go out together while the page is open.
export const FLUSH_MS = 10000;
// Events and characters in one request (the server's caps are 25 events
// and 8,192 bytes).
export const MAX_BATCH = 25;
export const MAX_BODY_CHARS = 7000;
// The most an event may wait in the queue that the server takes as
// such (an hour).
export const MAX_AGO_MS = 3600000;
// How far down the letter is counted, in steps of this many percent.
export const PCT_STEP = 10;
// A part counts as reached once its top is this share of the window's
// height above the window's bottom (or it is all above it).
export const PART_REACHED_SHARE = 0.2;
// A testimonial card counts as seen with this share of it on screen.
export const QUOTE_SEEN_SHARE = 0.6;
// How often the page is looked at again while it is visible (parts
// appear without a scroll: the private part, the cards at the end), and
// at most how often a scroll does it.
export const MEASURE_EVERY_MS = 2000;
export const MEASURE_SCROLL_MS = 300;
// A touch screen whose shorter side is at most this many CSS pixels is a
// phone; anything else is a computer (tablets included).
export const PHONE_MAX_SIDE = 600;
// The longest visible time one event carries (the server's cap).
export const MAX_VISIBLE_SECONDS = 3600;

// The page's parts (InvitationPage's own keys) by the names the server
// knows (utils/letter_tracking.PARTS).
const PUBLIC_PART_NAMES = {
  shared: 'opening', quotes: 'quotes', 'shared-after': 'opening_after', personal: 'personal',
};

/** "phone" or "computer", decided here and sent as that one word. */
export function deviceWord(win = window) {
  try {
    const coarse = !!(win.matchMedia && win.matchMedia('(pointer: coarse)').matches);
    const screen = win.screen || {};
    const side = Math.min(screen.width || 0, screen.height || 0);
    const ua = (win.navigator && win.navigator.userAgent) || '';
    if (/iPhone|Android.+Mobile|Mobile Safari|Windows Phone/i.test(ua)) return 'phone';
    return coarse && side > 0 && side <= PHONE_MAX_SIDE ? 'phone' : 'computer';
  } catch (e) {
    return 'computer';
  }
}

/**
 * The host of the site the reader came from (no path, no query), or null.
 * Arriving from another page of the app (react-router's history index is
 * past its first entry), the app's own host.
 */
export function referrerHost(doc = document, win = window) {
  try {
    const state = win.history && win.history.state;
    if (state && typeof state.idx === 'number' && state.idx > 0) {
      return (win.location.hostname || '').toLowerCase() || null;
    }
    if (!doc.referrer) return null;
    const host = new URL(doc.referrer).hostname.toLowerCase().replace(/^www\./, '');
    return host || null;
  } catch (e) {
    return null;
  }
}

function defaultTransport(url, body, final) {
  try {
    if (final && typeof navigator !== 'undefined' && navigator.sendBeacon) {
      // Text, not JSON: a beacon with a JSON type would need the
      // browser's permission first, which a beacon cannot wait for.
      if (navigator.sendBeacon(url, new Blob([body], { type: 'text/plain;charset=UTF-8' }))) return;
    }
    if (typeof fetch === 'function') {
      fetch(url, {
        method: 'POST', body, keepalive: true, credentials: 'include',
        headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
      }).catch(() => {});
    }
  } catch (e) {
    // Silent: the letter goes on.
  }
}

// Tests send nowhere unless they set a transport of their own.
const envTransport = process.env.NODE_ENV === 'test' ? () => {} : defaultTransport;
let transport = envTransport;

/** For tests: `fn(url, body, final)`, or null for the default. */
export function setLetterTransport(fn) {
  transport = fn || envTransport;
}

/** The queue of one page load's events, sent in batches. */
export function createLetterTracker(code, now = () => Date.now()) {
  const url = `${API_BASE}/invitation/${encodeURIComponent(code)}/events`;
  let queue = [];
  let timer = null;

  const send = (final) => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    while (queue.length) {
      const sentAt = now();
      const wire = (e) => ({
        kind: e.kind, detail: e.detail, ago: Math.max(0, Math.min(MAX_AGO_MS, sentAt - e.t)),
      });
      let batch = queue.slice(0, MAX_BATCH);
      let body = JSON.stringify({ events: batch.map(wire) });
      while (body.length > MAX_BODY_CHARS && batch.length > 1) {
        batch = batch.slice(0, batch.length - 1);
        body = JSON.stringify({ events: batch.map(wire) });
      }
      queue = queue.slice(batch.length);
      if (body.length <= MAX_BODY_CHARS) {
        try { transport(url, body, final); } catch (e) { /* silent */ }
      }
    }
  };

  return {
    add(kind, detail) {
      queue.push({ kind, detail, t: now() });
      if (!timer) timer = setTimeout(() => { timer = null; send(false); }, FLUSH_MS);
    },
    flush(final = false) { send(final); },
    pending() { return queue.length; },
  };
}

function rectOf(el) {
  return el && el.getBoundingClientRect ? el.getBoundingClientRect() : null;
}

// Whether a part has begun to show: while a part is being written out
// word by word (LetterView.RevealMarkdown), only once its first word (or,
// for the row of quotes, the row) is shown.
function shownYet(el) {
  if (!el.closest('[data-revealing="true"]')) return true;
  if (el.hasAttribute('data-reveal-block')) return el.style.opacity === '1';
  const word = el.querySelector('.loore-w');
  return !word || word.style.opacity === '1';
}

/**
 * Where the reader is on the letter: the furthest part reached and how
 * much of the letter has come above the window's bottom (percent, in
 * steps of PCT_STEP). `parts` are the public part keys in page order.
 * Null when the letter is not on the page.
 */
export function readPosition(doc, win, parts) {
  const pub = doc.querySelector('[data-testid="letter-public"]');
  if (!pub) return null;
  const sections = [];
  Array.from(pub.children).forEach((el, i) => {
    const name = PUBLIC_PART_NAMES[(parts || [])[i]];
    if (name) sections.push([name, el]);
  });
  const cover = doc.querySelector('.loore-invitation .loore-cover');
  if (cover) sections.push(['cover', cover]);
  const priv = doc.querySelector('[data-testid="letter-private"]');
  if (priv) sections.push(['private', priv]);
  const choices = doc.querySelector('.loore-invitation-choice');
  if (choices) sections.push(['choices', choices]);
  if (!sections.length) return null;
  const height = win.innerHeight || 0;
  let part = null;
  sections.forEach(([name, el]) => {
    const r = rectOf(el);
    if (r && shownYet(el)
        && (r.top <= height * (1 - PART_REACHED_SHARE) || r.bottom <= height)) part = name;
  });
  if (!part) return null;
  const top = rectOf(sections[0][1]).top;
  const bottom = rectOf(sections[sections.length - 1][1]).bottom;
  const share = bottom - top > 0 ? (height - top) / (bottom - top) : 1;
  const pct = Math.max(0, Math.min(100, Math.floor((share * 100) / PCT_STEP) * PCT_STEP));
  return { part, pct };
}

const PART_ORDER = ['opening', 'quotes', 'opening_after', 'personal', 'cover', 'private', 'choices'];

/** The testimonial cards on screen enough to count as seen: their indexes. */
export function quotesOnScreen(doc, win) {
  const cards = Array.from(doc.querySelectorAll('.loore-quote'));
  const row = doc.querySelector('.loore-quotes-row');
  const rowRect = rectOf(row);
  const seen = [];
  const width = win.innerWidth || 0;
  const height = win.innerHeight || 0;
  cards.forEach((card, i) => {
    // Still to be written out (LetterView.RevealMarkdown): not shown yet.
    const block = card.closest('[data-reveal-block]');
    if (block && !shownYet(block)) return;
    const r = rectOf(card);
    if (!r || r.width <= 0 || r.height <= 0) return;
    const left = Math.max(r.left, rowRect ? rowRect.left : 0, 0);
    const right = Math.min(r.right, rowRect ? rowRect.right : width, width);
    const top = Math.max(r.top, 0);
    const bottom = Math.min(r.bottom, height);
    const shown = (Math.max(0, right - left) * Math.max(0, bottom - top)) / (r.width * r.height);
    if (shown >= QUOTE_SEEN_SHARE) seen.push(i);
  });
  return { seen, of: cards.length };
}

function linkWhere(a) {
  if (a.closest('.loore-link-preview')) return 'card';
  if (a.closest('.loore-quote')) return 'quote';
  return 'letter';
}

/**
 * The letter page's tracking while `enabled` (the letter loaded, and the
 * reader is not its founder). `info.current` is read when it is needed:
 * `{ parts, verb }`, the public part keys in page order and the verb of
 * the reflection cards (reflect / continue / try_again). Returns
 * `onPreview(target)` for LinkPreviews' `onShow`.
 */
export function useLetterTracking(code, enabled, info) {
  const trackerRef = useRef(null);
  const previewed = useRef(new Set());

  useEffect(() => {
    if (!enabled || !code) return undefined;
    let tracker;
    try {
      tracker = createLetterTracker(code);
    } catch (e) {
      return undefined;
    }
    trackerRef.current = tracker;
    previewed.current = new Set();
    const guard = (fn) => (...args) => {
      try { fn(...args); } catch (e) { /* never in the way of the letter */ }
    };
    const doc = document;

    guard(() => tracker.add('visit', { device: deviceWord(), from: referrerHost() }))();

    // How long the page was visible.
    let since = doc.visibilityState === 'hidden' ? null : Date.now();
    const settleVisible = () => {
      if (since === null) return;
      let seconds = Math.round((Date.now() - since) / 1000);
      since = null;
      while (seconds >= 1) {
        const part = Math.min(seconds, MAX_VISIBLE_SECONDS);
        tracker.add('visible', { seconds: part });
        seconds -= part;
      }
    };

    // How far it was read, and the testimonial cards.
    let sentPart = -1;
    let sentPct = -1;
    let quotesSeen = new Set();
    let moved = false;
    const measure = guard(() => {
      const at = readPosition(doc, window, info.current && info.current.parts);
      if (at) {
        const rank = PART_ORDER.indexOf(at.part);
        if (rank > sentPart || at.pct > sentPct) {
          sentPart = Math.max(sentPart, rank);
          sentPct = Math.max(sentPct, at.pct);
          tracker.add('read_to', { part: PART_ORDER[sentPart], pct: sentPct });
        }
      }
      const quotes = quotesOnScreen(doc, window);
      const before = quotesSeen.size;
      quotes.seen.forEach((i) => quotesSeen.add(i));
      if (quotesSeen.size > before) {
        tracker.add('quotes_seen', { seen: quotesSeen.size, of: quotes.of });
      }
    });
    let scrollTimer = null;
    const onScroll = guard((e) => {
      const target = e && e.target;
      if (!moved && target && target.classList && target.classList.contains('loore-quotes-row')
          && target.scrollLeft > 0) {
        moved = true;
        tracker.add('quotes_more', { via: 'scroll' });
      }
      if (scrollTimer) return;
      scrollTimer = setTimeout(() => { scrollTimer = null; measure(); }, MEASURE_SCROLL_MS);
    });
    const every = setInterval(() => { if (doc.visibilityState !== 'hidden') measure(); }, MEASURE_EVERY_MS);
    const first = setTimeout(measure, 0);

    // Links clicked, the testimonial arrows, the card pressed at the end.
    const onClick = guard((e) => {
      const target = e.target && e.target.closest ? e.target : null;
      if (!target || !target.closest('.loore-invitation')) return;
      const a = target.closest('a[href]');
      if (a && a.closest('.loore-invitation-letter, .loore-link-preview')) {
        const link = previewKey(a.href || a.getAttribute('href'));
        if (link) tracker.add('link_clicked', { link, where: linkWhere(a) });
        return;
      }
      if (target.closest('.loore-quotes-arrow')) {
        if (!moved) {
          moved = true;
          tracker.add('quotes_more', { via: 'arrow' });
        }
        return;
      }
      const card = target.closest('[data-choice]');
      if (card && !card.disabled) {
        tracker.add('choice', {
          button: card.getAttribute('data-choice'),
          verb: (info.current && info.current.verb) || 'reflect',
        });
        // The press leads elsewhere: what is waiting goes now.
        tracker.flush(true);
      }
    });
    const onAuxClick = guard((e) => { if (e.button === 1) onClick(e); });

    const onVisibility = guard(() => {
      if (doc.visibilityState === 'hidden') {
        settleVisible();
        tracker.flush(true);
      } else if (since === null) {
        since = Date.now();
      }
    });
    const onPageHide = guard(() => {
      settleVisible();
      tracker.flush(true);
    });

    window.addEventListener('scroll', onScroll, { capture: true, passive: true });
    window.addEventListener('resize', onScroll, { passive: true });
    doc.addEventListener('click', onClick, true);
    doc.addEventListener('auxclick', onAuxClick, true);
    doc.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', onPageHide);
    return () => {
      clearInterval(every);
      clearTimeout(first);
      if (scrollTimer) clearTimeout(scrollTimer);
      window.removeEventListener('scroll', onScroll, { capture: true });
      window.removeEventListener('resize', onScroll);
      doc.removeEventListener('click', onClick, true);
      doc.removeEventListener('auxclick', onAuxClick, true);
      doc.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', onPageHide);
      // Leaving the letter inside the app (a reflection card, a link):
      // the visit ends here.
      guard(() => { settleVisible(); tracker.flush(true); })();
      trackerRef.current = null;
    };
  }, [code, enabled, info]);

  // A card shown (LinkPreviews' onShow): a link's once per visit, a
  // note's as "note_opened".
  return useCallback((target) => {
    try {
      const tracker = trackerRef.current;
      if (!tracker || !target) return;
      const note = target.getAttribute && target.getAttribute('data-note');
      const key = note ? `note:${note}` : previewKey(target.href || target.getAttribute('href'));
      if (!key || previewed.current.has(key)) return;
      previewed.current.add(key);
      if (note) tracker.add('note_opened', { note });
      else tracker.add('preview_shown', { link: key });
    } catch (e) {
      // Silent.
    }
  }, []);
}
